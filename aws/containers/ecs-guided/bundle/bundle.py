#!/usr/bin/env python3
"""Reference implementation and checker of the guided ECS bundle contract (contract.json).

The contract says which choices a Terraform bundle of aws/containers/ecs-guided supports, which
it refuses and why, and which stage variables each choice sets. A bundle generator (the docs)
reads the contract; this script is the executable form of the same rules, used to validate the
contract against the stages and to build golden bundles in CI. Standard library only.

  bundle.py check [--wiring]          static checks of the contract against the stages; with
                                      --wiring, also against the wiring of compose.sh (bash, jq)
  bundle.py matrix [--json]           every combination of choices, supported or refused
  bundle.py render CHOICES OUT [--zip] [--ref REF]
                                      write the bundle of a choice set (a JSON file, or the name
                                      of a golden or refused example of the contract) to OUT;
                                      exit 2 with the reasons when the contract refuses it
  bundle.py verify BUNDLE_DIR         check every file of an unpacked bundle against its lock
  bundle.py typecheck BUNDLE_DIR      offline: init -lockfile=readonly and a mocked plan of
                                      every stage with the bundle's tfvars, placeholders
                                      replaced by the contract's examples (terraform, bash, jq)
"""

import argparse
import hashlib
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

GUIDED = Path(__file__).resolve().parent.parent
REPO = GUIDED.parents[2]
CONTRACT = GUIDED / "bundle" / "contract.json"
CONTRACT_REL = CONTRACT.relative_to(REPO).as_posix()
FIXTURES = GUIDED / "test" / "fixtures" / "outputs"
GUIDED_REL = GUIDED.relative_to(REPO).as_posix()
STAGES_REL = f"{GUIDED_REL}/terraform"
LOCK_SCHEMA = "camunda-terraform-bundle/v1"
PLACEHOLDER = "REPLACE_ME_{}"
ZIP_DATE = (1980, 1, 1, 0, 0, 0)


class Refused(Exception):
    def __init__(self, reasons):
        super().__init__("\n".join(reasons))
        self.reasons = reasons


def load_contract(path=CONTRACT):
    return json.loads(Path(path).read_text())


def matches(when, choices):
    return all(choices.get(k) in v for k, v in (when or {}).items())


def combinations(contract):
    names = list(contract["choices"])
    for values in itertools.product(*(contract["choices"][n]["values"] for n in names)):
        yield dict(zip(names, values))


def validate_choices(contract, choices):
    errors = [f"unknown choice {k}" for k in choices if k not in contract["choices"]]
    for k, spec in contract["choices"].items():
        if k not in choices:
            errors.append(f"missing choice {k}")
        elif choices[k] not in spec["values"]:
            errors.append(f"{k} = {choices[k]!r} is not one of {spec['values']}")
    return errors


def refusals(contract, choices):
    errors = validate_choices(contract, choices)
    if errors:
        return errors
    return [f"{r['reason']} ({', '.join(r['gaps'])})" for r in contract["refusals"] if matches(r["when"], choices)]


def layout_of(contract, choices):
    found = [name for name, l in contract["layouts"].items() if matches(l["when"], choices)]
    if len(found) != 1:
        raise ValueError(f"{len(found)} layouts match {choices}")
    return found[0]


# --- the reference tree ------------------------------------------------------------------------


class Tree:
    """Tracked files of the repository, from the working tree or from a git ref."""

    def __init__(self, ref=None):
        self.ref = ref
        if ref:
            out = git("ls-tree", "-r", "-z", ref, "--", "aws")
            self.modes = {}
            for entry in out.split(b"\0"):
                if entry:
                    meta, path = entry.split(b"\t", 1)
                    self.modes[path.decode()] = meta.split()[0].decode()
        else:
            out = git("ls-files", "-z", "-s", "--", "aws")
            self.modes = {}
            for entry in out.split(b"\0"):
                if entry:
                    meta, path = entry.split(b"\t", 1)
                    self.modes[path.decode()] = meta.split()[0].decode()

    def files(self, prefix):
        prefix = prefix.rstrip("/") + "/"
        return sorted(p for p in self.modes if p.startswith(prefix))

    def read(self, path):
        if self.ref:
            return git("cat-file", "blob", f"{self.ref}:{path}")
        return (REPO / path).read_bytes()

    def mode(self, path):
        return 0o755 if self.modes[path] == "100755" else 0o644


