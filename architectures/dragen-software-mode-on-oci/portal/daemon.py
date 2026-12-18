"""Run at most one analysis and recover job state independently of the web API."""
import argparse
import fcntl
import json
import os
import signal
import threading
from pathlib import Path

from .state import State, load_config
from .worker import WorkerError, run


def share_artifacts(run_dir, result):
    """Allow the web process to read only the files returned by the worker."""
    root = run_dir.resolve()
    for kind in ("report", "package"):
        artifact = result.get(kind)
        if artifact is None:
            continue
        for item in (artifact, *(artifact.get("assets") or {}).values()):
            path = (root / item["path"]).resolve(strict=True)
            if not path.is_relative_to(root) or not path.is_file():
                raise WorkerError("The run returned an invalid result path.")
            path.chmod(0o640)
            for parent in path.parents:
                if parent == root:
                    break
                parent.chmod(0o2750)


def consume(config):
    state = State(config["state_dir"])
    runs_dir = state.directory / "runs"
    runs_dir.mkdir(mode=0o750, exist_ok=True)
    runs_dir.chmod(0o2750)
    stopped = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    signal.signal(signal.SIGINT, lambda *_: stopped.set())
    with (state.directory / "worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("A portal worker is already active.")
        state.recover_interrupted()
        while not stopped.is_set():
            job = state.claim()
            if job is None:
                stopped.wait(0.5)
                continue
            run_id = job["id"]
            try:
                run_dir = runs_dir / run_id
                run_dir.mkdir(mode=0o750)
                run_dir.chmod(0o2750)
                result = run(config, job, run_dir, lambda stage, log=None: state.progress(run_id, stage, log))
                if not result.get("package"):
                    raise WorkerError("The workflow did not generate a report package.")
                json.dumps(result)
                share_artifacts(run_dir, result)
            except WorkerError as exc:
                state.finish(run_id, "failed", error=str(exc))
            except Exception as exc:
                print(f"Run {run_id} failed ({type(exc).__name__}).", flush=True)
                state.finish(run_id, "failed", error="Unexpected worker error. Review the VM service log.")
            else:
                state.finish(run_id, "completed", result=result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    args = parser.parse_args()
    os.umask(0o007)
    consume(load_config(args.config))


if __name__ == "__main__":
    main()
