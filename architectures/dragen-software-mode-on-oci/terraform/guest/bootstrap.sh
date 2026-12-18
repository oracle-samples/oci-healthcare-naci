#!/usr/bin/env bash
set -Eeuo pipefail
umask 022

stage="validate guest operating system"
temporary=""
cleanup() {
  result=$?
  if [[ -n "$temporary" ]]; then
    rm -rf -- "$temporary"
  fi
  if (( result != 0 )); then
    printf 'dragen-bootstrap: FAILED while trying to %s (exit %s). Review the preceding error.\n' "$stage" "$result" >&2
  fi
}
trap cleanup EXIT

start_stage() {
  stage="$1"
  printf 'dragen-bootstrap: starting to %s.\n' "$stage"
}

source /etc/os-release
if [[ "$ID" != ol || "${VERSION_ID%%.*}" != 8 || "$(uname -m)" != x86_64 ]]; then
  printf '%s\n' 'This guest profile requires Oracle Linux 8 x86_64.' >&2
  exit 1
fi

start_stage "install bootstrap dependencies"
dnf -y install python3.11 python3.11-pip xfsprogs nfs-utils curl ca-certificates time util-linux
install -d -m 0755 /opt/dragen-portal
test -x /opt/dragen-portal/venv/bin/python || python3.11 -m venv /opt/dragen-portal/venv
/opt/dragen-portal/venv/bin/python -m pip install --disable-pip-version-check 'oci==2.193.0'

temporary=$(mktemp -d /var/tmp/dragen-portal.XXXXXXXX)
start_stage "verify OCI access, deployment artifacts, and the work volume"
/opt/dragen-portal/venv/bin/python /usr/local/lib/dragen-portal-bootstrap.py "$temporary"
start_stage "install DRAGEN and the portal runtime"
dnf -y install "$temporary/dragen.rpm" "$temporary/dragen-reports.rpm"
test -x /opt/dragen/4.6.2/bin/dragen
test -x /usr/bin/dragen-reports
test -r /opt/dragen-reports/manifests/germline_wgs.json
install -m 0755 "$temporary/caddy" /usr/local/bin/caddy
install -m 0755 "$temporary/lego" /usr/local/bin/lego
cp -a -- "$temporary/portal" /opt/dragen-portal/

getent group dragen-portal >/dev/null || groupadd --system dragen-portal
id -u dragen-web >/dev/null 2>&1 || useradd --system --gid dragen-portal --shell /sbin/nologin dragen-web
id -u dragen-worker >/dev/null 2>&1 || useradd --system --gid dragen-portal --shell /sbin/nologin dragen-worker
id -u dragen-proxy >/dev/null 2>&1 || useradd --system --user-group --shell /sbin/nologin dragen-proxy
install -m 0640 -o root -g dragen-portal "$temporary/config.json" /etc/dragen-portal/config.json
install -d -m 2770 -o dragen-worker -g dragen-portal /work/dragen-portal
run_database=/work/dragen-portal/runs.sqlite3
if [[ ! -e "$run_database" ]]; then
  # SQLite's default creation mode can leave the second service unable to write.
  install -m 0660 -o dragen-worker -g dragen-portal /dev/null "$run_database"
fi

required_mounts=/work
if mountpoint -q /mnt/dragen-input; then
  required_mounts="$required_mounts /mnt/dragen-input"
fi

cat >/etc/systemd/system/dragen-portal-api.service <<'UNIT'
[Unit]
Description=DRAGEN Researcher Portal API
After=network.target
RequiresMountsFor=/work

[Service]
User=dragen-web
Group=dragen-portal
WorkingDirectory=/opt/dragen-portal
ExecStart=/opt/dragen-portal/venv/bin/python -m portal.server --config /etc/dragen-portal/config.json
Restart=on-failure
UMask=0007
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
ReadWritePaths=/work/dragen-portal
IPAddressDeny=any
IPAddressAllow=localhost
CapabilityBoundingSet=