def git(*args):
    return subprocess.run(["git", "-C", str(REPO), *args], check=True, capture_output=True).stdout


def stage_dir(stage):
    return f"{STAGES_REL}/{stage}"


def tf_text(tree, directory):
    return "\n".join(tree.read(p).decode() for p in tree.files(directory) if p.endswith(".tf") and "/tests/" not in p
                     and p.count("/") == directory.count("/") + 1)


def module_closure(tree, directory, seen=None):
    """The directories of the local modules a root reaches, following source = "../..."."""
    seen = seen if seen is not None else set()
    for src in re.findall(r'source\s*=\s*"(\.\.?/[^"]+)"', tf_text(tree, directory)):
        target = os.path.normpath(f"{directory}/{src}")
        if target not in seen:
            seen.add(target)
            module_closure(tree, target, seen)
    return seen


def declared_variables(tree, stage):
    return set(re.findall(r'^variable\s+"([^"]+)"', tf_text(tree, stage_dir(stage)), re.MULTILINE))


def variable_default(tree, stage, name):
    text = tf_text(tree, stage_dir(stage))
    block = re.search(rf'^variable\s+"{re.escape(name)}"\s*\{{(.*?)^\}}', text, re.MULTILINE | re.DOTALL)
    if not block:
        return None
    default = re.search(r'^\s*default\s*=\s*"([^"]*)"', block.group(1), re.MULTILINE)
    return default.group(1) if default else None


def images(contract, tree):
    return {k: variable_default(tree, v["stage"], v["variable"]) for k, v in contract["images"].items()}


def provider_versions(tree, stages):
    versions = {}
    for stage in stages:
        lock = f"{stage_dir(stage)}/.terraform.lock.hcl"
        if lock in tree.modes:
            for source, version in re.findall(r'provider "([^"]+)" \{\s*version\s*=\s*"([^"]+)"', tree.read(lock).decode()):
                versions.setdefault(source, set()).add(version)
    return {k: sorted(v) for k, v in sorted(versions.items())}


# --- rendering ---------------------------------------------------------------------------------


def configs_of(contract, choices):
    """config name -> (plan, stages that the config's step runs)."""
    layout = contract["layouts"][layout_of(contract, choices)]
    out = {}
    for step in layout["steps"]:
        stages = [s for s in contract["plans"][step["plan"]] if s not in step.get("skip", [])]
        out.setdefault(step["config"], (step["plan"], stages))
    return out


def network_owner(contract, choices):
    configs = configs_of(contract, choices)
    return next(c for c, (_, stages) in configs.items() if "network" in stages)


def resolve_value(entry, contract, image_map):
    """The value of a variable entry: (value with placeholders as {"__ph__": NAME}, placeholders)."""
    if "value" in entry:
        return entry["value"], []
    if "placeholder" in entry:
        return {"__ph__": entry["placeholder"]}, [entry["placeholder"]]
    if "placeholder_list" in entry:
        return [{"__ph__": p} for p in entry["placeholder_list"]], list(entry["placeholder_list"])
    if "placeholder_object" in entry:
        obj = {k: {"__ph__": p} for k, p in entry["placeholder_object"].items()}
        return obj, list(entry["placeholder_object"].values())
    if "value_template" in entry:
        found = []

        def fill(v):
            if isinstance(v, str):
                found.extend(re.findall(r"\{([A-Z0-9_]+)\}", v))
                return {"__tpl__": v}
            if isinstance(v, dict):
                return {k: fill(x) for k, x in v.items()}
            return v

        return fill(entry["value_template"]), found
    if "image" in entry:
        return image_map[entry["image"]], []
    raise ValueError(f"variable entry without a value: {entry}")


def contributions(contract, choices, image_map):
    """config -> stage -> [(name, value, comment)], in contract order."""
    configs = configs_of(contract, choices)
    owner = network_owner(contract, choices)
    out = {c: {s: [] for s in stages} for c, (_, stages) in configs.items()}
    placeholders = {}
    for entry in contract["variables"]:
        if not matches(entry.get("when"), choices):
            continue
        layout = entry["layout"]
        targets = [owner] if layout == "@network" else list(configs) if layout == "*" else [layout]
        for config in targets:
            if config not in out:
                continue
            stages = out[config] if entry["stage"] == "*" else [entry["stage"]]
            for stage in stages:
                if stage not in out[config]:
                    continue
                value, phs = resolve_value(entry, contract, image_map)
                out[config][stage].append((entry["name"], value, entry["comment"]))
                for p in phs:
                    placeholders.setdefault(p, set()).add(f"config/{config}/{stage}.tfvars")
    return out, placeholders


