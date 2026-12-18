"use strict";

const elements = Object.fromEntries(
  [...document.querySelectorAll("[id]")].map((element) => [element.id, element]),
);
const terminalStatuses = new Set(["completed", "failed", "interrupted"]);
const statusLabels = {
  queued: "Queued",
  running: "Running",
  completed: "Completed",
  failed: "Failed",
  interrupted: "Interrupted",
};
const state = {
  config: null,
  runs: [],
  selectedId: null,
  eventSource: null,
  logs: "",
  follow: true,
  submitting: false,
  submission: null,
};
const logLimit = 128_000;
const dateFormat = new Intl.DateTimeFormat(undefined, {
  year: "numeric",
  month: "short",
  day: "numeric",
  hour: "numeric",
  minute: "2-digit",
});

async function api(path, options) {
  const response = await fetch(path, { cache: "no-store", ...options });
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = body?.error?.message || body?.error || body?.message;
    throw new Error(typeof detail === "string" ? detail : `Request failed (HTTP ${response.status}).`);
  }
  if (!body) throw new Error("The portal received an invalid response.");
  return body;
}

function showText(element, text) {
  if (element.textContent !== text) element.textContent = text;
  element.hidden = !text;
}

function findOption(list, id) {
  return list?.find((item) => item.id === id);
}

