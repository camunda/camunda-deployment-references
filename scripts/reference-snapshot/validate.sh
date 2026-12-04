#!/bin/bash
# Validation of the reference snapshot. Nothing here talks to a cloud. The first run fetches the
# vendored modules (GitHub) and a provider mirror for this platform (registry); every Terraform command
# after that runs with the network cut: a dead proxy, and providers from the mirror only.
#
# Usage: validate.sh
#
# Environment:
#   VALIDATE_DIR     scratch directory (default <repo>/debug/reference-snapshot-validate)
#   VENDOR_CACHE     clones of the vendored modules (default <repo>/debug/reference-snapshot/vendor-cache)
#   PROVIDER_MIRROR  provider mirror for the offline checks (default $VALIDATE_DIR/provider-mirror)
#   CHART_DIR        optional: the chart build-camunda-chart.sh made; then every Kubernetes bundle of
#                    the snapshot goes through validate-bundle.sh (helm lint, template, render checks)
#   SNAPSHOT_TAG     optional: the tag the commit carries, recorded in the manifest
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
SNAPSHOT_PY="$HERE/snapshot.py"
ECS_BUNDLE_PY="$REPO/aws/containers/ecs-guided/bundle/bundle.py"
SCRATCH="${VALIDATE_DIR:-$REPO/debug/reference-snapshot-validate}"
export TF_IN_AUTOMATION=1

failures=0
step() { echo "== $*"; }
fail() {
  echo "::error::$*" >&2
  failures=$((failures + 1))
}

for tool in terraform node python3 git jq shellcheck; do
  command -v "$tool" >/dev/null || {
    echo "validate.sh needs $tool" >&2
    exit 1
  }
done
python3 -c 'import yaml' 2>/dev/null || {
  echo "validate.sh needs PyYAML for the Kubernetes generator" >&2
  exit 1
}

mkdir -p "$SCRATCH"
SCRATCH="$(cd "$SCRATCH" && pwd)"
export VENDOR_CACHE="${VENDOR_CACHE:-$REPO/debug/reference-snapshot/vendor-cache}"
PROVIDER_MIRROR="${PROVIDER_MIRROR:-$SCRATCH/provider-mirror}"
TAG_ARGS=()
[[ -n "${SNAPSHOT_TAG:-}" ]] && TAG_ARGS=(--tag "$SNAPSHOT_TAG")

step "unit tests"
python3 -m unittest discover -s "$HERE" -p 'test_*.py' || fail "unit tests"

# Two builds with a different umask, time zone, locale and working directory: same bytes.
step "build twice"
rm -rf -- "$SCRATCH/a" "$SCRATCH/b"
(cd "$REPO" && umask 022 && TZ=UTC python3 "$SNAPSHOT_PY" build "$SCRATCH/a" --vendor-cache "$VENDOR_CACHE" "${TAG_ARGS[@]}")
(cd "$SCRATCH" && umask 077 && TZ=Pacific/Kiritimati LC_ALL=C python3 "$SNAPSHOT_PY" build "$SCRATCH/b" --vendor-cache "$VENDOR_CACHE" "${TAG_ARGS[@]}")
if diff -r "$SCRATCH/a" "$SCRATCH/b" >/dev/null; then
  echo "identical"
  cat "$SCRATCH/a/SHA256SUMS"
else
  fail "two builds differ"
fi
OUT="$SCRATCH/a"
NAME="$(sed -n 's#^[0-9a-f]*  \(.*\)/manifest\.json$#\1#p' "$OUT/SHA256SUMS")"

step "checksums, manifest, record, every bundle's zip (Python)"
(cd "$OUT" && sha256sum -c --quiet SHA256SUMS) || fail "SHA256SUMS"
python3 "$SNAPSHOT_PY" verify "$OUT" || fail "snapshot.py verify"