def hcl(value, indent=""):
    if isinstance(value, dict) and "__ph__" in value:
        return json.dumps(PLACEHOLDER.format(value["__ph__"]))
    if isinstance(value, dict) and "__tpl__" in value:
        return json.dumps(re.sub(r"\{([A-Z0-9_]+)\}", lambda m: PLACEHOLDER.format(m.group(1)), value["__tpl__"]))
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return json.dumps(value)
    if isinstance(value, str):
        return json.dumps(value)
    inner = indent + "  "
    if isinstance(value, list):
        if not value:
            return "[]"
        return "[\n" + "".join(f"{inner}{hcl(v, inner)},\n" for v in value) + f"{indent}]"
    if not value:
        return "{}"
    # terraform fmt aligns the = of consecutive single-line attributes; a multi-line value is
    # not padded and ends the group.
    rendered = [(k, hcl(v, inner)) for k, v in value.items()]
    lines, group = [], []

    def flush():
        width = max((len(k) for k, _ in group), default=0)
        lines.extend(f"{inner}{k.ljust(width)} = {v}\n" for k, v in group)
        group.clear()

    for k, v in rendered:
        if "\n" in v:
            flush()
            lines.append(f"{inner}{k} = {v}\n")
        else:
            group.append((k, v))
    flush()
    return "{\n" + "".join(lines) + f"{indent}}}"


def render_tfvars(items):
    lines = ["# Generated from your choices; variables not listed keep the stage defaults."]
    for name, value, comment in items:
        lines += ["", f"# {comment}", f"{name} = {hcl(value)}"]
    return "\n".join(lines) + "\n"


def choice_id(choices):
    return hashlib.sha256(json.dumps(choices, sort_keys=True).encode()).hexdigest()[:8]


def deploy_script(contract, choices):
    layout = contract["layouts"][layout_of(contract, choices)]
    env = layout.get("env", {})

    def step_cmd(step):
        assignments = {**env, **step["env"]}
        prefix = "".join(f"{k}={v} " for k, v in assignments.items())
        if step["plan"] != "cluster":
            prefix = f"PLAN={step['plan']} " + prefix
        return f'  {prefix}"$COMPOSE" "$ACTION" config/{step["config"]}'

    forward = "\n".join(step_cmd(s) for s in layout["steps"])
    backward = "\n".join(step_cmd(s) for s in reversed(layout["steps"]))
    return f"""#!/bin/bash
# Applies, plans or destroys this bundle with the reference's compose.sh. Generated from the
# choices in camunda-bundle.lock.json.
set -euo pipefail
cd "$(dirname "${{BASH_SOURCE[0]}}")"
ACTION="${{1:?usage: deploy.sh <apply|plan|destroy>}}"
COMPOSE=./reference/{GUIDED_REL}/procedure/compose.sh

if grep -rl 'REPLACE_ME_' config >/dev/null; then
  echo "Fill in the placeholders first (see README.md):" >&2
  grep -rn 'REPLACE_ME_' config >&2
  exit 1
fi
: "${{TF_STATE_BUCKET:?set TF_STATE_BUCKET, an existing S3 bucket for the Terraform state}}"
: "${{TF_STATE_REGION:?set TF_STATE_REGION, the region of that bucket}}"
export TF_STATE_BUCKET TF_STATE_REGION

case "$ACTION" in
apply | plan)
{forward}
  ;;
destroy)
{backward}
  ;;
*)
  echo "unknown action: $ACTION" >&2
  exit 1
  ;;
esac
"""


