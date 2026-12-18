#!/usr/bin/env python3
"""Build the portal runtime and OCI Resource Manager stack archives."""
import gzip
import hashlib
import io
import tarfile
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent
IMPLEMENTATION = (
    "__init__.py", "daemon.py", "server.py", "state.py", "worker.py",
    "static/app.js", "static/index.html", "static/styles.css",
)
STACK = (
    ".terraform.lock.hcl", "versions.tf", "main.tf", "network.tf", "image.tf", "variables.tf", "outputs.tf", "schema.yaml",
    "guest/bootstrap.py", "guest/bootstrap.sh", "guest/bootstrap.service", "guest/certificate.sh", "guest/Caddyfile.tftpl",
)


def write_portal(destination):
    with destination.open("wb") as output, gzip.GzipFile(fileobj=output, mode="wb", filename="", mtime=0) as zipped:
        with tarfile.open(fileobj=zipped, mode="w") as archive:
            for name in IMPLEMENTATION:
                pathname = "portal/" + name
                source = ROOT / pathname
                if not source.is_file() or source.is_symlink():
                    raise ValueError(f"Missing regular runtime file {pathname}")
                contents = source.read_bytes()
                header = tarfile.TarInfo(pathname)
                header.size, header.mode = len(contents), 0o644
                archive.addfile(header, io.BytesIO(contents))


def write_stack(destination):
    with zipfile.ZipFile(destination, "w") as archive:
        for name in STACK:
            source = ROOT / "terraform" / name
            if not source.is_file() or source.is_symlink():
                raise ValueError(f"Missing regular stack file {name}")
            header = zipfile.ZipInfo(name)
            header.external_attr = 0o644 << 16
            archive.writestr(header, source.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)


def main():
    folder = ROOT / "dist"
    folder.mkdir(exist_ok=True)
    for name, builder in (("portal.tar.gz", write_portal), ("resource-manager-stack.zip", write_stack)):
        destination = folder / name
        builder(destination)
        digest = hashlib.sha256(destination.read_bytes()).hexdigest()
        destination.with_name(name + ".sha256").write_text(f"{digest}  {destination.name}\n", encoding="ascii")
        print(f"{digest}  {destination}")


if __name__ == "__main__":
    main()
