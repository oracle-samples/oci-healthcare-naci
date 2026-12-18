"""Durable submission, execution and progress records on local Block Volume."""
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote


TERMINAL = frozenset(("completed", "failed", "interrupted"))
DATASET = {
    "id": "hg002-35x",
    "label": "HG002 · 35×",
    "description": "NIST paired-end whole-genome reads and a prebuilt hg38 pangenome reference.",
}
WORKFLOW = {
    "id": "germline",
    "label": "Germline small variants",
    "description": "Map, align, sort, mark duplicates, and call germline small variants in software mode.",
}


class Conflict(Exception):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def load_config(path):
    with Path(path).open() as file:
        config = json.load(file)
    if config.get("mode") not in ("demo", "oci"):
        raise ValueError("Select demo or oci mode.")
    if not isinstance(config["state_dir"], str) or not config["state_dir"]:
        raise ValueError("Set a state directory on local storage.")
    config.setdefault("default_threads", 64)
    config.setdefault("max_threads", 64)
    if not 1 <= config["default_threads"] <= config["max_threads"]:
        raise ValueError("Default threads must be within the available thread range.")
    return config


def view(row):
    start = row["started_at"]
    end = row["finished_at"]
    elapsed = 0
    if start:
        elapsed = max(0, int((datetime.fromisoformat(end or now()) - datetime.fromisoformat(start)).total_seconds()))
    result = json.loads(row["result"] or "{}")
    entry = {field: row[field] for field in (
        "id", "label", "dataset_id", "workflow_id", "threads", "status", "stage",
        "created_at", "started_at", "finished_at", "error",
    )}
    entry["elapsed_seconds"] = elapsed
    entry["summary"] = result.get("summary")
    entry["downloads"] = {}
    if entry["status"] == "completed":
        base = f"/api/runs/{entry['id']}/download/"
        if result.get("report"):
            entry["downloads"]["report"] = base + "report/" + quote(result["report"]["name"], safe="")
        if result.get("package"):
            entry["downloads"]["package"] = base + "package"
    return entry


class State:
    def __init__(self, directory):
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.database = self.directory / "runs.sqlite3"
        with self.connection() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY,
                    request_key TEXT NOT NULL UNIQUE,
                    label TEXT NOT NULL,
                    dataset_id TEXT NOT NULL,
                    workflow_id TEXT NOT NULL,
                    threads INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    started_at TEXT,
                    finished_at TEXT,
                    error TEXT,
                    result TEXT
                );
                CREATE UNIQUE INDEX IF NOT EXISTS single_active
                    ON runs ((1)) WHERE status IN ('queued', 'running');
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL REFERENCES runs(id),
                    payload TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS run_events ON events (run_id, id);
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.database, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _row(db, run_id):
        return db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()

    @staticmethod
    def _event(db, run_id, payload):
        db.execute("INSERT INTO events (run_id, payload) VALUES (?, ?)", (run_id, json.dumps(payload)))

    def list_runs(self):
        with self.connection() as db:
            return [view(row) for row in db.execute("SELECT * FROM runs ORDER BY created_at DESC, rowid DESC")]

    def get(self, run_id):
        with self.connection() as db:
            return self._row(db, run_id)

    def submit(self, request_key, job):
        fields = ("label", "dataset_id", "workflow_id", "threads")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT * FROM runs WHERE request_key = ?", (request_key,)).fetchone()
            if prior is not None:
                if any(prior[field] != job[field] for field in fields):
                    raise Conflict("This request ID already belongs to a different submission.")
                return view(prior), False
            if db.execute("SELECT 1 FROM runs WHERE status IN ('queued', 'running')").fetchone():
                raise Conflict("This VM already has an active run.")
            run_id = str(uuid.uuid4())
            db.execute("""
                INSERT INTO runs (id, request_key, label, dataset_id, workflow_id,
                                  threads, status, stage, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'queued', 'Queued', ?)
            """, (run_id, request_key, *(job[field] for field in fields), now()))
            run = view(self._row(db, run_id))
            self._event(db, run_id, {"run": run})
            return run, True

    def claim(self):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            queued = db.execute("SELECT id FROM runs WHERE status = 'queued'").fetchone()
            if queued is None:
                return None
            run_id = queued["id"]
            db.execute("""
                UPDATE runs SET status = 'running', stage = 'Preparing', started_at = ?
                WHERE id = ?
            """, (now(), run_id))
            run = view(self._row(db, run_id))
            self._event(db, run_id, {"run": run})
            return run

    def progress(self, run_id, stage, log):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._row(db, run_id)
            if row["status"] != "running":
                return
            if stage and row["stage"] != stage:
                db.execute("UPDATE runs SET stage = ? WHERE id = ?", (stage, run_id))
                self._event(db, run_id, {"run": view(self._row(db, run_id))})
            if log:
                line = "".join(character for character in log if character.isprintable() or character == "\t")
                self._event(db, run_id, {"log": line[:8192]})

    def _finish(self, db, run_id, status, error, result):
        db.execute("""
            UPDATE runs SET status = ?, stage = ?, finished_at = ?, error = ?, result = ?
            WHERE id = ? AND status = 'running'
        """, (status, status.capitalize(), now(), error, json.dumps(result) if result else None, run_id))
        self._event(db, run_id, {"run": view(self._row(db, run_id))})

    def finish(self, run_id, status, *, error=None, result=None):
        with self.connection() as db:
            self._finish(db, run_id, status, error, result)

    def recover_interrupted(self):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute("SELECT id FROM runs WHERE status = 'running'").fetchall():
                self._finish(db, row["id"], "interrupted", "Worker stopped before it recorded a result. Submit a new run to retry.", None)

    def read_events(self, run_id, after):
        with self.connection() as db:
            db.execute("BEGIN")
            events = db.execute("""
                SELECT id, payload FROM events WHERE run_id = ? AND id > ? ORDER BY id LIMIT 150
            """, (run_id, after)).fetchall()
            return events, self._row(db, run_id)["status"] in TERMINAL
