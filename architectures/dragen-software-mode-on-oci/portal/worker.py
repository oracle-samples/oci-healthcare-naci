"""Run the pinned HG002 Foundation profile or a local, synthetic portal demo."""

import base64
import hashlib
from html import escape
import json
import math
import mimetypes
import os
from pathlib import Path, PurePosixPath
import re
import resource
import shutil
import signal
import stat
import subprocess
import tarfile
import tempfile
from threading import Timer
import time
from uuid import UUID
import zipfile


GIB = 1024 ** 3
CHUNK = 8 * 1024 ** 2
PROFILE_VERSION = "4.6.2"
INPUTS = {
    "fastq1": ("0b8578457bd4f0a0503b5f3cbafff58da84ea32cc07c7caa3c553f152ac0686e", 29_911_262_422),
    "fastq2": ("726b987b13e05c245d373a2dc6cad64b6104bd756e6ed60e6b9052b72e0965c0", 31_043_207_981),
    "reference_archive": ("4f5d1dbc8c4c934d15ef3d415d545c832d7fd9f3a1fbb7d83e4b14f90becbd93", 32_045_473_294),
}
REFERENCE_FILES = 50
REFERENCE_BYTES = 39_891_012_553
EXPECTED_READS = 830_172_418
EXPECTED_BASES = 125_356_035_118
FOUNDATION_BIC = 10
OUTPUT_PREFIX = "hg002-35x"
REPORT_FORMATS = {
    ".html", ".css", ".js", ".png", ".jpg", ".jpeg", ".svg", ".gif",
    ".woff", ".woff2", ".ttf",
}
EVIDENCE_FORMATS = REPORT_FORMATS | {".json", ".csv"}
MAX_EVIDENCE_BYTES = 64 * 1024 ** 2
EMAIL = re.compile(r"[\w.%+\-]+@[\w.\-]+\.[A-Za-z]{2,}", re.ASCII)
SOFTWARE_MODE = re.compile(r"\b(?:software(?:[- ]only)?[- ]mode|SW mode)\b", re.I)


class WorkerError(RuntimeError):
    """An operational failure with a message safe for the portal."""


def require(condition, message):
    if not condition:
        raise WorkerError(message)


def clean_line(text, secret=""):
    if secret:
        text = text.replace(secret, "[redacted]")
    if "authenticated illumina bioinsight platform user" in text.lower():
        return "Illumina BioInsight authentication succeeded."
    return EMAIL.sub("[redacted email]", text)


def run_command(argv, stage, emit, *, secret="", timeout, cwd=None, stream=True):
    """Capture a bounded transcript while forwarding sanitized lines."""
    captured = []
    bytes_captured = 0
    lines_emitted = 0
    expired = False
    environment = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(cwd or Path.home()),
        "LANG": "C",
        "LC_ALL": "C",
    }
    if cwd:
        environment["TMPDIR"] = str(cwd)

    with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, cwd=cwd, env=environment, start_new_session=True) as process:
        def terminate_group():
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

        def expire():
            nonlocal expired
            expired = True
            terminate_group()

        timer = Timer(timeout, expire)
        timer.daemon = True
        timer.start()
        try:
            for raw_line in iter(process.stdout.readline, b""):
                line = clean_line(raw_line.decode("utf-8", errors="replace").strip(), secret)
                if bytes_captured < 1024 ** 2:
                    captured.append(line[:8192])
                    bytes_captured += len(captured[-1])
                if stream and line and lines_emitted < 4000:
                    emit(stage, line[:2000])
                    lines_emitted += 1
            code = process.wait()
        finally:
            timer.cancel()
            if process.poll() is None:
                terminate_group()
                process.wait()
    require(not expired, f"{stage} timed out. Creating a new paid run requires a new submission.")
    require(code == 0, f"{stage} exited with code {code}. Review the run log.")
    return "\n".join(captured)