def readme(contract, name, choices, lock):
    ref = contract["reference"]
    rows = "\n".join(f"| `{PLACEHOLDER.format(p['name'])}` | {', '.join(f'`{f}`' for f in p['files'])} | {p['description']} |"
                     for p in lock["placeholders"])
    warnings = "\n".join(f"- {w}" for w in lock["warnings"]) or "- None."
    imgs = "\n".join(f"- `{k}`: `{v}`" for k, v in sorted(lock["camunda"]["images"].items()))
    return f"""# {name}

Terraform for Camunda {ref['camunda_minor']} on Amazon ECS Fargate, generated from your choices.
**Support status: {contract['support']['status']}.** {contract['support']['statement']}

{ref['statement']}

- Reference: `{ref['repository']}` at `{lock['reference']['ref']}`, `{ref['path']}`
- Choices, versions and the sha256 of every file: `camunda-bundle.lock.json`

Images:

{imgs}

## Fill in

| Placeholder | Files | What |
|---|---|---|
{rows}

No secret goes into these files: passwords are generated during the apply and stored in AWS
Secrets Manager, OIDC client secrets are referenced by ARN. The Terraform state holds them:
keep the state bucket private and encrypted.

## Before you deploy

{warnings}

## Deploy, update, destroy

Needs Terraform >= 1.9, the AWS CLI, jq, bash and AWS credentials for the target account. The
providers are pinned in each stage's `.terraform.lock.hcl`.

```bash
export TF_STATE_BUCKET=<existing bucket> TF_STATE_REGION=<its region>
./deploy.sh plan     # once the earlier stages exist; see the reference README
./deploy.sh apply
./deploy.sh destroy
```

Each stage keeps its own state (`<prefix><stage>/terraform.tfstate`). `deploy.sh` passes each
stage the outputs that the earlier stages saved under `./debug` of this directory, not the S3
state. Those files hold resource IDs and ARNs, never a sensitive output such as a password, and
`.gitignore` keeps `debug/` out of version control. Keep it next to `config/` on the machine you
deploy from; in a new directory, run `./deploy.sh apply` once before a `plan` or a `destroy`, so
that `debug/` exists again. Read the generated passwords from Secrets Manager or with
`terraform output -raw` in the stage, not from `debug/`.

To update, generate the bundle again for the newer reference version with the choices of
`camunda-bundle.lock.json`, compare the two locks, copy your filled-in `config/` and the `debug/`
directory over, and apply. The state bucket stays. The buckets are not deleted while they hold
objects.
"""


def render(contract, choices, ref=None, tree=None):
    """Returns {relative path: (mode, bytes)} of the bundle, or raises Refused.

    `tree` replaces the git or working tree as the source of the reference files: the reference
    snapshot (scripts/reference-snapshot) passes its tree, with the third-party modules vendored,
    and the lock then records them and the patches that point the module calls at them."""
    reasons = refusals(contract, choices)
    if reasons:
        raise Refused(reasons)
    tree = tree or Tree(ref)
    image_map = images(contract, tree)
    configs = configs_of(contract, choices)
    layout = layout_of(contract, choices)
    name = f"camunda-{contract['reference']['camunda_minor']}-aws-ecs-{layout}-{choice_id(choices)}"

    stages = sorted({s for _, ss in configs.values() for s in ss})
    dirs = set()
    for s in stages:
        dirs.add(stage_dir(s))
        dirs |= module_closure(tree, stage_dir(s))
    files = {}
    for d in sorted(dirs):
        for p in tree.files(d):
            if "/tests/" in p[len(d):] or "/test/" in p[len(d):]:
                continue
            files[f"reference/{p}"] = (tree.mode(p), tree.read(p))
    compose = f"{GUIDED_REL}/procedure/compose.sh"
    files[f"reference/{compose}"] = (0o755, tree.read(compose))
    files["reference/LICENSE"] = (0o644, tree.read("LICENSE"))

    items, placeholders = contributions(contract, choices, image_map)
    for config, by_stage in items.items():
        for stage, entries in by_stage.items():
            files[f"config/{config}/{stage}.tfvars"] = (0o644, render_tfvars(entries).encode())
    files["deploy.sh"] = (0o755, deploy_script(contract, choices).encode())
    files[".gitignore"] = (0o644, b"# Work files of deploy.sh and Terraform: stage outputs, provider plugins.\ndebug/\n.terraform/\n")

    lock = {
        "schema": LOCK_SCHEMA,
        "contract": {"schema": contract["schema"], "sha256": hashlib.sha256(tree.read(CONTRACT_REL)).hexdigest()},
        "name": name,
        "layout": layout,
        "support": contract["support"],
        "camunda": {
            "minor": contract["reference"]["camunda_minor"],
            "channel": contract["reference"]["channel"],
            "release": contract["reference"]["release"],
            "images": image_map,
        },
        "reference": {
            "repository": contract["reference"]["repository"],
            "path": contract["reference"]["path"],
            "ref": ref or "working-tree",
        },
        "providers": provider_versions(tree, stages),
        "choices": choices,
        "warnings": [w["text"] for w in contract["warnings"] if matches(w["when"], choices)],
        "placeholders": [
            {"name": p, "description": contract["placeholders"][p]["description"], "files": sorted(fs)}
            for p, fs in sorted(placeholders.items())
        ],
        "files": [],
    }
    if hasattr(tree, "provenance"):
        lock["third_party"], lock["patches"] = tree.provenance(sorted(p[len("reference/"):] for p in files if p.startswith("reference/")))
    files["README.md"] = (0o644, readme(contract, name, choices, lock).encode())
    # A list of {path, sha256} rather than a map: a digest on the same line as a path such as
    # secrets.tf reads as a leaked key to secret scanners.
    lock["files"] = [{"path": p, "sha256": hashlib.sha256(b).hexdigest()} for p, (_, b) in sorted(files.items())]
    files["camunda-bundle.lock.json"] = (0o644, (json.dumps(lock, indent=1, sort_keys=True) + "\n").encode())
    return name, files


