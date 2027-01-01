#!/usr/bin/env bash
# Offline sanity check of a generated OpenVPN client configuration, without printing any of it:
# split-tunnel friendly (no redirect-gateway), inline CA, certificate and key, and the client
# certificate chains to the CA and expires within the expected window.
#
#   check-client-config.sh CONFIG_FILE [MAX_VALIDITY_HOURS]
set -euo pipefail

config=${1:?usage: check-client-config.sh CONFIG_FILE [MAX_VALIDITY_HOURS]}
max_hours=${2:-24}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
chmod 700 "$work"

fail() {
    echo "check-client-config: $*" >&2
    exit 1
}

[[ -s "$config" ]] || fail "empty or missing config"
grep -qE '^remote [^ ]+ 443$' "$config" || fail "no 'remote <endpoint> 443' line"
grep -qE '^proto udp$' "$config" || fail "not UDP"
grep -q '^redirect-gateway' "$config" && fail "redirect-gateway present: the tunnel would take all traffic"

block() { sed -n "/^<$1>\$/,/^<\/$1>\$/{/^<\/\{0,1\}$1>\$/d;p}" "$config"; }
block ca >"$work/ca.pem"
block cert >"$work/cert.pem"
block key >"$work/key.pem"
for f in ca cert key; do [[ -s "$work/$f.pem" ]] || fail "no inline <$f> block"; done

openssl verify -CAfile "$work/ca.pem" "$work/cert.pem" >/dev/null || fail "client certificate does not chain to the CA"
cert_pub=$(openssl x509 -in "$work/cert.pem" -noout -pubkey | sha256sum)
key_pub=$(openssl pkey -in "$work/key.pem" -pubout | sha256sum)
[[ "$cert_pub" == "$key_pub" ]] || fail "client key does not match the certificate"
openssl x509 -in "$work/cert.pem" -noout -checkend 0 >/dev/null || fail "client certificate already expired"
openssl x509 -in "$work/cert.pem" -noout -checkend $((max_hours * 3600)) >/dev/null &&
    fail "client certificate valid for more than ${max_hours}h"
echo "check-client-config: ok (split tunnel, inline material, chain verified, expires within ${max_hours}h)"