step "every bundle's zip (bundle.mjs, as the browser builds it)"
node "$HERE/bundle-cli.mjs" --check-all "$OUT" || fail "bundle-cli.mjs --check-all"

step "supported and refused choice sets"
python3 - "$OUT/$NAME/manifest.json" "$REPO" <<'EOF' || fail "choice sets"
import importlib.util, itertools, json, sys
from pathlib import Path
manifest = json.loads(Path(sys.argv[1]).read_text())
repo = Path(sys.argv[2])
sys.path.insert(0, str(repo / "scripts/reference-snapshot"))
import snapshot

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, repo / path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module

problems = []
# ECS: every combination of the contract, against bundle.py's own refusals.
ecs = load("ecs_bundle", "aws/containers/ecs-guided/bundle/bundle.py")
contract = ecs.load_contract()
supported = 0
for choices in ecs.combinations(contract):
    got = snapshot.lookup(manifest, "aws-ecs-guided", choices)
    want = ecs.refusals(contract, choices)
    if want and got.get("refused") != want:
        problems.append(f"ecs {choices}: {got}, bundle.py refuses with {want}")
    if not want:
        supported += 1
        if "bundle" not in got or manifest["bundles"][got["bundle"]]["choices"] != choices:
            problems.append(f"ecs {choices}: {got}")
m = contract["matrix"]
if supported != m["supported"]:
    problems.append(f"ecs: {supported} supported, the contract says {m['supported']}")
for name, choices in contract["refused_examples"].items():
    if "refused" not in snapshot.lookup(manifest, "aws-ecs-guided", choices):
        problems.append(f"ecs refused example {name} has a bundle")
# Kubernetes: every target's matrix, against tools/bundle.py matrix.
kube = load("kube_bundle", "generic/kubernetes/production-bundles/tools/bundle.py")
matrix = kube.matrix(kube.load_catalog())
accepted = 0
for target in matrix["targets"]:
    for item in target["accepted"]:
        got = snapshot.lookup(manifest, "kubernetes-production-bundles", item["choices"])
        accepted += 1
        if "bundle" not in got or manifest["bundles"][got["bundle"]]["status"] != item["status"]:
            problems.append(f"kube {item['choices']}: {got}, matrix accepts it as {item['status']}")
    refused = sum(r["count"] for r in target["refusals"])
    in_manifest = sum(1 for e in manifest["families"]["kubernetes-production-bundles"]["targets"][target["id"]]["entries"].values() if "refused" in e)
    if refused != in_manifest:
        problems.append(f"kube {target['id']}: {in_manifest} refused in the manifest, the matrix refuses {refused}")
for choices in ({"platform": "gke", "regions": "1", "storage": "search"}, {"platform": "ecs", "regions": "1", "storage": "rdbms"}):
    if "refused" not in snapshot.lookup(manifest, "kubernetes-production-bundles", choices):
        problems.append(f"kube {choices} is not refused")
for p in problems:
    print(f"FAIL {p}", file=sys.stderr)
ecs_n = sum(1 for b in manifest["bundles"].values() if b["family"] == "aws-ecs-guided")
print(f"ecs: {ecs_n} bundles, {sum(1 for _ in ecs.combinations(contract)) - ecs_n} refused; kubernetes: {accepted} bundles")
sys.exit(1 if problems else 0)
EOF

step "no remote module source in the tree"
rm -rf -- "$SCRATCH/tree"
mkdir -p "$SCRATCH/tree"
python3 -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])' "$OUT/$NAME-reference.zip" "$SCRATCH/tree"
TREE="$SCRATCH/tree/$NAME-reference"
if grep -rnE '^\s*source\s*=\s*"[^".][^"]*"' --include='*.tf' "$TREE" | grep -vE 'source\s*=\s*"(registry\.terraform\.io/)?[a-z0-9-]+/[a-z0-9-]+"'; then
  fail "a module source is not a local path"
fi
terraform fmt -check -recursive "$TREE" || fail "terraform fmt of the tree"