def foundation_estimate(text, limit):
    lines = [re.sub(r"^\s*LICENSE_MSG\s*\|\s*", "", line, flags=re.I).strip() for line in text.splitlines()]
    fields = (
        (r"^Application:\s*(.*)$", "DNA"),
        (r"^Tier:\s*(.*)$", "Foundation"),
        (r"^Foundation Features Utilized:\s*(.*)$",
         "DNA Germline, Small Variant Calling, B-Allele Frequency Output"),
    )
    combined = "\n".join(lines)
    require(all(re.findall(pattern, combined, re.M) == [expected] for pattern, expected in fields)
            and 'This run will be metered at the Foundation tier as "DNA Foundation" (DNA application).' in lines
            and "Note: Final billing depends on sample size, which will be determined when the run completes." in lines,
            "The metering preview did not match the verified HG002 Foundation profile.")
    require(not re.search(r"authentication failed|invalid api|insufficient.{0,35}(?:credit|balance|quota)|"
                          r"(?:credit|balance|quota).{0,35}(?:exhausted|insufficient)|(?:^|\n)(?:ERROR|FATAL)\b",
                          combined, re.I), "The metering preview reported an authentication or credit error.")
    unit = r"(?:BICs?|BioInsight\s+Credits?|credits?)"
    estimated = FOUNDATION_BIC
    balances = []
    for line in lines:
        amounts = re.findall(r"([\d]+(?:\.\d+)?)\s*" + unit + r"\b", line, re.I)
        amounts += re.findall(unit + r"\s*[:=]\s*~?\s*([\d]+(?:\.\d+)?)", line, re.I)
        amounts = [float(amount) for amount in amounts]
        if re.search(r"balance|remaining|available", line, re.I):
            balances.extend(amounts)
        elif amounts and re.search(r"cost|charge|price|estimated", line, re.I):
            estimated = max(estimated, *amounts)
    require(estimated <= min(limit, FOUNDATION_BIC) and (not balances or estimated <= min(balances)),
            "The projected Illumina charge exceeds the allowed amount or available balance.")
    return estimated


def safe_relative(value):
    require(isinstance(value, str) and bool(value) and not value.startswith("/")
            and "\\" not in value and "\x00" not in value and ".." not in value.split("/"),
            "An input or archive path is invalid.")
    return PurePosixPath(value)


def check_host(run_dir, threads):
    require(Path("/proc/cpuinfo").exists() and re.search(r"\bavx2\b", Path("/proc/cpuinfo").read_text()),
            "The reserved host must expose AVX2.")
    require(threads <= len(os.sched_getaffinity(0)), "The requested threads exceed the host CPU allowance.")
    available = re.search(r"^MemAvailable:\s*(\d+)\s+kB$", Path("/proc/meminfo").read_text(), re.M)
    require(available and int(available.group(1)) * 1024 >= 120 * GIB,
            "The host needs at least 120 GiB available RAM.")
    for limit, minimum in ((resource.RLIMIT_NOFILE, 72000), (resource.RLIMIT_NPROC, 65535)):
        value = resource.getrlimit(limit)[0]
        require(value == resource.RLIM_INFINITY or value >= minimum,
                "The worker service limits do not meet DRAGEN requirements.")
    mount = subprocess.run(["findmnt", "-n", "-o", "FSTYPE", "-T", str(run_dir)],
                           capture_output=True, text=True, timeout=10, check=False)
    require(mount.returncode == 0 and mount.stdout.strip() == "xfs"
            and run_dir.stat().st_dev != Path("/").stat().st_dev,
            "The worker needs the attached XFS work volume mounted before execution.")
    require(shutil.disk_usage(run_dir).free >= 400 * GIB, "The work volume needs at least 400 GiB free.")


def copy_pinned(opener, destination, expected_sha256, expected_size, emit, label):
    digest = hashlib.sha256()
    written = 0
    next_update = 4 * GIB
    with opener() as source, destination.open("xb") as output:
        while block := source.read(CHUNK):
            written += len(block)
            require(written <= expected_size, f"{label} is larger than the pinned dataset file.")
            output.write(block)
            digest.update(block)
            if written >= next_update:
                emit("Staging inputs", f"{label}: {written / GIB:.0f} of {expected_size / GIB:.0f} GiB staged.")
                next_update += 4 * GIB
    require(written == expected_size and digest.hexdigest() == expected_sha256,
            f"{label} does not match the pinned HG002 release.")
    emit("Staging inputs", f"{label} verified by SHA-256.")