[Install]
WantedBy=multi-user.target
UNIT

cat >/etc/systemd/system/dragen-portal-worker.service <<UNIT
[Unit]
Description=DRAGEN Researcher Portal analysis worker
After=network-online.target
Wants=network-online.target
RequiresMountsFor=$required_mounts

[Service]
User=dragen-worker
Group=dragen-portal
WorkingDirectory=/opt/dragen-portal
ExecStart=/opt/dragen-portal/venv/bin/python -m portal.daemon --config /etc/dragen-portal/config.json
Restart=on-failure
UMask=0007
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
ReadWritePaths=/work/dragen-portal
RuntimeDirectory=dragen-worker
RuntimeDirectoryMode=0700
CapabilityBoundingSet=
LimitNOFILE=72000
LimitNPROC=65535

[Install]
WantedBy=multi-user.target
UNIT

cat >/etc/systemd/system/dragen-portal-https.service <<'UNIT'
[Unit]
Description=DRAGEN Researcher Portal HTTPS reverse proxy
After=network-online.target dragen-portal-api.service
Wants=network-online.target dragen-portal-api.service
ConditionPathExists=/etc/dragen-portal/tls/certificate.pem
ConditionPathExists=/etc/dragen-portal/tls/private-key.pem

[Service]
User=dragen-proxy
Group=dragen-proxy
ExecStart=/usr/local/bin/caddy run --config /etc/dragen-portal/Caddyfile --adapter caddyfile
Restart=on-failure
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
StateDirectory=dragen-proxy
Environment=XDG_DATA_HOME=/var/lib/dragen-proxy
Environment=XDG_CONFIG_HOME=/var/lib/dragen-proxy

[Install]
WantedBy=multi-user.target
UNIT

cat >/etc/systemd/system/dragen-portal-certificate.service <<'UNIT'
[Unit]
Description=Issue or renew the DRAGEN portal Let's Encrypt certificate
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
EnvironmentFile=/etc/dragen-portal/acme.env
ExecStart=/usr/local/sbin/dragen-portal-certificate
TimeoutStartSec=30min
StateDirectory=dragen-portal-acme
StateDirectoryMode=0700
StandardOutput=journal+console
StandardError=journal+console
UNIT

cat >/etc/systemd/system/dragen-portal-certificate.timer <<'UNIT'
[Unit]
Description=Check DRAGEN portal certificate renewal twice daily

[Timer]
OnCalendar=*-*-* 00,12:00:00
RandomizedDelaySec=30m
Persistent=true

[Install]
WantedBy=timers.target
UNIT

start_stage "configure the firewall and start the application services"
systemctl daemon-reload
if command -v firewall-cmd >/dev/null && firewall-cmd --state >/dev/null 2>&1; then
  firewall-cmd --permanent --add-service=https
  firewall-cmd --reload
fi
systemctl enable --now dragen-portal-api.service dragen-portal-worker.service
systemctl enable dragen-portal-https.service
systemctl enable --now dragen-portal-certificate.timer
start_stage "issue the TLS certificate and start the HTTPS listener"
systemctl start dragen-portal-certificate.service

start_stage "verify portal readiness"
for service in dragen-portal-api dragen-portal-worker dragen-portal-https; do
  systemctl is-active --quiet "$service.service"
done
portal_hostname=$(/opt/dragen-portal/venv/bin/python -c 'import json; print(json.load(open("/etc/dragen-portal/config.json"))["hostname"])')
curl --fail --silent --show-error --noproxy '*' --max-time 5 --retry 4 --retry-connrefused \
  -H "Host: $portal_hostname" http://127.0.0.1:8080/healthz >/dev/null
install -d -m 0755 /var/lib/dragen-portal-bootstrap
touch /var/lib/dragen-portal-bootstrap/ready
printf 'dragen-bootstrap: READY. The work volume is mounted, the certificate is installed, and the local API responds.\n'