# A filesystem mirror and nothing else: terraform cannot reach the registry for a provider.
# One root per set of exact versions the locks pin; providers mirror needs no module installed then.
PLATFORM="$(terraform version -json | jq -r .platform)"
step "provider mirror ($PLATFORM, the versions the locks pin)"
mapfile -t ROOTS < <(jq -r '.terraformRoots[]' "$OUT/$NAME/snapshot.json")
rm -rf -- "$SCRATCH/mirror-roots"
python3 - "$TREE" "$SCRATCH/mirror-roots" "${ROOTS[@]}" <<'EOF'
import re, sys
from pathlib import Path
tree, out, roots = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:]
versions = {}
for root in roots:
    text = (tree / root / ".terraform.lock.hcl").read_text()
    for source, version in re.findall(r'provider "registry\.terraform\.io/([^"]+)" \{\s*version\s*=\s*"([^"]+)"', text):
        versions.setdefault(source, set()).add(version)
for i in range(max(len(v) for v in versions.values())):
    lines = [f'    {s.split("/")[1]} = {{ source = "{s}", version = "{sorted(v)[i]}" }}' for s, v in sorted(versions.items()) if i < len(v)]
    (out / str(i)).mkdir(parents=True)
    (out / str(i) / "versions.tf").write_text("terraform {\n  required_providers {\n" + "\n".join(lines) + "\n  }\n}\n")
EOF
for dir in "$SCRATCH"/mirror-roots/*/; do
  GOMAXPROCS=2 terraform -chdir="$dir" providers mirror -platform="$PLATFORM" "$PROVIDER_MIRROR" >"$SCRATCH/mirror.log" 2>&1 || {
    cat "$SCRATCH/mirror.log" >&2
    fail "providers mirror"
  }
done
find "$PROVIDER_MIRROR" -name '*.zip' -printf '%P\n' | sort
cat >"$SCRATCH/offline.tfrc" <<EOF
provider_installation {
  filesystem_mirror {
    path    = "$PROVIDER_MIRROR"
    include = ["registry.terraform.io/*/*"]
  }
  direct {
    exclude = ["registry.terraform.io/*/*"]
  }
}
EOF
# One unpacked copy of each provider for every init (symlinked from the cache), not one per root:
# a GitHub runner has about 14 GB to spare, and the AWS provider alone unpacks to about 800 MB.
export TF_PLUGIN_CACHE_DIR="$SCRATCH/plugin-cache"
rm -rf -- "$TF_PLUGIN_CACHE_DIR"
mkdir -p "$TF_PLUGIN_CACHE_DIR"
offline() {
  TF_CLI_CONFIG_FILE="$SCRATCH/offline.tfrc" HTTPS_PROXY=http://127.0.0.1:9 HTTP_PROXY=http://127.0.0.1:9 \
    https_proxy=http://127.0.0.1:9 http_proxy=http://127.0.0.1:9 NO_PROXY='' no_proxy='' GOMAXPROCS=2 "$@"
}
step "offline control: the registry is unreachable"
if offline curl -sS -m 10 -o /dev/null https://registry.terraform.io/.well-known/terraform.json 2>/dev/null; then
  fail "the dead proxy does not cut the network"
else
  echo "registry.terraform.io unreachable, as intended"
fi

for root in "${ROOTS[@]}"; do
  step "offline: $root init -lockfile=readonly, validate"
  rm -rf -- "$TREE/$root/.terraform"
  if ! offline terraform -chdir="$TREE/$root" init -backend=false -input=false -lockfile=readonly >"$SCRATCH/init.log" 2>&1; then
    cat "$SCRATCH/init.log" >&2
    fail "$root: offline init"
    continue
  fi
  offline terraform -chdir="$TREE/$root" validate -no-color || fail "$root: validate"
  rm -rf -- "$TREE/$root/.terraform"
done