def extract_reference(source, destination):
    destination.mkdir(mode=0o700)
    count = 0
    total = 0
    seen = set()
    with tarfile.open(source, "r|gz") as archive:
        for member in archive:
            relative = safe_relative(member.name)
            require(relative not in seen and len(seen) < 512, "Unexpected entries in the reference archive.")
            seen.add(relative)
            target = destination.joinpath(*relative.parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True, mode=0o700)
                continue
            require(member.isfile() and not member.issparse() and relative.parts,
                    "The reference archive may contain only directories and regular files.")
            count += 1
            total += member.size
            require(0 <= member.size and total <= REFERENCE_BYTES and count <= REFERENCE_FILES,
                    "The reference archive exceeds its pinned extraction limits.")
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with archive.extractfile(member) as path, target.open("xb") as output:
                shutil.copyfileobj(path, output, CHUNK)
            require(target.stat().st_size == member.size, "The reference archive is truncated.")
    require(count == REFERENCE_FILES and total == REFERENCE_BYTES
            and (destination / "hash_table.cfg").is_file() and (destination / "reference.bin").is_file(),
            "The extracted reference does not match the verified DRAGEN hash table.")


def fss_input(root, prefix, relative):
    root = root.resolve(strict=True)
    source = root.joinpath(*prefix.parts, *relative.parts).resolve(strict=True)
    require(source.is_relative_to(root), "A dataset path resolves outside the configured FSS mount.")
    descriptor = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise WorkerError("The FSS input is not a regular file.")
    return os.fdopen(descriptor, "rb")


def stage_inputs(cfg, objects, scratch, emit):
    prefix = safe_relative(cfg.get("input_prefix") or ".")
    files = {}
    names = {"fastq1": "HG002 R1", "fastq2": "HG002 R2", "reference_archive": "hg38 hash table"}
    source = cfg["data_source"]
    require(source in {"object", "fss"}, "The data source must be Object Storage or FSS.")
    if source == "fss":
        root = Path(cfg["fss_root"])
        filesystem = subprocess.run(["findmnt", "-n", "-o", "FSTYPE", "-T", str(root)],
                                    capture_output=True, text=True, timeout=10, check=False)
        require(filesystem.returncode == 0 and filesystem.stdout.strip() in {"nfs", "nfs4"},
                "The configured FSS mount is unavailable.")
    for key, (digest, size) in INPUTS.items():
        require(cfg.get(f"{key}_sha256") == digest, f"{names[key]} is configured with an unrecognized checksum.")
        relative = safe_relative(cfg[key])
        require(bool(relative.parts), f"{names[key]} file name is missing.")
        file_name = key + (".tar.gz" if key == "reference_archive" else ".fastq.gz")
        destination = scratch / file_name
        label = names[key]
        emit("Staging inputs", f"Copying {label} from {source} to the attached work volume.")

        def open_input():
            if source == "fss":
                return fss_input(root, prefix, relative)
            response = objects.get_object(cfg["namespace"], cfg["input_bucket"], str(prefix / relative))
            response.data.raw.decode_content = False
            return response.data.raw

        copy_pinned(open_input, destination, digest, size, emit, label)
        files[key] = destination
    emit("Staging inputs", "Extracting the verified hg38 hash table.")
    files["reference"] = scratch / "reference"
    extract_reference(files.pop("reference_archive"), files["reference"])
    (scratch / "reference_archive.tar.gz").unlink()
    return files


def read_key(cfg, secrets):
    response = secrets.get_secret_bundle(cfg["vault_secret_ocid"]).data
    key = base64.b64decode(response.secret_bundle_content.content, validate=True).decode("ascii").rstrip("\r\n")
    require(bool(re.fullmatch(r"[!-~]{20,512}", key)), "The Vault secret must contain one DRAGEN API key.")
    return key


def credential_directory():
    # systemd clears RuntimeDirectory on service stop, including interrupted jobs.
    path = Path(os.environ.get("RUNTIME_DIRECTORY", "/dev/shm"))
    filesystem = subprocess.run(["findmnt", "-n", "-o", "FSTYPE", "-T", str(path)],
                                capture_output=True, text=True, timeout=10, check=False)
    require(filesystem.returncode == 0 and filesystem.stdout.strip() == "tmpfs",
            "The worker needs a temporary memory-backed directory for its Illumina key.")
    return path


