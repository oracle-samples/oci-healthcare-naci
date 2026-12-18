"""Prepare a newly provisioned portal host using its OCI instance principal."""

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import time
from urllib.request import Request, urlopen

import oci


IMDS = "http://169.254.169.254/opc/v2/instance/"
OCI_READINESS_WAIT = 75 * 60
ATTACHMENT_WAIT = 15 * 60
DEVICE_WAIT = 3 * 60
ARTIFACT_FILENAMES = {
    "portal": "portal.tar.gz",
    "dragen_rpm": "dragen.rpm",
    "reports_rpm": "dragen-reports.rpm",
    "caddy": "caddy",
    "lego": "lego",
}


def log(message):
    print(f"dragen-bootstrap: {message}", flush=True)


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def capture(*command):
    return subprocess.check_output(command, text=True).strip()


def identity():
    request = Request(IMDS, headers={"Authorization": "Bearer Oracle"})
    with urlopen(request, timeout=10) as response:
        return json.load(response)["id"]


def retry_oci(action, description, deadline, signer=None):
    """Wait for new instance-principal permissions and transient OCI connectivity."""
    last_reason, next_report = "", 0
    refresh = False
    while True:
        try:
            if refresh:
                signer.refresh_security_token()
                refresh = False
            return action()
        except oci.exceptions.ServiceError as error:
            code = error.code if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,79}", error.code or "") else "Unknown"
            status = f"OCI HTTP {error.status} ({code})"
            if error.status in (401, 403, 404):
                reason = f"{status}. Check the VM's dynamic group, scoped IAM policies, and configured resource."
                refresh = signer is not None
            elif error.status == 429 or error.status >= 500:
                reason = f"{status}. OCI API is temporarily unavailable."
            else:
                raise RuntimeError(f"{description}: {status}. Check the stack inputs.") from None
        except OSError as error:
            reason = f"{type(error).__name__}. Check the service route, DNS, and outbound HTTPS."

        now = time.monotonic()
        if now >= deadline:
            raise RuntimeError(f"{description}: OCI readiness deadline reached. {reason}")
        if reason != last_reason or now >= next_report:
            log(f"{description}: retrying. {reason}")
            last_reason, next_report = reason, now + 300
        time.sleep(min(30, deadline - now))


def wait_for_attachment(client, work, signer, deadline):
    instance_id = retry_oci(identity, "Read instance identity", deadline)
    wait_started = None
    next_report = 0
    while True:
        attachments = retry_oci(
            lambda: client.list_volume_attachments(
                work["compartment_ocid"], instance_id=instance_id, volume_id=work["volume_ocid"],
            ).data,
            "Inspect work volume attachment", deadline, signer,
        )
        matches = [row for row in attachments if row.lifecycle_state == "ATTACHED"]
        if matches:
            break
        now = time.monotonic()
        if wait_started is None:
            wait_started = now
        if now - wait_started >= ATTACHMENT_WAIT:
            raise RuntimeError("OCI API responded, but the expected work volume never reached ATTACHED.")
        if now >= next_report:
            log("OCI API responded. Waiting for the work volume attachment to reach ATTACHED.")
            next_report = now + 60
        time.sleep(10)

    check(len(matches) == 1, "Expected a single attachment for this volume")
    attachment = matches[0]
    check(attachment.attachment_type == "paravirtualized", "Expected a paravirtualized work volume attachment")
    check(attachment.device == work["device"], f"OCI attachment device does not match {work['device']}")
    check(attachment.is_pv_encryption_in_transit_enabled, "Work volume attachment lacks in-transit encryption")
    log(f"OCI verified the encrypted work volume attachment. Waiting for {work['device']}.")
    device_deadline = time.monotonic() + DEVICE_WAIT
    while not Path(work["device"]).exists():
        if time.monotonic() >= device_deadline:
            raise RuntimeError(
                f"OCI reports the work volume attached, but {work['device']} is missing in the guest. "
                "Check consistent volume naming and udev on the VM."
            )
        time.sleep(5)


def add_fstab(source, target, filesystem, options):
    fstab = Path("/etc/fstab")
    lines = fstab.read_text().splitlines()
    existing = [line.split()[:4] for line in lines if line.strip() and not line.lstrip().startswith("#")]
    entry = [source, target, filesystem, options]
    for row in existing:
        if len(row) >= 2 and row[1] == target:
            check(row == entry, f"Existing fstab entry for {target} differs")
            return
    with fstab.open("a") as stream:
        stream.write("\n" + " ".join(entry) + " 0 0\n")


