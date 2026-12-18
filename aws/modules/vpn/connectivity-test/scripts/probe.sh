#!/usr/bin/env bash
# Probe the private test endpoint over HTTPS.
#
#   probe.sh reachable   IP TOKEN_FILE   the route to IP goes through tun0 and the endpoint returns the token
#                                        (retries for up to PROBE_WAIT_SECONDS, default 300, while the instance boots)
#   probe.sh unreachable IP              the route does not go through tun0 and no HTTPS answer comes back
#
# The token is compared, never printed. The certificate is self-signed per instance: TLS is not
# verified, the token is what proves the answer comes from this run's instance.
set -euo pipefail

mode=${1:?usage: probe.sh reachable|unreachable IP [TOKEN_FILE]}
ip=${2:?IP}
[[ "$ip" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "probe: not an IPv4 address: $ip" >&2; exit 2; }

command -v ip >/dev/null || { echo "probe: the ip command (iproute2) is required" >&2; exit 2; }

route_dev() { ip -o route get "$ip" | grep -oE ' dev [^ ]+' | awk '{print $2}'; }
fetch() { curl -ksS --noproxy "*" --max-time "${1}" --connect-timeout "${1}" "https://${ip}/"; }

case $mode in
    reachable)
        token_file=${3:?TOKEN_FILE}
        dev=$(route_dev)
        [[ "$dev" == tun* ]] || { echo "probe: route to $ip goes through '$dev', not the tunnel" >&2; exit 1; }
        deadline=$((SECONDS + ${PROBE_WAIT_SECONDS:-300}))
        while :; do
            if body=$(fetch 5 2>/dev/null) && [[ "$body" == "$(cat "$token_file")" ]]; then
                echo "probe: $ip answered with this run's token through $dev"
                exit 0
            fi
            if ((SECONDS >= deadline)); then
                echo "probe: $ip did not answer with the token within ${PROBE_WAIT_SECONDS:-300}s" >&2
                exit 1
            fi
            sleep 10
        done
        ;;
    unreachable)
        dev=$(route_dev)
        [[ "$dev" != tun* ]] || { echo "probe: route to $ip still goes through '$dev'" >&2; exit 1; }
        if fetch 10 >/dev/null 2>&1; then
            echo "probe: $ip answered without the tunnel: the test cannot tell routing from failure" >&2
            exit 1
        fi
        echo "probe: $ip unreachable without the tunnel (route via '${dev:-none}'), as expected"
        ;;
    *)
        echo "probe: unknown mode $mode" >&2
        exit 2
        ;;
esac