def write_dir(name, files, out):
    root = Path(out) / name
    if root.exists():
        shutil.rmtree(root)
    for path, (mode, data) in sorted(files.items()):
        f = root / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        f.chmod(mode)
    return root


def write_zip(name, files, out):
    """Store-only zip with sorted entries, a fixed date and only the file mode as metadata."""
    target = Path(out) / f"{name}.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_STORED) as z:
        for path, (mode, data) in sorted(files.items()):
            info = zipfile.ZipInfo(f"{name}/{path}", date_time=ZIP_DATE)
            info.create_system = 3
            info.external_attr = (0o100000 | mode) << 16
            info.compress_type = zipfile.ZIP_STORED
            z.writestr(info, data)
    return target


# --- checks ------------------------------------------------------------------------------------


def check(contract, wiring=False, ref=None):
    """Returns a list of problems; empty when the contract holds."""
    problems = []
    tree = Tree(ref)
    all_stages = sorted({s for ss in contract["plans"].values() for s in ss})

    # Choices, refusals, layouts, placeholders and variables refer to what exists.
    for r in contract["refusals"] + contract["warnings"] + list(contract["layouts"].values()) + contract["variables"]:
        for k, values in (r.get("when") or {}).items():
            if k not in contract["choices"]:
                problems.append(f"unknown choice {k} in {r}")
            else:
                problems += [f"{k} = {v!r} is not a value of the choice" for v in values if v not in contract["choices"][k]["values"]]
    declared = {s: declared_variables(tree, s) for s in all_stages}
    for entry in contract["variables"]:
        stages = all_stages if entry["stage"] == "*" else [entry["stage"]]
        for s in stages:
            if s not in declared:
                problems.append(f"unknown stage {s}")
            elif entry["name"] not in declared[s]:
                problems.append(f"{s} declares no variable {entry['name']}")
        _, phs = resolve_value(entry, contract, {k: "" for k in contract["images"]})
        problems += [f"placeholder {p} is not described" for p in phs if p not in contract["placeholders"]]

    # Images: the stage defaults are the recorded images, on the minor the contract states.
    minor = contract["reference"]["camunda_minor"]
    camunda_version = (REPO / ".camunda-version").read_text().strip() if not ref else git("show", f"{ref}:.camunda-version").decode().strip()
    if camunda_version != minor:
        problems.append(f".camunda-version is {camunda_version}, the contract says {minor}")
    for key, image in images(contract, tree).items():
        spec = contract["images"][key]
        if image is None:
            problems.append(f"{spec['stage']} has no string default for {spec['variable']}")
            continue
        tag = image.rsplit(":", 1)[-1]
        if spec["minor"] is None:
            continue
        if not tag.startswith(spec["minor"] + "."):
            problems.append(f"{key} image {image} is not on {spec['minor']}")
        if spec["minor"] != minor and not spec.get("minor_exception"):
            problems.append(f"{key} is on {spec['minor']}, not {minor}, without a minor_exception")
        if spec["minor"] == minor:
            prerelease = "-" in tag
            if contract["reference"]["channel"] == "next" and not prerelease:
                problems.append(f"{key} image {image} is a release, but channel next has no release of {minor}")
            if contract["reference"]["channel"] == "stable" and prerelease:
                problems.append(f"{key} image {image} is a pre-release on the stable channel")

    # Provider locks: every stage has one, it covers the providers it requires with five
    # platforms, and all stages pin the same versions.
    for s in all_stages:
        lock = f"{stage_dir(s)}/.terraform.lock.hcl"
        if lock not in tree.modes:
            problems.append(f"{s} has no committed .terraform.lock.hcl")
            continue
        text = tree.read(lock).decode()
        locked = set(re.findall(r'provider "registry\.terraform\.io/([^"]+)"', text))
        required = set(re.findall(r'source\s*=\s*"([a-z0-9-]+/[a-z0-9-]+)"', tf_text(tree, stage_dir(s))))
        for d in module_closure(tree, stage_dir(s)):
            required |= set(re.findall(r'source\s*=\s*"(hashicorp/[a-z0-9-]+)"', tf_text(tree, d)))
        problems += [f"{s}: lock misses {p}" for p in sorted(required - locked)]
        for block in re.findall(r'provider "[^"]+" \{.*?\n\}', text, re.DOTALL):
            if block.count("h1:") < 5:
                problems.append(f"{s}: {block.splitlines()[0]} has fewer than 5 platform hashes")
    for source, versions in provider_versions(tree, all_stages).items():
        if len(versions) > 1:
            problems.append(f"{source} is locked at {versions} across the stages")

    # The matrix: every combination is either refused with a reason or renders.
    total = supported = 0
    for choices in combinations(contract):
        total += 1
        if refusals(contract, choices):
            continue
        supported += 1
        try:
            items, _ = contributions(contract, choices, images(contract, tree))
        except Exception as e:  # noqa: BLE001 - reported as a problem of this choice set
            problems.append(f"{choices}: {e}")
            continue
        for config, by_stage in items.items():
            for stage, entries in by_stage.items():
                names = [n for n, _, _ in entries]
                problems += [f"{choices}: {config}/{stage} sets {n} twice" for n in set(names) if names.count(n) > 1]
                if "prefix" not in names:
                    problems.append(f"{choices}: {config}/{stage} has no prefix")
    if total != contract["matrix"]["combinations"] or supported != contract["matrix"]["supported"]:
        problems.append(f"matrix: {supported} of {total} combinations supported, the contract records "
                        f"{contract['matrix']['supported']} of {contract['matrix']['combinations']}")
    for name, choices in contract["golden"].items():
        if refusals(contract, choices):
            problems.append(f"golden {name} is refused")
    for name, choices in contract["refused_examples"].items():
        if not refusals(contract, choices):
            problems.append(f"refused example {name} is supported")

    if wiring:
        problems += check_wiring(contract, tree)
    return problems


