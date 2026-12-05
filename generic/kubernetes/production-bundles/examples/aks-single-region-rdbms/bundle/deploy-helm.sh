#!/bin/bash
set -euo pipefail

# Substitute the placeholders of each release's values and install it with the chart
# built at the pinned commit. Generated; see camunda-bundle.lock.json.
#   ./deploy-helm.sh <chart-dir>

chart_dir="${1:?usage: deploy-helm.sh <chart-dir>}"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

required=(CAMUNDA_DOMAIN DB_HOST DB_IDENTITY_NAME DB_IDENTITY_USERNAME DB_ORCHESTRATION_NAME DB_ORCHESTRATION_USERNAME DB_PORT DB_WEBMODELER_NAME DB_WEBMODELER_USERNAME HISTORY_RETENTION_TTL HUB_MAIL_FROM_ADDRESS)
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

# The values were validated against one chart: the git tree of
# charts/camunda-platform-8.11 at 34fc62928022f29100689b86f252c2e082864420.
# build-camunda-chart.sh leaves a git checkout, so its tree is compared; a chart directory outside
# git (an archive, a published chart) can only be checked by version.
chart_tree="30504a218fa0a9d46b6d9be32433d4b6c33f043b"
if actual_tree="$(git -C "$chart_dir" rev-parse HEAD:./ 2>/dev/null)"; then
    if [[ "$actual_tree" != "$chart_tree" ]] || ! git -C "$chart_dir" diff --quiet HEAD -- .; then
        if [[ "${CAMUNDA_BUNDLE_ALLOW_OTHER_CHART:-}" != "true" ]]; then
            echo "ERROR: $chart_dir is not the chart of commit 34fc62928022f29100689b86f252c2e082864420 (git tree $chart_tree), or has local changes." >&2
            echo "       Build it with build-camunda-chart.sh and no CAMUNDA_HELM_CHART_GIT_REF, or set CAMUNDA_BUNDLE_ALLOW_OTHER_CHART=true to install it anyway." >&2
            exit 1
        fi
        echo "WARN: $chart_dir is not the chart this bundle was validated against; installing it because CAMUNDA_BUNDLE_ALLOW_OTHER_CHART=true." >&2
    fi
else
    echo "WARN: $chart_dir is not a git checkout: only its version was checked, not that it is the chart of commit 34fc62928022f29100689b86f252c2e082864420." >&2
fi

mkdir -p "$here/generated"

# release camunda
# shellcheck disable=SC2016 # the names are passed to envsubst, not expanded
envsubst '${CAMUNDA_DOMAIN} ${DB_HOST} ${DB_IDENTITY_NAME} ${DB_IDENTITY_USERNAME} ${DB_ORCHESTRATION_NAME} ${DB_ORCHESTRATION_USERNAME} ${DB_PORT} ${DB_WEBMODELER_NAME} ${DB_WEBMODELER_USERNAME} ${HISTORY_RETENTION_TTL} ${HUB_MAIL_FROM_ADDRESS}' <"$here/helm/camunda.values.yml" >"$here/generated/camunda.values.yml"
# shellcheck disable=SC2016 # a literal ${ is what is searched for
if grep -n '${' "$here/generated/camunda.values.yml"; then
    echo "ERROR: unsubstituted placeholder in generated/camunda.values.yml" >&2
    exit 1
fi
helm upgrade --install camunda "$chart_dir" \
    --namespace camunda \
    -f "$here/generated/camunda.values.yml"
