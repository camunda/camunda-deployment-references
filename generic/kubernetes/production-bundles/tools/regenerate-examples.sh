#!/bin/bash
set -euo pipefail

# Regenerate every example bundle under examples/ from its choices.yml, with the Terraform and
# procedures read from git at one commit, and write the downloadable zip of each to <zip-dir>.
#
#   tools/regenerate-examples.sh <reference-ref> <zip-dir>
#
# The committed examples leave out `reference/`: those files are the repository at the lock's
# `reference.commit`, each listed with its sha256. tools/test_bundle.py fails when one is stale.

reference_ref="${1:?usage: regenerate-examples.sh <reference-ref> <zip-dir>}"
zip_dir="${2:?zip directory}"
tools_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
examples_dir="$(dirname "$tools_dir")/examples"
commit="$(git -C "$tools_dir" rev-parse "$reference_ref^{commit}")"

# A lock names the commit its reference/ files come from: users must be able to fetch it. A local
# commit is re-signed, so renamed, when it is pushed; pin one only to try things out.
if [[ -z "$(git -C "$tools_dir" branch -r --contains "$commit" 2>/dev/null)" ]]; then
    if [[ "${CAMUNDA_BUNDLE_ALLOW_LOCAL_REFERENCE:-}" != "true" ]]; then
        echo "ERROR: $commit is on no remote branch: a user could not fetch the reference files of the examples." >&2
        echo "       Push it first (or set CAMUNDA_BUNDLE_ALLOW_LOCAL_REFERENCE=true for a local try)." >&2
        exit 1
    fi
    echo "WARN: $commit is on no remote branch; regenerate the examples once it is published." >&2
fi

mkdir -p "$zip_dir"
work="$(mktemp -d "$zip_dir/.work.XXXXXX")"
trap 'rm -rf "$work"' EXIT

for choices in "$examples_dir"/*/choices.yml; do
    example="$(dirname "$choices")"
    name="$(basename "$example")"
    python3 "$tools_dir/bundle.py" bundle --choices "$choices" --reference-ref "$commit" \
        --out "$work/$name" --zip "$zip_dir/$name.zip" >/dev/null
    rm -rf "$example/bundle"
    mkdir "$example/bundle"
    (cd "$work/$name" && tar -c --exclude=./reference .) | tar -x -C "$example/bundle"
    (cd "$zip_dir" && sha256sum "$name.zip" >"$name.zip.sha256")
    echo "$name: $(cut -d' ' -f1 "$zip_dir/$name.zip.sha256")"
done