def wiring_env(contract, choices, step, fixtures, work):
    layout = contract["layouts"][layout_of(contract, choices)]
    env = {k: v for k, v in os.environ.items() if not k.endswith("_OUTPUTS_FILE")}
    for k in ("SKIP_STAGES", "ONLY_STAGES", "CLUSTER_ID", "CLUSTER_REGISTRATIONS_DIR", "STATE_KEY_PREFIX"):
        env.pop(k, None)
    env.update(layout.get("env", {}))
    env.update(step["env"])
    env["PLAN"] = step["plan"]
    env["WORK_DIR"] = str(work)
    for k, v in list(env.items()):
        if k.endswith("_OUTPUTS_FILE"):
            env[k] = str(fixtures / Path(v).name)
    if "CLUSTER_REGISTRATIONS_DIR" in env:
        reg = work / "registrations"
        reg.mkdir(parents=True, exist_ok=True)
        cluster = json.loads((fixtures / "camunda.outputs.json").read_text())["cluster_registration"]["value"]
        (reg / f"{step['env'].get('CLUSTER_ID', 'main')}.json").write_text(json.dumps(cluster))
        env["CLUSTER_REGISTRATIONS_DIR"] = str(reg)
    env.pop("ONLY_STAGES", None)
    env.pop("SKIP_STAGES", None)
    return env


def run_wiring(contract, choices, step, config_dir, scratch, compose=GUIDED / "procedure" / "compose.sh", fixtures=FIXTURES):
    work = scratch / f"work-{step['config']}-{step['plan']}"
    if work.exists():
        shutil.rmtree(work)
    (work / "stages").mkdir(parents=True)
    for f in fixtures.glob("*.outputs.json"):
        shutil.copy(f, work / "stages" / f.name)
    env = wiring_env(contract, choices, step, fixtures, work)
    r = subprocess.run(["bash", str(compose), "wiring", str(config_dir)], check=False, env=env, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"compose.sh wiring failed: {r.stderr.strip()}")
    return {p.name.split(".")[0]: json.loads(p.read_text()) for p in (work / "stages").glob("*.wiring.tfvars.json")}