def command(dragen, threads, inputs, output, scratch, credential):
    return [str(dragen), "--sw-mode", "--num-threads", str(threads),
            "--enable-map-align", "true", "--enable-sort", "true", "--enable-duplicate-marking", "true",
            "--enable-map-align-output", "true", "--output-format", "BAM", "--enable-bam-indexing", "true",
            "--enable-targeted", "false", "--enable-sv", "false", "--enable-cnv", "false",
            "--enable-variant-annotation", "false", "--enable-variant-caller", "true",
            "--api-key-file", str(credential), "--ref-dir", str(inputs["reference"]),
            "--fastq-file1", str(inputs["fastq1"]), "--fastq-file2", str(inputs["fastq2"]),
            "--RGID", "HG002", "--RGSM", "HG002", "--output-directory", str(output),
            "--output-file-prefix", OUTPUT_PREFIX, "--intermediate-results-dir", str(scratch / "intermediate")]


def require_file(path):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size > 0,
            f"The expected output {path.name} is missing.")
    return path


def validated_metrics(output, transcript):
    require_file(output / f"{OUTPUT_PREFIX}.bam")
    require(any((output / f"{OUTPUT_PREFIX}.{suffix}").is_file() for suffix in ("bam.bai", "bai")),
            "The BAM index is missing.")
    for suffix in ("hard-filtered.vcf.gz", "hard-filtered.vcf.gz.tbi", "vc_metrics.csv"):
        require_file(output / f"{OUTPUT_PREFIX}.{suffix}")
    metrics = json.loads(require_file(output / f"{OUTPUT_PREFIX}.metrics.json").read_text())
    meta = metrics["metadata"]
    mapping = metrics["modules"]["mapAlign"]["globalMetrics"]
    reads = int(mapping["totalInputReads"]["value"])
    bases = int(mapping["totalBases"]["value"])
    require(reads == EXPECTED_READS and bases == EXPECTED_BASES,
            "DRAGEN reported input counts that differ from the pinned NIST dataset.")
    require(SOFTWARE_MODE.search(transcript + "\n" + json.dumps(meta.get("runInfo", {}))),
            "DRAGEN output did not confirm software mode.")
    try:
        run_uuid = str(UUID(meta["run_uuid"]))
    except (KeyError, ValueError):
        raise WorkerError("DRAGEN output does not contain a valid run UUID.") from None
    # Account, user and license fields are unnecessary for downloadable QC.
    metrics["metadata"] = {key: meta[key] for key in ("dragenVersion", "runInfo", "run_uuid", "timestamp") if key in meta}
    return metrics, {"input_reads": reads, "input_bases": bases, "dragen_run_uuid": run_uuid}


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def evidence_files(directory, extensions):
    files = []
    for path in sorted(directory.rglob("*")):
        require(not path.is_symlink(), "The report producer created an unexpected symbolic link.")
        if path.is_file() and path.suffix.lower() in extensions:
            require(0 < path.stat().st_size <= MAX_EVIDENCE_BYTES, "An evidence file has an unexpected size.")
            files.append(path)
    return files


def artifact(path, run_dir):
    return {"path": path.relative_to(run_dir).as_posix(), "name": path.name,
            "content_type": mimetypes.guess_type(path.name)[0] or "application/octet-stream"}


def finish_artifacts(job, run_dir, summary):
    evidence = run_dir / "evidence"
    report_dir = evidence / "report"
    entry = require_file(report_dir / f"{OUTPUT_PREFIX}.html")
    report = artifact(entry, run_dir)
    report["assets"] = {path.relative_to(report_dir).as_posix(): artifact(path, run_dir)
                        for path in evidence_files(report_dir, REPORT_FORMATS) if path != entry}
    write_json(evidence / "run-summary.json", summary)
    archive = run_dir / f"hg002-report-{job['id']}.zip"
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED) as package:
        for path in evidence_files(evidence, EVIDENCE_FORMATS):
            package.write(path, path.relative_to(evidence))
    return {"summary": summary, "report": report, "package": artifact(archive, run_dir)}


def upload_results(cfg, objects, sdk, job, run_dir, result, emit):
    root = f"runs/{job['id']}"
    bucket = cfg["results_bucket"]
    namespace = cfg["namespace"]
    uploader = sdk.object_storage.UploadManager(objects, allow_parallel_uploads=False)
    entries = [result["report"], *result["report"]["assets"].values(), result["package"]]
    for descriptor in entries:
        path = run_dir / descriptor["path"]
        relative = path.relative_to(run_dir / "evidence").as_posix() if path.is_relative_to(run_dir / "evidence") else path.name
        name = f"{root}/{relative}"
        emit("Uploading results", f"Uploading {path.name} to the private results bucket.")
        uploader.upload_file(namespace, bucket, name, str(path), content_type=descriptor["content_type"],
                             if_none_match="*")
        uploaded = objects.head_object(namespace, bucket, name)
        require(int(uploaded.headers["content-length"]) == path.stat().st_size,
                "Object Storage did not confirm the uploaded report length.")
    result["summary"]["object_storage"] = {"bucket": bucket, "prefix": root + "/"}
    result["summary"]["export_status"] = "uploaded"


