#!/bin/bash
# Offline validation of the guided ECS reference and of its bundle contract. Nothing here talks to
# AWS: providers are mocked, and only the provider and module registries are contacted (through
# TF_PLUGIN_CACHE_DIR when it is set).
#
# Usage: validate.sh [--all]
#   --all   type-check the bundle of every supported choice set, not only the golden ones (slow)
#
# Environment:
#   VALIDATE_DIR   scratch directory (default <repo>/debug/ecs-guided-validate)
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GUIDED="$(cd "$HERE/.." && pwd)"
REPO="$(cd "$GUIDED/../../.." && pwd)"
BUNDLE_PY="$GUIDED/bundle/bundle.py"
SCRATCH="${VALIDATE_DIR:-$REPO/debug/ecs-guided-validate}"
ALL="${1:-}"
export TF_IN_AUTOMATION=1

failures=0
step() { echo "== $*"; }
fail() {
  echo "::error::$*" >&2
  failures=$((failures + 1))
}

for tool in terraform tflint shellcheck jq python3 git; do
  command -v "$tool" >/dev/null || {
    echo "validate.sh needs $tool" >&2
    exit 1
  }
done

mkdir -p "$SCRATCH"
SCRATCH="$(cd "$SCRATCH" && pwd)"
# The second render runs in $SCRATCH, which CI puts outside the checkout: asdf shims resolve
# the pinned tools from .tool-versions in the working directory.
cp "$REPO/.tool-versions" "$SCRATCH/.tool-versions"
export TEST_TMPDIR="$SCRATCH/tmp" BUNDLE_SCRATCH="$SCRATCH/wiring"
mkdir -p "$TEST_TMPDIR"

step "terraform fmt"
terraform fmt -check -recursive "$GUIDED" || fail "terraform fmt"

# Every stage initializes from its committed lock, which must not change.
for dir in "$GUIDED"/terraform/*/; do
  stage="$(basename "$dir")"
  step "$stage: init -lockfile=readonly, validate, test, tflint"
  if ! terraform -chdir="$dir" init -backend=false -input=false -lockfile=readonly >"$SCRATCH/init-$stage.log" 2>&1; then
    cat "$SCRATCH/init-$stage.log" >&2
    fail "$stage: terraform init -lockfile=readonly"
    continue
  fi
  terraform -chdir="$dir" validate -no-color || fail "$stage: terraform validate"
  terraform -chdir="$dir" test -no-color >"$SCRATCH/test-$stage.log" 2>&1 || {
    cat "$SCRATCH/test-$stage.log" >&2
    fail "$stage: terraform test"
  }
  tail -1 "$SCRATCH/test-$stage.log"
  (cd "$dir" && tflint --config="$REPO/.lint/tflint/.tflint.hcl" --init >/dev/null && tflint --config="$REPO/.lint/tflint/.tflint.hcl") ||
    fail "$stage: tflint"
done
git -C "$REPO" diff --exit-code --stat -- "$GUIDED/terraform/*/.terraform.lock.hcl" || fail "a provider lock changed during init"

step "shellcheck"
shellcheck "$GUIDED"/procedure/*.sh "$HERE"/validate.sh || fail "shellcheck"

step "unit tests: compose.sh handoff and wiring"
python3 -m unittest discover -s "$HERE" -p 'test_*.py' || fail "compose.sh tests"

step "unit tests: bundle contract"
python3 -m unittest discover -s "$GUIDED/bundle" -p 'test_*.py' || fail "bundle tests"

step "contract: every supported choice set, against the stages and the wiring"
python3 "$BUNDLE_PY" check --wiring || fail "bundle.py check --wiring"

step "refused choice sets fail with their reasons"
for name in $(python3 -c 'import json,sys; print(" ".join(json.load(open(sys.argv[1]))["refused_examples"]))' "$GUIDED/bundle/contract.json"); do
  set +e
  python3 "$BUNDLE_PY" render "$name" "$SCRATCH/refused" 2>"$SCRATCH/refused-$name.txt"
  rc=$?
  set -e
  if [[ $rc -ne 2 ]] || ! grep -q 'not available' "$SCRATCH/refused-$name.txt"; then
    fail "refused example $name: exit $rc"
  else
    echo "$name: refused"
    sed 's/^/  /' "$SCRATCH/refused-$name.txt"
  fi
done

if [[ "$ALL" == "--all" ]]; then
  CHOICE_SETS="$(python3 - "$GUIDED/bundle" "$SCRATCH/choices" <<'EOF'
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import bundle
c = bundle.load_contract()
out = Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
for choices in bundle.combinations(c):
    if not bundle.refusals(c, choices):
        f = out / f"{bundle.choice_id(choices)}.json"
        f.write_text(json.dumps(choices))
        print(f)
EOF
)"
else
  CHOICE_SETS="$(python3 -c 'import json,sys; print(" ".join(json.load(open(sys.argv[1]))["golden"]))' "$GUIDED/bundle/contract.json")"
fi

# Reproducibility: two renders with a different umask, time zone and working directory give
# the same zip, byte for byte. Then the unpacked bundle is checked as a user would get it.
for choices in $CHOICE_SETS; do
  label="$(basename "$choices" .json)"
  step "bundle $label"
  rm -rf -- "$SCRATCH/a" "$SCRATCH/b" "$SCRATCH/unpacked"
  zip_a="$(cd "$GUIDED" && umask 022 && TZ=UTC python3 "$BUNDLE_PY" render "$choices" "$SCRATCH/a" --zip)"
  zip_b="$(cd "$SCRATCH" && umask 077 && TZ=Pacific/Kiritimati LC_ALL=C python3 "$BUNDLE_PY" render "$choices" "$SCRATCH/b" --zip)"
  if ! cmp -s "$zip_a" "$zip_b"; then
    fail "$label: two renders differ"
    continue
  fi
  sha256sum "$zip_a" | sed "s#$SCRATCH/a/##"
  mkdir -p "$SCRATCH/unpacked"
  python3 -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])' "$zip_a" "$SCRATCH/unpacked"
  dir="$(find "$SCRATCH/unpacked" -mindepth 1 -maxdepth 1 -type d)"
  python3 "$BUNDLE_PY" verify "$dir" || fail "$label: checksums"
  terraform fmt -check -recursive "$dir/config" || fail "$label: terraform fmt of config"
  shellcheck "$dir/deploy.sh" || fail "$label: shellcheck deploy.sh"
  python3 "$BUNDLE_PY" typecheck "$dir" || fail "$label: typecheck"
done

if [[ $failures -gt 0 ]]; then
  echo "validate.sh: $failures check(s) failed" >&2
  exit 1
fi
echo "validate.sh: all checks passed"