def check_wiring(contract, tree):
    """No generated variable may override what compose.sh wires from the stages before it."""
    problems = []
    scratch = Path(os.environ.get("BUNDLE_SCRATCH", REPO / "debug" / "bundle-check"))
    scratch.mkdir(parents=True, exist_ok=True)
    image_map = images(contract, tree)
    for choices in combinations(contract):
        if refusals(contract, choices):
            continue
        items, _ = contributions(contract, choices, image_map)
        config_root = scratch / "config"
        if config_root.exists():
            shutil.rmtree(config_root)
        for config, by_stage in items.items():
            (config_root / config).mkdir(parents=True)
            for stage, entries in by_stage.items():
                (config_root / config / f"{stage}.tfvars").write_text(render_tfvars(entries))
        for step in contract["layouts"][layout_of(contract, choices)]["steps"]:
            try:
                wired = run_wiring(contract, choices, step, config_root / step["config"], scratch)
            except RuntimeError as e:
                problems.append(f"{choices}: {e}")
                continue
            for stage, entries in items[step["config"]].items():
                overlap = {n for n, _, _ in entries} & set(wired.get(stage, {}))
                problems += [f"{choices}: {step['config']}/{stage}.tfvars overrides the wired {n}" for n in sorted(overlap)]
    return problems


# --- verify and typecheck an unpacked bundle ---------------------------------------------------


def verify(bundle):
    bundle = Path(bundle)
    lock = json.loads((bundle / "camunda-bundle.lock.json").read_text())
    problems = []
    # Work files of a deployed bundle (debug/, .terraform/) are not part of it.
    present = {p.relative_to(bundle).as_posix() for p in bundle.rglob("*") if p.is_file() and ".terraform" not in p.parts
               and "typecheck" not in p.parts and p.relative_to(bundle).parts[0] != "debug"}
    present.discard("camunda-bundle.lock.json")
    listed = {entry["path"]: entry["sha256"] for entry in lock["files"]}
    for path, digest in listed.items():
        f = bundle / path
        if not f.is_file():
            problems.append(f"missing {path}")
        elif hashlib.sha256(f.read_bytes()).hexdigest() != digest:
            problems.append(f"checksum mismatch {path}")
    problems += [f"not in the lock: {p}" for p in sorted(present - set(listed))]
    return problems


TYPECHECK_TEST = """# Generated by bundle.py typecheck: a plan with mocked providers, so that every variable of
# the bundle is type-checked and validated without AWS.
{mocks}
run "typecheck" {{
  command = plan
}}
"""

MOCKS = {
    "aws": """mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = { account_id = "000000000000" }
  }
  mock_data "aws_availability_zones" {
    defaults = { names = ["eu-west-1a", "eu-west-1b", "eu-west-1c"] }
  }
  mock_data "aws_subnet" {
    defaults = { availability_zone = "eu-west-1a" }
  }
  mock_resource "aws_iam_policy" {
    defaults = { arn = "arn:aws:iam::000000000000:policy/mock" }
  }
  mock_resource "aws_secretsmanager_secret" {
    defaults = { arn = "arn:aws:secretsmanager:eu-west-1:000000000000:secret:mock" }
  }
  mock_resource "aws_rds_cluster" {
    defaults = { cluster_resource_id = "cluster-MOCK", endpoint = "db.example", port = 5432 }
  }
}""",
    "random": 'mock_provider "random" {}',
    "null": 'mock_provider "null" {}',
}