def prepare_work_disk(work):
    disk = Path(work["device"]).resolve(strict=True)
    check(disk.is_block_device() and capture("lsblk", "-dnro", "TYPE", str(disk)) == "disk",
          "The verified attachment must resolve to a whole block device")
    root_device = capture("findmnt", "-no", "SOURCE", "/")
    root_parents = {Path(name).resolve() for name in capture(
        "lsblk", "-snrpo", "NAME", root_device
    ).splitlines()}
    check(disk not in root_parents, "The work device overlaps the boot filesystem")
    check(len(capture("lsblk", "-nrpo", "NAME", str(disk)).splitlines()) == 1,
          "The work device unexpectedly contains child partitions")
    capacity = int(capture("blockdev", "--getsize64", str(disk)))
    check(work["size_gb"] * 10**9 <= capacity <= work["size_gb"] * 2**30,
          "The work device capacity does not match the stack volume")

    marker = Path("/etc/dragen-portal/work-volume.json")
    if marker.exists():
        saved = json.loads(marker.read_text())
        check(saved["volume_ocid"] == work["volume_ocid"], "The recorded volume OCID differs")
        check(saved["uuid"] == capture("blkid", "-s", "UUID", "-o", "value", str(disk)),
              "The recorded work volume UUID does not match")
        uuid = saved["uuid"]
    else:
        check(not capture("lsblk", "-dnro", "MOUNTPOINT", str(disk)), "The work device is mounted")
        check(not capture("wipefs", "--no-act", "--noheadings", "--output", "TYPE", str(disk)),
              "Refusing to format a work device with any existing signature")
        subprocess.run(["mkfs.xfs", "-L", "dragen_work", str(disk)], check=True)
        uuid = capture("blkid", "-s", "UUID", "-o", "value", str(disk))
        check(bool(uuid), "Failed to determine work volume UUID")
        marker_pending = marker.with_suffix(".new")
        marker_pending.touch(mode=0o600, exist_ok=False)
        marker_pending.write_text(json.dumps({"volume_ocid": work["volume_ocid"], "uuid": uuid}) + "\n")
        marker_pending.replace(marker)

    Path("/work").mkdir(mode=0o755, exist_ok=True)
    add_fstab(f"UUID={uuid}", "/work", "xfs", "defaults,nodev,nosuid")
    if subprocess.run(["mountpoint", "-q", "/work"]).returncode != 0:
        subprocess.run(["mount", "/work"], check=True)
    check(capture("findmnt", "-nro", "UUID", "--mountpoint", "/work") == uuid,
          "Mounted work filesystem UUID differs from the stack volume")


def download_artifacts(client, config, folder, signer, deadline):
    namespace = config["portal"]["oci"]["namespace"]
    for role, filename in ARTIFACT_FILENAMES.items():
        artifact = config["artifacts"][role]
        checksum = artifact["sha256"].lower()
        check(re.fullmatch("[a-f0-9]{64}", checksum), f"Invalid digest for {role}")
        log(f"Downloading and verifying deployment artifact {role}.")
        response = retry_oci(
            lambda: client.get_object(namespace, config["artifact_bucket"], artifact["object"]),
            f"Read deployment artifact {role}", deadline, signer,
        )
        download = folder / filename
        digest = hashlib.sha256()
        try:
            with download.open("xb") as output:
                for chunk in response.data.raw.stream(1024 * 1024, decode_content=False):
                    digest.update(chunk)
                    output.write(chunk)
        finally:
            response.data.close()
        check(digest.hexdigest() == checksum, f"SHA-256 verification failed for {role}")


def install_bundle(archive, destination):
    destination.mkdir(mode=0o755, exist_ok=True)
    total_bytes = 0
    with tarfile.open(archive, "r|gz") as bundle:
        for index, member in enumerate(bundle):
            path = PurePosixPath(member.name)
            total_bytes += member.size
            check(index < 1000 and total_bytes < 64 * 2**20, "Portal bundle exceeds bootstrap limits")
            check(path.parts[:1] == ("portal",) and ".." not in path.parts,
                  "Portal bundle entries must be inside portal/")
            target = destination.joinpath(*path.parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                check(member.isfile(), "Portal bundle contains a link or unsupported member")
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.extractfile(member) as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output)
                target.chmod(0o644)
    for module in ("server.py", "daemon.py", "worker.py", "static/index.html"):
        check((destination / "portal" / module).is_file(), f"Portal bundle lacks {module}")


def main():
    workspace = Path(sys.argv[1])
    config = json.loads(Path("/etc/dragen-portal/stack.json").read_text())
    portal = config["portal"]
    deadline = time.monotonic() + OCI_READINESS_WAIT
    log("Checking OCI instance principal and scoped access for up to 75 minutes.")
    signer = retry_oci(
        oci.auth.signers.InstancePrincipalsSecurityTokenSigner,
        "Authenticate the OCI instance principal", deadline,
    )
    client_options = {
        "signer": signer,
        "retry_strategy": oci.retry.NoneRetryStrategy(),
        "circuit_breaker_strategy": oci.circuit_breaker.NoCircuitBreakerStrategy(),
    }
    region = {"region": portal["oci"]["region"]}
    client = oci.core.ComputeClient(region, timeout=(10, 30), **client_options)
    wait_for_attachment(client, config["work"], signer, deadline)

    objects = oci.object_storage.ObjectStorageClient(region, timeout=(10, 180), **client_options)
    download_artifacts(objects, config, workspace, signer, deadline)
    install_bundle(workspace / "portal.tar.gz", workspace)
    log("Preparing the verified work volume and mounting /work.")
    prepare_work_disk(config["work"])

    if portal["oci"]["data_source"] == "fss":
        log("Mounting the input File Storage export read-only.")
        mount = portal["oci"]["fss_root"]
        Path(mount).mkdir(mode=0o755, exist_ok=True)
        add_fstab(config["fss_export"], mount, "nfs", "ro,_netdev,nosuid,nodev,noexec")
        if subprocess.run(["mountpoint", "-q", mount]).returncode != 0:
            subprocess.run(["mount", mount], check=True, timeout=120)
        flags = capture("findmnt", "-nro", "OPTIONS", "--mountpoint", mount).split(",")
        check("ro" in flags, "FSS source must be mounted read-only")
        source = capture("findmnt", "-nro", "SOURCE", "--mountpoint", mount)
        check(source == config["fss_export"], "Mounted FSS source differs from the configured export")

    (workspace / "config.json").write_text(json.dumps(portal, indent=2) + "\n")


if __name__ == "__main__":
    main()
