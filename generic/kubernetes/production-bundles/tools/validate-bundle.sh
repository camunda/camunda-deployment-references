#!/bin/bash
set -euo pipefail

# Render every release of a generated bundle with the pinned chart and check the result:
#   - placeholders substituted with the catalog examples (envsubst, the declared names only);
#   - `helm lint` and `helm template` with global.strictValues=true, so the chart's
#     values.schema.json and its unknown-keys check both apply;
#   - tools/bundle.py verify-render: component workloads, extraConfiguration files rendered
#     and mounted, no duplicate mounts, images pinned by digest.
#
#   tools/validate-bundle.sh <bundle-dir> <chart-dir> <work-dir>

bundle_dir="${1:?usage: validate-bundle.sh <bundle-dir> <chart-dir> <work-dir>}"
chart_dir="${2:?chart directory}"
work_dir="${3:?work directory}"
tools_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
lock="$bundle_dir/camunda-bundle.lock.json"

mkdir -p "$work_dir"
python3 "$tools_dir/bundle.py" example-env --lock "$lock" >"$work_dir/example.env"
# shellcheck disable=SC1091
source "$work_dir/example.env"
names="$(jq -r '[.placeholders[].name | "${" + . + "}"] | join(" ")' "$lock")"

status=0
while IFS=$'\t' read -r id release namespace values_file; do
    values="$work_dir/$id.values.yml"
    if [[ -n "$names" ]]; then
        envsubst "$names" <"$bundle_dir/$values_file" >"$values"
    else
        cp "$bundle_dir/$values_file" "$values"
    fi
    # shellcheck disable=SC2016 # a literal ${ is what is searched for
    if grep -n '\${' "$values"; then
        echo "FAIL $id: unsubstituted placeholder" >&2
        status=1
        continue
    fi
    echo "== $id: helm lint"
    if ! helm lint "$chart_dir" --namespace "$namespace" -f "$values" --set global.strictValues=true >"$work_dir/$id.lint.log" 2>&1; then
        cat "$work_dir/$id.lint.log" >&2
        status=1
        continue
    fi
    tail -n 2 "$work_dir/$id.lint.log"
    echo "== $id: helm template"
    if ! helm template "$release" "$chart_dir" --namespace "$namespace" -f "$values" \
        --set global.strictValues=true >"$work_dir/$id.rendered.yml" 2>"$work_dir/$id.template.log"; then
        cat "$work_dir/$id.template.log" >&2
        status=1
        continue
    fi
    if grep -q "UNKNOWN VALUES KEY\|\[camunda\]\[warning\]" "$work_dir/$id.rendered.yml" "$work_dir/$id.template.log"; then
        grep "UNKNOWN VALUES KEY\|\[camunda\]\[warning\]" "$work_dir/$id.rendered.yml" "$work_dir/$id.template.log" >&2
        echo "WARN $id: the chart printed warnings (above)" >&2
    fi
    echo "   $(grep -c '^kind:' "$work_dir/$id.rendered.yml") objects"
    echo "== $id: verify-render"
    if python3 "$tools_dir/bundle.py" verify-render --lock "$lock" --release "$id" \
        --rendered "$work_dir/$id.rendered.yml" --values "$values"; then
        echo "   ok"
    else
        status=1
    fi
done < <(jq -r '.releases[] | [.id, .release, .namespace, .valuesFile] | @tsv' "$lock")

exit "$status"