def typecheck(bundle, contract, log=print):
    bundle = Path(bundle).resolve()
    lock = json.loads((bundle / "camunda-bundle.lock.json").read_text())
    choices = lock["choices"]
    ref_root = bundle / "reference"
    compose = ref_root / GUIDED_REL / "procedure" / "compose.sh"
    scratch = bundle.parent / f"{bundle.name}.typecheck"
    if scratch.exists():
        shutil.rmtree(scratch)
    problems = []
    for step in contract["layouts"][layout_of(contract, choices)]["steps"]:
        config = bundle / "config" / step["config"]
        filled = scratch / "filled" / step["config"]
        filled.mkdir(parents=True, exist_ok=True)
        for f in config.glob("*.tfvars"):
            text = f.read_text()
            for name, spec in contract["placeholders"].items():
                text = text.replace(PLACEHOLDER.format(name), spec["example"])
            if "REPLACE_ME_" in text:
                problems.append(f"{f}: a placeholder has no example")
            (filled / f.name).write_text(text)
        wired = run_wiring(contract, choices, step, filled, scratch, compose=compose)
        stages = [s for s in contract["plans"][step["plan"]] if s not in step.get("skip", [])]
        if step["env"].get("ONLY_STAGES"):
            stages = step["env"]["ONLY_STAGES"].split()
        elif step["env"].get("SKIP_STAGES"):
            stages = [s for s in stages if s not in step["env"]["SKIP_STAGES"].split()]
        for stage in stages:
            d = ref_root / STAGES_REL / stage
            providers = set(re.findall(r'source\s*=\s*"hashicorp/([a-z0-9-]+)"', (d / "config.tf").read_text()))
            (d / "typecheck").mkdir(exist_ok=True)
            (d / "typecheck" / "typecheck.tftest.hcl").write_text(
                TYPECHECK_TEST.format(mocks="\n".join(MOCKS[p] for p in sorted(providers))))
            wiring_file = scratch / f"{step['config']}-{stage}.wiring.tfvars.json"
            wiring_file.write_text(json.dumps(wired.get(stage, {})))
            args = ["-var-file", str(wiring_file)]
            if (filled / f"{stage}.tfvars").is_file():
                args += ["-var-file", str(filled / f"{stage}.tfvars")]
            for cmd in (["init", "-backend=false", "-input=false", "-lockfile=readonly"],
                        ["test", "-no-color", "-test-directory=typecheck", *args]):
                r = subprocess.run(["terraform", f"-chdir={d}", *cmd], check=False, capture_output=True, text=True)
                if r.returncode != 0:
                    problems.append(f"{step['config']}/{stage}: terraform {cmd[0]} failed\n{r.stdout[-3000:]}{r.stderr[-3000:]}")
                    break
            else:
                log(f"typecheck {step['config']}/{stage}: ok")
            shutil.rmtree(d / "typecheck")
    return problems


# --- command line ------------------------------------------------------------------------------


def choices_arg(contract, value):
    if value in contract["golden"]:
        return contract["golden"][value]
    if value in contract["refused_examples"]:
        return contract["refused_examples"][value]
    return json.loads(Path(value).read_text())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("check")
    p.add_argument("--wiring", action="store_true")
    p.add_argument("--ref")
    p = sub.add_parser("matrix")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("render")
    p.add_argument("choices")
    p.add_argument("out")
    p.add_argument("--zip", action="store_true")
    p.add_argument("--ref")
    p = sub.add_parser("verify")
    p.add_argument("bundle")
    p = sub.add_parser("typecheck")
    p.add_argument("bundle")
    args = parser.parse_args(argv)
    contract = load_contract()

    if args.command == "check":
        problems = check(contract, wiring=args.wiring, ref=args.ref)
        for prob in problems:
            print(f"FAIL {prob}", file=sys.stderr)
        if not problems:
            m = contract["matrix"]
            print(f"contract ok: {m['supported']} of {m['combinations']} combinations supported")
        return 1 if problems else 0
    if args.command == "matrix":
        rows = [{"choices": c, "refused": refusals(contract, c)} for c in combinations(contract)]
        if args.json:
            print(json.dumps(rows, indent=1))
        else:
            for row in rows:
                status = "refused: " + "; ".join(row["refused"]) if row["refused"] else "supported"
                print(json.dumps(row["choices"], sort_keys=True), status)
        return 0
    if args.command == "render":
        try:
            name, files = render(contract, choices_arg(contract, args.choices), ref=args.ref)
        except Refused as e:
            print("Terraform for these choices is not available:", file=sys.stderr)
            for reason in e.reasons:
                print(f"- {reason}", file=sys.stderr)
            return 2
        target = write_zip(name, files, args.out) if args.zip else write_dir(name, files, args.out)
        print(target)
        return 0
    if args.command == "verify":
        problems = verify(args.bundle)
        for prob in problems:
            print(f"FAIL {prob}", file=sys.stderr)
        return 1 if problems else 0
    if args.command == "typecheck":
        problems = typecheck(args.bundle, contract)
        for prob in problems:
            print(f"FAIL {prob}", file=sys.stderr)
        return 1 if problems else 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