def run_oci(config, job, run_dir, emit):
    import oci as sdk

    cfg = config["oci"]
    limit = cfg["bic_limit"]
    require(type(limit) in (int, float) and math.isfinite(limit) and limit >= FOUNDATION_BIC,
            "The configured BIC allowance is below the HG002 Foundation planning estimate.")
    emit("Checking host", "Checking AVX2, RAM, CPU allowance, service limits, and the XFS work disk.")
    check_host(run_dir, job["threads"])
    dragen = Path(cfg.get("dragen_binary", "/opt/dragen/4.6.2/bin/dragen"))
    reports = Path(cfg.get("reports_binary", "/usr/bin/dragen-reports"))
    manifest = Path(cfg.get("reports_manifest", "/opt/dragen-reports/manifests/germline_wgs.json"))
    require(os.access(dragen, os.X_OK) and os.access(reports, os.X_OK) and manifest.is_file(),
            "The checked DRAGEN and Illumina Output Reports packages are required on this VM.")
    version = run_command([str(dragen), "--sw-mode", "--version"], "Checking host", emit, timeout=60, cwd=run_dir)
    require(re.search(r"(?<![\d.])4\.6\.2(?![\d.])", version), "The worker requires DRAGEN 4.6.2.")
    signer = sdk.auth.signers.InstancePrincipalsSecurityTokenSigner()
    settings = {"region": cfg["region"]}
    objects = sdk.object_storage.ObjectStorageClient(settings, signer=signer, timeout=(10, 90))
    secrets = sdk.secrets.SecretsClient(settings, signer=signer, timeout=(10, 30))
    require(objects.get_bucket(cfg["namespace"], cfg["results_bucket"]).data.public_access_type == "NoPublicAccess",
            "The configured results bucket must be private.")
    outputs = run_dir / "analysis"
    outputs.mkdir(mode=0o700)
    report_dir = run_dir / "evidence" / "report"
    report_dir.mkdir(mode=0o700, parents=True)
    with tempfile.TemporaryDirectory(prefix="work-", dir=run_dir) as temporary:
        scratch = Path(temporary)
        inputs = stage_inputs(cfg, objects, scratch, emit)
        emit("Checking license", "Checking the pre-run Illumina metering preview. The preview is unbilled.")
        key = read_key(cfg, secrets)
        (scratch / "intermediate").mkdir(mode=0o700)
        with tempfile.TemporaryDirectory(prefix="dragen-key-", dir=credential_directory()) as credential_dir:
            credential = Path(credential_dir) / "key"
            descriptor = os.open(credential, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(descriptor, "w", encoding="ascii") as handle:
                handle.write(f"{key}\n")
            argv = command(dragen, job["threads"], inputs, outputs, scratch, credential)
            preview = run_command([*argv, "--metering-preview"], "Checking license", emit,
                                  secret=key, timeout=600, cwd=scratch)
            estimate = foundation_estimate(preview, limit)
            emit("Running DRAGEN", f"Verified Foundation preview. Projected charge: {estimate:g} BIC.")
            started = time.monotonic()
            logs = run_command(argv, "Running DRAGEN", emit, secret=key, timeout=12 * 3600, cwd=scratch)
            elapsed = round(time.monotonic() - started, 1)
    emit("Preparing report", "Checking DRAGEN outputs and rendering the native Illumina report.")
    metrics, counts = validated_metrics(outputs, logs)
    run_command([str(reports), "-d", str(outputs), "-o", str(report_dir / f"{OUTPUT_PREFIX}.html"),
                 "-m", str(manifest)], "Preparing report", emit, secret=key, timeout=900, cwd=run_dir, stream=False)
    for page in evidence_files(report_dir, REPORT_FORMATS):
        content = page.read_bytes()
        require(key.encode("ascii") not in content, "The native report contains protected credential text.")
    evidence = run_dir / "evidence"
    qc_dir = evidence / "qc"
    qc_dir.mkdir(mode=0o700)
    write_json(qc_dir / "metrics.json", json.loads(clean_line(json.dumps(metrics), secret=key)))
    for csv_path in outputs.glob(f"{OUTPUT_PREFIX}.*.csv"):
        require(not csv_path.is_symlink() and csv_path.stat().st_size <= MAX_EVIDENCE_BYTES,
                "A QC metrics file is unreadable or exceeds the evidence limit.")
        (qc_dir / csv_path.name).write_text(clean_line(csv_path.read_text(), key), encoding="utf-8")
    summary = {"mode": "oci", "dataset": "HG002 35×", "workflow": "Germline Foundation",
               "dragen_version": PROFILE_VERSION, "software_mode": True, "threads": job["threads"],
               "analysis_seconds": elapsed, "estimated_bic": estimate,
               "verified_input_sha256": {name: item[0] for name, item in INPUTS.items()}, **counts}
    result = finish_artifacts(job, run_dir, summary)
    try:
        upload_results(cfg, objects, sdk, job, run_dir, result, emit)
    except (sdk.exceptions.ServiceError, OSError, WorkerError, KeyError, ValueError):
        # The licensed analysis and report already finished. Keep the local files
        # available if delivering the private Object Storage copy fails.
        result["summary"]["export_status"] = "failed"
        emit("Export incomplete", "Object Storage export failed. Download the report from this portal; the analysis is complete.")
    return result


def run_demo(config, job, run_dir, emit):
    pause = config.get("demo_delay_seconds", 0.6)
    summary = {"mode": "demo", "dataset": "HG002 35×", "workflow": "Germline Foundation",
               "threads": job["threads"], "estimated_bic": 0}
    for stage, message in (
        ("Checking host", "Local preview worker ready. This is a synthetic run."),
        ("Staging inputs", "Previewing the pinned HG002 35× paired reads and hg38 reference."),
        ("Checking license", "Local preview skips Illumina authentication and metering."),
        ("Running DRAGEN", "Simulating DRAGEN software-mode alignment."),
        ("Running DRAGEN", "Simulating germline variant calling and output checks."),
        ("Preparing report", "Creating a sample HTML report and downloadable evidence package."),
    ):
        emit(stage, message)
        time.sleep(pause)
    report_dir = run_dir / "evidence" / "report"
    report_dir.mkdir(mode=0o700, parents=True)
    name = escape(job["label"] or "HG002 35×")
    (report_dir / f"{OUTPUT_PREFIX}.html").write_text(
        '<!doctype html><html lang="en"><meta charset="utf-8"><title>HG002 demo report</title>'
        '<main><h1>HG002 35× demonstration report</h1>'
        f'<p>Run: {name}</p><p>Workflow: Germline Foundation</p>'
        '<p>This report uses synthetic progress. No sequencing data was analyzed and no credits were used.</p>'
        '</main></html>\n', encoding="utf-8",
    )
    return finish_artifacts(job, run_dir, summary)


def run(config, job, run_dir, emit):
    """Execute one admitted job and return descriptors for its completed report."""
    require(job.get("dataset_id") == "hg002-35x" and job.get("workflow_id") == "germline",
            "Only the validated HG002 35× Germline Foundation profile is supported.")
    try:
        canonical_id = str(UUID(job["id"]))
    except (KeyError, ValueError, TypeError):
        raise WorkerError("The run ID is invalid.") from None
    require(canonical_id == job["id"] and run_dir.is_dir() and not run_dir.is_symlink(), "The run directory is invalid.")
    require(type(job["threads"]) is int and 16 <= job["threads"] <= 64, "Select between 16 and 64 threads.")
    mode = config.get("mode")
    if mode == "demo":
        return run_demo(config, job, run_dir, emit)
    require(mode == "oci", "The configured worker mode is unsupported.")
    try:
        return run_oci(config, job, run_dir, emit)
    except WorkerError:
        raise
    except ModuleNotFoundError:
        raise WorkerError("A required worker dependency is missing. Check the VM bootstrap status.") from None
    except (KeyError, TypeError, ValueError):
        raise WorkerError("The VM configuration or a provider response did not match the worker profile.") from None
    except Exception:
        raise WorkerError("A storage, license, or analysis operation failed. Review the last recorded stage.") from None
