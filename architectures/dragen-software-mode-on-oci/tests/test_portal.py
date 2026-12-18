"""Exercise duplicate prevention, process recovery and the complete local demo."""
import io
import json
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from portal.server import PortalServer
from portal.state import Conflict, State


JOB = {
    "label": "HG002 local test",
    "dataset_id": "hg002-35x",
    "workflow_id": "germline",
    "threads": 64,
    "confirm": True,
}


class PortalTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        config = {
            "mode": "demo",
            "state_dir": self.folder.name,
            "demo_delay_seconds": 0.01,
            "default_threads": 64,
            "max_threads": 64,
        }
        self.server = PortalServer(config, 0)
        self.addCleanup(self.server.server_close)
        self.origin = self.server.origin
        self.api = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.api.start()
        self.addCleanup(self.api.join, 3)
        self.addCleanup(self.server.shutdown)
        config_path = Path(self.folder.name) / "config.json"
        config_path.write_text(json.dumps(config))
        self.worker_args = [sys.executable, "-m", "portal.daemon", "--config", str(config_path)]

    def worker(self):
        process = subprocess.Popen(self.worker_args)

        def stop():
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()

        self.addCleanup(stop)
        return process

    def submit(self, key, *, job=None, origin=None):
        request = Request(self.origin + "/api/runs", data=json.dumps(job or JOB).encode(), headers={
            "Content-Type": "application/json",
            "Idempotency-Key": key,
            "Origin": origin or self.origin,
        })
        with urlopen(request, timeout=5) as response:
            return response.status, json.load(response)["run"]

    def test_origin_and_host(self):
        with self.assertRaises(HTTPError) as invalid_origin:
            self.submit(str(uuid.uuid4()), origin="https://other.example")
        self.assertEqual(invalid_origin.exception.code, 403)
        invalid_origin.exception.close()
        other_host = Request(self.origin + "/api/runs", headers={"Host": "other.example"})
        with self.assertRaises(HTTPError) as invalid_host:
            urlopen(other_host, timeout=5)
        self.assertEqual(invalid_host.exception.code, 421)
        invalid_host.exception.close()

    def test_ui_assets_have_explicit_content_types(self):
        assets = (
            ("/", "text/html", b"<!doctype html>"),
            ("/styles.css", "text/css", b":root"),
            ("/app.js", "text/javascript", b'"use strict";'),
        )
        for path, content_type, signature in assets:
            with self.subTest(path=path), urlopen(self.origin + path, timeout=3) as response:
                self.assertEqual(response.headers.get_content_type(), content_type)
                self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
                self.assertTrue(response.read(len(signature)).startswith(signature))

    def test_demo_round_trip(self):
        key = str(uuid.uuid4())
        job = dict(JOB, label="")
        created, queued = self.submit(key, job=job)
        self.assertEqual((created, queued["status"]), (201, "queued"))
        self.assertEqual(queued["label"], "HG002 · 35×")
        duplicate, same = self.submit(key, job=job)
        self.assertEqual((duplicate, same["id"]), (200, queued["id"]))
        with self.assertRaises(HTTPError) as conflict:
            self.submit(str(uuid.uuid4()))
        self.assertEqual(conflict.exception.code, 409)
        conflict.exception.close()
        with self.assertRaises(HTTPError) as mismatch:
            self.submit(key, job=dict(JOB, label="A changed submission"))
        self.assertEqual(mismatch.exception.code, 409)
        mismatch.exception.close()
        self.worker()
        run_path = self.origin + "/api/runs/" + queued["id"]
        with urlopen(run_path + "/events", timeout=8) as response:
            self.assertEqual(response.headers.get_content_type(), "text/event-stream")
            progress = response.read().decode()
        self.assertIn("Simulating DRAGEN", progress)
        self.assertIn('"status": "completed"', progress)
        cursor = [line.removeprefix("id: ") for line in progress.splitlines() if line.startswith("id: ")][-1]
        with urlopen(Request(run_path + "/events", headers={"Last-Event-ID": cursor}), timeout=3) as response:
            replay = response.read().decode()
            self.assertIn('"status": "completed"', replay)
            self.assertNotIn("Simulating DRAGEN", replay)
        with urlopen(self.origin + "/api/runs", timeout=3) as response:
            runs = json.load(response)["runs"]
        self.assertEqual(len(runs), 1)
        run = runs[0]
        self.assertEqual((run["id"], run["status"]), (queued["id"], "completed"))
        with urlopen(self.origin + run["downloads"]["report"], timeout=3) as response:
            self.assertIn("sandbox allow-scripts", response.headers["Content-Security-Policy"])
            self.assertIn(b"demonstration report", response.read())
        with urlopen(self.origin + run["downloads"]["package"], timeout=3) as response:
            self.assertTrue(response.headers["Content-Disposition"].startswith("attachment;"))
            archive = zipfile.ZipFile(io.BytesIO(response.read()))
            with archive:
                self.assertIsNone(archive.testzip())
                self.assertIn("report/hg002-35x.html", archive.namelist())
                self.assertEqual(json.loads(archive.read("run-summary.json"))["estimated_bic"], 0)


class StateTest(unittest.TestCase):
    def test_atomic_admission_and_interruption(self):
        with tempfile.TemporaryDirectory() as directory:
            state = State(directory)

            def attempt(_):
                try:
                    return state.submit(str(uuid.uuid4()), JOB)[0]
                except Conflict:
                    return None

            with ThreadPoolExecutor(max_workers=6) as executor:
                admitted = [run for run in executor.map(attempt, range(6)) if run is not None]
            self.assertEqual(len(admitted), 1)
            claimed = state.claim()
            state = State(directory)
            state.recover_interrupted()
            self.assertEqual(state.get(claimed["id"])["status"], "interrupted")
            self.assertIsNone(state.claim())


if __name__ == "__main__":
    unittest.main()