function formatDuration(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return "—";
  const total = Math.floor(seconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor(total / 60) % 60;
  const remainder = total % 60;
  if (hours) return `${hours}h ${minutes}m ${remainder}s`;
  if (minutes) return `${minutes}m ${remainder}s`;
  return `${remainder}s`;
}

function formatDate(value) {
  const stamp = Date.parse(value);
  return Number.isFinite(stamp) ? dateFormat.format(stamp) : "—";
}

function durationForRun(run) {
  const recorded = run.elapsed_seconds;
  const started = Date.parse(run.started_at);
  if (!Number.isFinite(started)) return null;
  if (run.status === "running" && Number.isFinite(started)) {
    return Math.max(recorded || 0, (Date.now() - started) / 1000);
  }
  const finished = Date.parse(run.finished_at);
  return Number.isFinite(recorded) ? recorded : (finished - started) / 1000;
}

function displayName(run) {
  return run.label || findOption(state.config?.datasets, run.dataset_id)?.label || run.id;
}

function setStatus(element, status) {
  element.dataset.status = status;
  showText(element, statusLabels[status] || "Unknown");
}

function fillSelect(select, options, emptyText) {
  const selected = select.value;
  select.replaceChildren();
  for (const { id, label } of options) select.add(new Option(label, id));
  if (select.options.length === 0) select.add(new Option(emptyText, ""));
  if (findOption(options, selected)) select.value = selected;
}

function updateDatasetDescription() {
  if (!state.config) return;
  const dataset = findOption(state.config.datasets, elements.dataset.value);
  showText(elements["dataset-description"], dataset?.description || "");
}

function updateForm() {
  const configured = Boolean(state.config);
  const demo = state.config?.mode === "demo";
  const busy = state.runs.some((run) => run.status === "queued" || run.status === "running");
  const start = elements["start-run"];
  const hasInputs = Boolean(elements.dataset.value && state.config?.workflows?.[0]?.id);
  elements.dataset.disabled = !configured || state.submitting;
  elements["run-label"].disabled = !configured || state.submitting;
  elements.threads.disabled = !configured || state.submitting;
  elements.confirm.disabled = !configured || demo || state.submitting;
  elements["credit-confirmation"].hidden = !configured || demo;
  elements["demo-note"].hidden = !demo;
  start.disabled = !configured || !hasInputs || state.submitting || busy || (!demo && !elements.confirm.checked);
  if (state.submitting) {
    start.textContent = "Submitting…";
  } else if (busy) {
    start.textContent = "Run in progress";
  } else {
    start.textContent = demo ? "Start demo run" : "Start run";
  }
}

function configureForm(config) {
  state.config = config;
  fillSelect(elements.dataset, config.datasets, "No samples available");
  const workflow = config.workflows?.[0];
  elements.workflow.value = workflow?.label || "No workflow available";
  showText(elements["workflow-description"], workflow?.description || "");
  const minimum = config.min_threads ?? 1;
  const maximum = config.max_threads;
  elements.threads.min = String(minimum);
  elements.threads.max = String(maximum);
  elements.threads.value = String(config.default_threads);
  showText(elements["deployment-mode"], config.mode === "demo" ? "Local demo" : "OCI");
  elements["thread-range"].textContent = minimum === maximum ? String(maximum) : `${minimum}–${maximum} supported`;
  elements["thread-availability"].hidden = false;
  updateDatasetDescription();
  updateForm();
}

function runRoute(id) {
  return `/api/runs/${encodeURIComponent(id)}`;
}

function updateDownload(element, value, expectedPath) {
  try {
    const url = new URL(value, window.location.origin);
    // The API checks access and may redirect these fixed endpoints to object storage.
    if (url.origin !== window.location.origin || !expectedPath(url.pathname) || url.search || url.hash) {
      throw new Error("Unexpected download location");
    }
    element.href = url.href;
    element.hidden = false;
  } catch {
    element.removeAttribute("href");
    element.hidden = true;
  }
}

function renderElapsed(run) {
  elements["selected-run-elapsed"].textContent = formatDuration(durationForRun(run));
}

function resultSummary(summary) {
  if (typeof summary === "string") return summary;
  if (!summary) return "";
  if (summary.mode === "demo") return "Synthetic results · No Illumina credits used";
  const parts = [];
  if (summary.dragen_version) parts.push(`DRAGEN ${summary.dragen_version}`);
  if (Number.isFinite(summary.analysis_seconds)) parts.push(`${formatDuration(summary.analysis_seconds)} analysis`);
  if (Number.isFinite(summary.estimated_bic)) parts.push(`${summary.estimated_bic} BIC estimated`);
  if (summary.export_status === "failed") parts.push("Object Storage export incomplete. Local downloads available.");
  return parts.join(" · ");
}

function renderSelectedRun(run) {
  elements["run-details"].hidden = false;
  setStatus(elements["run-status"], run.status);
  showText(elements["selected-run-label"], displayName(run));
  showText(elements["selected-run-stage"], run.stage || statusLabels[run.status] || "—");
  renderElapsed(run);
  showText(elements["run-error"], typeof run.error === "string" ? run.error : "");
  showText(elements["run-summary"], resultSummary(run.summary));

  const route = runRoute(run.id);
  const downloads = run.status === "completed" ? run.downloads : null;
  const reportRoute = `${route}/download/report/`;
  updateDownload(elements["download-report"], downloads?.report, (path) => {
    const name = path.slice(reportRoute.length);
    return path.startsWith(reportRoute) && name.length > 0 && !decodeURIComponent(name).includes("/");
  });
  updateDownload(elements["download-package"], downloads?.package, (path) => path === `${route}/download/package`);
  const hasDownloads = !elements["download-report"].hidden || !elements["download-package"].hidden;
  elements["run-downloads"].hidden = !hasDownloads;
  elements["result-heading"].textContent = hasDownloads ? "Results ready" : "Run summary";
  elements["run-result"].hidden = !hasDownloads && elements["run-summary"].hidden;
}

function historyCell(row, value, label) {
  const cell = row.insertCell();
  cell.setAttribute("role", "cell");
  cell.dataset.label = label;
  cell.append(value);
}

function renderHistory() {
  const activeButton = document.activeElement?.dataset.runId;
  const rows = elements["history-rows"];
  const fragment = document.createDocumentFragment();
  let nextActiveButton;
  for (const run of state.runs) {
    const row = fragment.appendChild(document.createElement("tr"));
    row.setAttribute("role", "row");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "history-open";
    button.dataset.runId = run.id;
    button.textContent = displayName(run);
    if (run.id === state.selectedId) button.setAttribute("aria-current", "true");
    if (run.id === activeButton) nextActiveButton = button;
    row.dataset.selected = String(run.id === state.selectedId);
    historyCell(row, button, "Run");
    historyCell(row, findOption(state.config?.datasets, run.dataset_id)?.label || run.dataset_id, "Sample");
    historyCell(row, findOption(state.config?.workflows, run.workflow_id)?.label || run.workflow_id, "Workflow");
    historyCell(row, formatDate(run.created_at), "Submitted");
    historyCell(row, formatDuration(durationForRun(run)), "Duration");
    const badge = document.createElement("span");
    badge.className = "status";
    setStatus(badge, run.status);
    historyCell(row, badge, "Status");
  }
  rows.replaceChildren(fragment);
  if (nextActiveButton) nextActiveButton.focus({ preventScroll: true });
  elements["history-table-container"].hidden = state.runs.length === 0;
  showText(elements["history-empty"], state.runs.length ? "" : "No runs yet.");
  showText(elements["history-count"], state.runs.length ? `${state.runs.length} shown` : "");
}

function rememberRun(run) {
  const index = state.runs.findIndex((item) => item.id === run.id);
  const previous = state.runs[index];
  if (!previous) {
    state.runs.unshift(run);
  } else {
    state.runs[index] = run;
  }
  if (!previous || previous.status !== run.status || previous.finished_at !== run.finished_at) renderHistory();
  updateForm();
}

function appendLog(line) {
  const record = line.endsWith("\n") ? line : line + "\n";
  state.logs = (state.logs + record).slice(-logLimit);
  elements["log-output"].textContent = state.logs;
  if (state.follow) elements["log-output"].scrollTop = elements["log-output"].scrollHeight;
}

function stopStream() {
  state.eventSource?.close();
  state.eventSource = null;
}

function connectEvents(runId) {
  const source = new EventSource(`${runRoute(runId)}/events`);
  state.eventSource = source;
  source.onopen = () => {
    if (state.eventSource === source) showText(elements["stream-notice"], "");
  };
  source.addEventListener("update", (event) => {
    if (state.eventSource !== source) return;
    let value;
    try {
      value = JSON.parse(event.data);
    } catch {
      return;
    }
    if (!value || typeof value !== "object") return;
    if (typeof value.log === "string") appendLog(value.log);
    if (value.run?.id === runId) {
      rememberRun(value.run);
      renderSelectedRun(value.run);
      if (terminalStatuses.has(value.run.status)) {
        // The server can still replay stored logs after its first status event.
        showText(elements["stream-notice"], "");
      }
    }
  });
  source.onerror = () => {
    if (state.eventSource !== source) return;
    const run = state.runs.find((item) => item.id === runId);
    if (run && terminalStatuses.has(run.status)) {
      stopStream();
      showText(elements["stream-notice"], "");
      if (!state.logs) elements["log-output"].textContent = "No log lines were recorded for this run.";
    } else {
      showText(elements["stream-notice"], "Reconnecting to run logs…");
    }
  };
}

async function refreshHistory({ selectLatest = false } = {}) {
  const { runs } = await api("/api/runs");
  state.runs = runs;
  renderHistory();
  updateForm();
  if (selectLatest && runs.length && !state.selectedId) {
    const active = runs.find((run) => !terminalStatuses.has(run.status));
    await selectRun((active || runs[0]).id);
  } else if (state.selectedId) {
    const selected = runs.find((run) => run.id === state.selectedId);
    if (selected) renderSelectedRun(selected);
  }
}

async function selectRun(id) {
  state.selectedId = id;
  stopStream();
  state.logs = "";
  state.follow = true;
  const followButton = elements["follow-log"];
  followButton.setAttribute("aria-pressed", "true");
  followButton.hidden = false;
  elements["log-output"].textContent = "Loading run logs…";
  showText(elements["stream-notice"], "");
  showText(elements["run-error"], "");
  renderHistory();
  const cached = state.runs.find((run) => run.id === id);
  if (cached) renderSelectedRun(cached);
  try {
    const { run } = await api(runRoute(id));
    if (state.selectedId !== id) return;
    rememberRun(run);
    renderSelectedRun(run);
    connectEvents(id);
  } catch (error) {
    if (state.selectedId !== id) return;
    elements["log-output"].textContent = "Run logs could not be loaded.";
    showText(elements["run-error"], error.message);
  }
}

async function startRun(event) {
  event.preventDefault();
  const workflowId = state.config?.workflows?.[0]?.id;
  if (!workflowId || elements["start-run"].disabled || !elements["run-form"].reportValidity()) return;
  state.submitting = true;
  updateForm();
  const feedback = elements["form-feedback"];
  showText(feedback, "");
  feedback.dataset.error = "false";
  try {
    const data = {
      dataset_id: elements.dataset.value,
      workflow_id: workflowId,
      label: elements["run-label"].value.trim(),
      threads: elements.threads.valueAsNumber,
      confirm: state.config.mode === "demo" || elements.confirm.checked,
    };
    const body = JSON.stringify(data);
    if (state.submission?.body !== body) state.submission = { body, id: crypto.randomUUID() };
    const { run } = await api("/api/runs", {
      method: "POST",
      headers: { "Content-Type": "application/json", "Idempotency-Key": state.submission.id },
      body,
    });
    state.submission = null;
    elements.confirm.checked = false;
    rememberRun(run);
    await selectRun(run.id);
  } catch (error) {
    feedback.dataset.error = "true";
    showText(feedback, error.message);
    await refreshHistory().catch(() => {});
  } finally {
    state.submitting = false;
    updateForm();
  }
}

async function loadWorkspace() {
  elements["connection-error"].hidden = true;
  elements["reload-workspace"].disabled = true;
  try {
    configureForm(await api("/api/config"));
    await refreshHistory({ selectLatest: true });
  } catch (error) {
    elements["connection-error"].hidden = false;
    showText(elements["connection-message"], error.message);
    showText(elements["history-empty"], "Run history could not be loaded.");
  } finally {
    elements["reload-workspace"].disabled = false;
  }
}

elements.dataset.addEventListener("change", updateDatasetDescription);
elements.confirm.addEventListener("change", updateForm);
elements["run-form"].addEventListener("submit", startRun);
elements["reload-workspace"].addEventListener("click", loadWorkspace);
elements["history-rows"].addEventListener("click", (event) => {
  const id = event.target.closest("button[data-run-id]")?.dataset.runId;
  if (id) void selectRun(id);
});
elements["follow-log"].addEventListener("click", () => {
  state.follow = !state.follow;
  elements["follow-log"].setAttribute("aria-pressed", String(state.follow));
  if (state.follow) elements["log-output"].scrollTop = elements["log-output"].scrollHeight;
});
setInterval(() => {
  const selected = state.runs.find((run) => run.id === state.selectedId);
  if (selected?.status === "running") renderElapsed(selected);
}, 1000);
setInterval(() => {
  if (!document.hidden && state.config) void refreshHistory().catch(() => {});
}, 15000);

void loadWorkspace();
