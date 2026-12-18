"""Start the loopback-only portal and the synthetic local worker."""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from .server import PortalServer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default=8080, type=int)
    parser.add_argument("--state-dir", default=Path(".local-demo"), type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    config = {
        "mode": "demo",
        "state_dir": str(args.state_dir.resolve()),
        "min_threads": 16,
        "max_threads": 64,
        "default_threads": 64,
    }
    with PortalServer(config, args.port) as server, tempfile.TemporaryDirectory(prefix="dragen-demo-") as directory:
        config_file = Path(directory) / "config.json"
        config_file.write_text(json.dumps(config), encoding="utf-8")
        worker = subprocess.Popen([sys.executable, "-m", "portal.daemon", "--config", str(config_file)])
        print(f"Local DRAGEN demo at {server.origin}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            worker.terminate()
            try:
                worker.wait(timeout=20)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait()


if __name__ == "__main__":
    main()