# The golden ECS bundles, as the docs serve them: checksums, shellcheck, and the offline type
# check of every stage with the generated tfvars (bundle.py typecheck runs init and a mocked plan).
for golden in $(jq -r '.golden | keys[]' "$REPO/aws/containers/ecs-guided/bundle/contract.json"); do
  step "ECS golden bundle $golden, offline"
  jq -c --arg g "$golden" '.golden[$g]' "$REPO/aws/containers/ecs-guided/bundle/contract.json" >"$SCRATCH/choices-$golden.json"
  rm -rf -- "$SCRATCH/ecs-$golden"
  mkdir -p "$SCRATCH/ecs-$golden"
  python3 "$SNAPSHOT_PY" bundle "$OUT" aws-ecs-guided "$SCRATCH/choices-$golden.json" "$SCRATCH/ecs-$golden.zip" >/dev/null || {
    fail "$golden: snapshot.py bundle"
    continue
  }
  python3 -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])' "$SCRATCH/ecs-$golden.zip" "$SCRATCH/ecs-$golden"
  dir="$(find "$SCRATCH/ecs-$golden" -mindepth 1 -maxdepth 1 -type d)"
  python3 "$ECS_BUNDLE_PY" verify "$dir" || fail "$golden: checksums"
  shellcheck "$dir/deploy.sh" || fail "$golden: shellcheck"
  offline python3 "$ECS_BUNDLE_PY" typecheck "$dir" || fail "$golden: typecheck"
  # typecheck initialises every stage inside the bundle: drop it once checked.
  rm -rf -- "$SCRATCH/ecs-$golden"
done

step "refused choice sets exit 2 with their reasons"
for refused in $(jq -r '.refused_examples | keys[]' "$REPO/aws/containers/ecs-guided/bundle/contract.json"); do
  jq -c --arg r "$refused" '.refused_examples[$r]' "$REPO/aws/containers/ecs-guided/bundle/contract.json" >"$SCRATCH/refused-$refused.json"
  set +e
  node "$HERE/bundle-cli.mjs" "$OUT" aws-ecs-guided "$SCRATCH/refused-$refused.json" "$SCRATCH/refused.zip" 2>"$SCRATCH/refused-$refused.txt"
  rc=$?
  set -e
  if [[ $rc -ne 2 ]]; then fail "refused example $refused: exit $rc"; else sed 's/^/  /' "$SCRATCH/refused-$refused.txt"; fi
done

if [[ -n "${CHART_DIR:-}" ]]; then
  step "every Kubernetes bundle: helm lint, helm template, render checks"
  count=0
  for name in $(jq -r '.bundles | to_entries[] | select(.value.family == "kubernetes-production-bundles") | .key' "$OUT/$NAME/manifest.json"); do
    jq -c --arg n "$name" '.bundles[$n].choices' "$OUT/$NAME/manifest.json" >"$SCRATCH/kube-choices.json"
    rm -rf -- "$SCRATCH/kube" && mkdir -p "$SCRATCH/kube"
    python3 "$SNAPSHOT_PY" bundle "$OUT" kubernetes-production-bundles "$SCRATCH/kube-choices.json" "$SCRATCH/kube.zip" >/dev/null
    python3 -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])' "$SCRATCH/kube.zip" "$SCRATCH/kube"
    "$REPO/generic/kubernetes/production-bundles/tools/validate-bundle.sh" "$SCRATCH/kube/$name" "$CHART_DIR" "$SCRATCH/kube-render" >"$SCRATCH/kube-validate.log" 2>&1 || {
      tail -20 "$SCRATCH/kube-validate.log" >&2
      fail "$name: validate-bundle.sh"
    }
    count=$((count + 1))
  done
  echo "$count Kubernetes bundles validated"
fi

if [[ $failures -gt 0 ]]; then
  echo "validate.sh: $failures check(s) failed" >&2
  exit 1
fi
echo "validate.sh: all checks passed"
