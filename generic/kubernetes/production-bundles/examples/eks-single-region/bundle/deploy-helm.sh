#!/bin/bash
set -euo pipefail

# Substitute the placeholders of each release's values and install it with the chart
# built at the pinned commit. Generated; see camunda-bundle.lock.json.
#   ./deploy-helm.sh <chart-dir>

chart_dir="${1:?usage: deploy-helm.sh <chart-dir>}"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

required=(CAMUNDA_DOMAIN DB_HOST DB_IDENTITY_NAME DB_IDENTITY_USERNAME DB_PORT DB_WEBMODELER_NAME DB_WEBMODELER_USERNAME HISTORY_RETENTION_MINIMUM_AGE HUB_MAIL_FROM_ADDRESS OPENSEARCH_HOST)
missing=()
for name in "${required[@]}"; do
    [[ -n "${!name:-}" ]] || missing+=("$name")
done
if (( ${#missing[@]} > 0 )); then
    echo "ERROR: export these placeholders first: ${missing[*]}" >&2
    exit 1
fi

chart_version="$(sed -n "s/^version: //p" "$chart_dir/Chart.yaml")"
if [[ "$chart_version" != "16.0.0-alpha2" ]]; then
    echo "ERROR: $chart_dir is chart $chart_version, this bundle was generated for 16.0.0-alpha2" >&2
    exit 1
fi

mkdir -p "$here/generated"

# release camunda
# shellcheck disable=SC2016 # the names are passed to envsubst, not expanded
envsubst '${CAMUNDA_DOMAIN} ${DB_HOST} ${DB_IDENTITY_NAME} ${DB_IDENTITY_USERNAME} ${DB_PORT} ${DB_WEBMODELER_NAME} ${DB_WEBMODELER_USERNAME} ${HISTORY_RETENTION_MINIMUM_AGE} ${HUB_MAIL_FROM_ADDRESS} ${OPENSEARCH_HOST}' <"$here/helm/camunda.values.yml" >"$here/generated/camunda.values.yml"
# shellcheck disable=SC2016 # a literal ${ is what is searched for
if grep -n '${' "$here/generated/camunda.values.yml"; then
    echo "ERROR: unsubstituted placeholder in generated/camunda.values.yml" >&2
    exit 1
fi
helm upgrade --install camunda "$chart_dir" \
    --namespace camunda \
    -f "$here/generated/camunda.values.yml"
