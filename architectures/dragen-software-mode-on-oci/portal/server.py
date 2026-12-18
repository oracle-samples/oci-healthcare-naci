"""Serve the browser interface, job API, live events, and completed artifacts."""
import argparse
import json
import mimetypes
import os
import re
import shutil
import time
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from .state import Conflict, DATASET, State, WORKFLOW, load_config, view


STATIC = Path(__file__).with_name("static")
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}
UI_CSP = (
    "default-src 'self'; object-src 'none'; base-uri 'none'; "
    "frame-ancestors 'none'; form-action 'self'"
)
REPORT_CSP = (
    "sandbox allow-scripts allow-popups allow-downloads; default-src 'none'; "
    "script-src 'self' 'unsafe-inline' blob:; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; font-src 'self' data:; frame-src 'self' blob:; "
    "base-uri 'none'; form-action 'none'"
)
RUN_PATH = re.compile(r"^/api/runs/([0-9a-f-]{36})(/.*)?$")
MAX_REQUEST_BYTES = 4096


class PortalServer(ThreadingHTTPServer):
    def __init__(self, config, port):
        self.config = config
        self.state = State(config["state_dir"])
        self.origin = None
        host = config.get("hostname", "")
        if config["mode"] == "oci":
            if not re.fullmatch(r"[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+", host):
                raise ValueError("Set hostname to the portal's HTTPS DNS name.")
            self.origin = "https://" + host.lower()
        super().__init__(("127.0.0.1", port), PortalHandler)
        if self.origin is None:
            self.origin = f"http://127.0.0.1:{self.server_port}"
        self.authority = urlsplit(self.origin).netloc


class PortalHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "DRAGEN-Portal"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def log_message(self, *args):
        """Leave request paths out of the service log."""

    def begin(self, code, content_type, *, length=None, csp=UI_CSP, headers=None):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", csp)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if length is not None:
            self.send_header("Content-Length", str(length))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def json_response(self, response, code=HTTPStatus.OK):
        body = json.dumps(response, ensure_ascii=False).encode()
        self.begin(code, "application/json; charset=utf-8", length=len(body))
        self.wfile.write(body)

    def reject(self, code, message):
        self.json_response({"error": message}, code)

    def known_host(self):
        hosts = self.headers.get_all("Host") or []
        if len(hosts) == 1 and hosts[0].lower() == self.server.authority:
            return True
        self.close_connection = True
        self.reject(HTTPStatus.MISDIRECTED_REQUEST, "Open the portal using its configured hostname.")
        return False

    def do_GET(self):
        try:
            if self.known_host():
                self.get(urlsplit(self.path))
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True

    def get(self, target):
        path = target.path
        if path in STATIC_FILES:
            name, content_type = STATIC_FILES[path]
            self.send_file(STATIC / name, content_type)
        elif path == "/healthz":
            self.json_response({"ok": True})
        elif path == "/api/config":
            config = self.server.config
            self.json_response({
                "mode": config["mode"],
                "datasets": [DATASET],
                "workflows": [WORKFLOW],
                "min_threads": config.get("min_threads", 16),
                "max_threads": config["max_threads"],
                "default_threads": config["default_threads"],
            })
        elif path == "/api/runs":
            self.json_response({"runs": self.server.state.list_runs()})
        elif match := RUN_PATH.fullmatch(path):
            run_id, tail = match.groups()
            row = self.server.state.get(run_id)
            if row is None:
                self.reject(HTTPStatus.NOT_FOUND, "Run not found.")
            elif tail is None:
                self.json_response({"run": view(row)})
            elif tail == "/events":
                self.stream(run_id)
            elif tail.startswith("/download/") and row["status"] == "completed":
                self.download(row, unquote(tail.removeprefix("/download/")))
            else:
                self.reject(HTTPStatus.NOT_FOUND, "Result not found.")
        else:
            self.reject(HTTPStatus.NOT_FOUND, "Page not found.")

    def do_POST(self):
        try:
            self.submit()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True

    def submit(self):
        if not self.known_host():
            return
        # Close on a rejected request with an unread body.
        self.close_connection = True
        if self.path != "/api/runs":
            self.reject(HTTPStatus.NOT_FOUND, "Page not found.")
            return
        if self.headers.get_all("Origin") != [self.server.origin]:
            self.reject(HTTPStatus.FORBIDDEN, "Submit runs from this portal.")
            return
        lengths = self.headers.get_all("Content-Length") or []
        if (self.headers.get_content_type() != "application/json"
                or self.headers.get("Transfer-Encoding")
                or len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,5}", lengths[0])
                or not 0 < int(lengths[0]) <= MAX_REQUEST_BYTES):
            self.reject(HTTPStatus.BAD_REQUEST, "Use a small JSON run request.")
            return
        try:
            request_key = str(uuid.UUID(self.headers.get("Idempotency-Key", "")))
            job = json.loads(self.rfile.read(int(lengths[0])))
            self.validate_job(job)
        except (ValueError, TypeError) as exc:
            self.reject(HTTPStatus.BAD_REQUEST, str(exc))
            return
        try:
            run, created = self.server.state.submit(request_key, job)
        except Conflict as exc:
            self.reject(HTTPStatus.CONFLICT, str(exc))
            return
        self.json_response({"run": run}, HTTPStatus.CREATED if created else HTTPStatus.OK)

    def validate_job(self, job):
        if not isinstance(job, dict) or set(job) != {"dataset_id", "workflow_id", "label", "threads", "confirm"}:
            raise ValueError("Select a dataset, workflow, run name, and thread count.")
        if job["dataset_id"] != DATASET["id"] or job["workflow_id"] != WORKFLOW["id"]:
            raise ValueError("Select the available HG002 dataset and germline workflow.")
        label = job["label"]
        if not isinstance(label, str) or len(label) > 80 or (label and not label.isprintable()):
            raise ValueError("Use up to 80 printable characters in the run name.")
        job["label"] = label.strip() or DATASET["label"]
        threads = job["threads"]
        config = self.server.config
        minimum, maximum = config.get("min_threads", 16), config["max_threads"]
        if type(threads) is not int or not minimum <= threads <= maximum:
            raise ValueError(f"Select between {minimum} and {maximum} analysis threads.")
        if job["confirm"] is not True:
            raise ValueError("Confirm this run before submitting it.")

    def stream(self, run_id):
        last = self.headers.get("Last-Event-ID", "0")
        if not re.fullmatch(r"[0-9]{1,18}", last):
            self.reject(HTTPStatus.BAD_REQUEST, "Invalid progress cursor.")
            return
        after = int(last)
        self.close_connection = True
        self.begin(HTTPStatus.OK, "text/event-stream; charset=utf-8", headers={
            "Connection": "close", "X-Accel-Buffering": "no",
        })
        self.wfile.write(b"retry: 1000\n\n")
        heartbeat = time.monotonic()
        while True:
            events, terminal = self.server.state.read_events(run_id, after)
            for event in events:
                after = event["id"]
                self.wfile.write(f"id: {after}\nevent: update\ndata: {event['payload']}\n\n".encode())
            if terminal and not events:
                # A reconnect after the final event still receives the final state.
                data = json.dumps({"run": view(self.server.state.get(run_id))})
                self.wfile.write(f"event: update\ndata: {data}\n\n".encode())
                self.wfile.flush()
                return
            if time.monotonic() - heartbeat >= 10:
                self.wfile.write(b": heartbeat\n\n")
                heartbeat = time.monotonic()
            self.wfile.flush()
            if not events:
                time.sleep(0.4)

    def send_file(self, path, content_type, *, csp=UI_CSP, download=None):
        extra = {}
        if download is not None:
            extra["Content-Disposition"] = "attachment; filename*=UTF-8''" + quote(download, safe="")
        try:
            file = path.open("rb")
        except OSError:
            self.reject(HTTPStatus.NOT_FOUND, "File not found.")
            return
        with file:
            self.begin(HTTPStatus.OK, content_type, length=path.stat().st_size, csp=csp, headers=extra)
            shutil.copyfileobj(file, self.wfile, length=256 * 1024)

    def download(self, row, relative):
        result = json.loads(row["result"])
        artifact = None
        report = result.get("report")
        if relative == "package":
            artifact = result.get("package")
        elif relative.startswith("report/") and report is not None:
            key = relative.removeprefix("report/")
            artifact = report if key == report["name"] else report.get("assets", {}).get(key)
        if artifact is not None:
            root = (self.server.state.directory / "runs" / row["id"]).resolve()
            path = (root / artifact["path"]).resolve()
            if path.is_relative_to(root) and path.is_file():
                attachment = artifact["name"] if relative == "package" else None
                csp = UI_CSP if attachment else REPORT_CSP
                self.send_file(path, artifact["content_type"], csp=csp, download=attachment)
                return
        self.reject(HTTPStatus.NOT_FOUND, "Result file not found.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    os.umask(0o007)
    with PortalServer(load_config(args.config), args.port) as server:
        print(f"DRAGEN portal ready at {server.origin}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
