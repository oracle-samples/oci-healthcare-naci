#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

path=/var/lib/dragen-portal-acme
certificate="$path/certificates/$PORTAL_HOSTNAME.crt"
key="$path/certificates/$PORTAL_HOSTNAME.key"
arguments=(
  --path "$path"
  --server https://acme-v02.api.letsencrypt.org/directory
  --dns oraclecloud
  --dns.resolvers "$ACME_DNS_RESOLVER"
  --email "$ACME_EMAIL"
  --domains "$PORTAL_HOSTNAME"
  --accept-tos
)
if [[ -s "$certificate" && -s "$key" ]]; then
  /usr/local/bin/lego "${arguments[@]}" renew
else
  /usr/local/bin/lego "${arguments[@]}" run
fi

destination=/etc/dragen-portal/tls
install -d -m 0750 -o root -g dragen-proxy "$destination"
if ! cmp -s "$certificate" "$destination/certificate.pem" ||
   ! cmp -s "$key" "$destination/private-key.pem"; then
  install -m 0640 -o root -g dragen-proxy "$certificate" "$destination/certificate.pem.new"
  install -m 0640 -o root -g dragen-proxy "$key" "$destination/private-key.pem.new"
  mv -- "$destination/certificate.pem.new" "$destination/certificate.pem"
  mv -- "$destination/private-key.pem.new" "$destination/private-key.pem"
  systemctl restart dragen-portal-https.service
else
  systemctl start dragen-portal-https.service
fi
