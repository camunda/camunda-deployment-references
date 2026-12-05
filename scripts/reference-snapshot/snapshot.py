#!/usr/bin/env python3
"""Build and verify the reference snapshot: the pinned, vendored input of the docs bundle generator.

The snapshot is made once per reference commit (a release, alpha or weekly tag). It holds:

- the reference tree: the files the bundles copy, read from git at that commit, with every
  third-party Terraform module vendored at a pinned upstream commit, the calls to them patched to
  the vendored copy, and a provider lock for every Terraform root;
- manifest.json: every choice set of every bundle family, already resolved by the family's own
  generator (aws/containers/ecs-guided/bundle/bundle.py, generic/kubernetes/production-bundles/
  tools/bundle.py) into a refusal with its reasons or a bundle: a list of files by sha256 and the
  sha256 of the zip they make;
- blobs/<sha256>: the content of every file the manifest names;
- snapshot.json: the provenance record (inputs, vendored modules, patches, added locks, the tree);
- two zips and SHA256SUMS, the subjects of a build attestation.

The docs never resolve a choice: bundle(choices, manifest) looks the choice set up, fetches the
blobs, checks their sha256, writes the zip and checks its sha256 (see bundle.mjs and README.md).

  snapshot.py build OUT [--commit REF] [--tag TAG] [--vendor-cache DIR] [--allow-dirty]
  snapshot.py verify OUT                   checksums, manifest and record, every bundle's zip
  snapshot.py bundle OUT FAMILY CHOICES ZIP
                                           the Python twin of bundle.mjs: write the zip of a choice
                                           set from the manifest and blobs, or exit 2 with reasons
  snapshot.py lock-roots [--vendor-cache DIR]
                                           maintainer: write the provider locks of the roots that do
                                           not commit one (terraform, network)
  snapshot.py pin-vendor [--vendor-cache DIR]
                                           maintainer: write the digest of each vendored module into
                                           config.json after changing a pin (network)

Standard library, plus PyYAML for the Kubernetes family.
"""

import argparse
import hashlib
import importlib.util
import io
import itertools
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
HERE_REL = HERE.relative_to(REPO).as_posix()
CONFIG_REL = f"{HERE_REL}/config.json"
MANIFEST_SCHEMA = "camunda-reference-snapshot/v1"
RECORD_SCHEMA = "camunda-reference-snapshot-record/v1"
ZIP_DATE = (1980, 1, 1, 0, 0, 0)
LOCK_PLATFORMS = ["linux_amd64", "linux_arm64", "darwin_amd64", "darwin_arm64", "windows_amd64"]
EXCLUDED_PARTS = {"test", "tests", "__pycache__", ".terraform"}


def scratch_root():
    """<repo>/debug: gitignored, and absent from a fresh checkout."""
    root = REPO / "debug"
    root.mkdir(exist_ok=True)
    return root


class SnapshotError(Exception):
    pass


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def canonical_json(value):
    return (json.dumps(value, indent=1, sort_keys=True, ensure_ascii=True) + "\n").encode()


def choice_key(axes, choices):
    """The lookup key of a choice set: its values on the axes, as compact JSON (JSON.stringify)."""
    return json.dumps([choices.get(a) for a in axes], separators=(",", ":"), ensure_ascii=True)


def clean_env():
    # A GIT_DIR or GIT_INDEX_FILE inherited from a hook would point git at another repository.
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def run_git(*args, cwd=REPO):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, env=clean_env(), check=False)
    if r.returncode != 0:
        raise SnapshotError(f"git {' '.join(args)}: {r.stderr.decode().strip()}")
    return r.stdout


def git_files(commit, cwd=REPO):
    """path -> (mode, blob) of every file at commit."""
    out = {}
    for record in filter(None, run_git("ls-tree", "-r", "-z", commit, cwd=cwd).split(b"\0")):
        meta, path = record.split(b"\t", 1)
        mode, kind, blob = meta.decode().split()
        if kind == "blob":
            out[path.decode()] = (mode, blob)
    return out


class Blobs:
    """Reads git blobs through one `git cat-file --batch` process."""

    def __init__(self, cwd=REPO):
        self.proc = subprocess.Popen(["git", "-C", str(cwd), "cat-file", "--batch"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, env=clean_env())
        self.cache = {}

    def read(self, blob):
        if blob not in self.cache:
            self.proc.stdin.write(f"{blob}\n".encode())
            self.proc.stdin.flush()
            header = self.proc.stdout.readline().split()
            if len(header) != 3:
                raise SnapshotError(f"git cat-file: no blob {blob}")
            data = self.proc.stdout.read(int(header[2]))
            self.proc.stdout.read(1)
            self.cache[blob] = data
        return self.cache[blob]

    def close(self):
        self.proc.stdin.close()
        self.proc.wait()


def zip_bytes(name, files):
    """Store-only zip: entries `name/path` sorted by path, dated 1980-01-01 00:00, Unix modes.

    `files` maps a path to (mode, bytes). bundle.mjs writes the same bytes; so do both families'
    write_zip, which build() checks for every bundle."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as z:
        for path, (mode, data) in sorted(files.items()):
            info = zipfile.ZipInfo(f"{name}/{path}", date_time=ZIP_DATE)
            info.create_system = 3
            info.external_attr = (0o100000 | mode) << 16
            info.compress_type = zipfile.ZIP_STORED
            z.writestr(info, data)
    return buffer.getvalue()


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# --- vendored third-party modules -------------------------------------------------------------


def registry_parts(source):
    """terraform-aws-modules/iam/aws//modules/x -> ("terraform-aws-modules/iam/aws", "modules/x")."""
    base, _, sub = source.partition("//")
    # A dotted first segment is a host (github.com/org/repo, bitbucket.org/…), not a registry namespace.
    if base.count("/") != 2 or ":" in base or base.startswith((".", "/")) or "." in base.split("/")[0]:
        return None
    return base, sub


def fileset_digest(files):
    """sha256 of `<mode> <sha256>  <path>` lines, sorted by path: one digest for a set of files."""
    lines = "".join(f"{mode:o} {sha256(data)}  {path}\n" for path, (mode, data) in sorted(files.items()))
    return sha256(lines.encode())


class Vendored:
    def __init__(self, pin, path, files):
        self.pin, self.path, self.files = pin, path, files  # files: relative path -> (mode, bytes)

    @property
    def digest(self):
        return fileset_digest(self.files)

    def record(self):
        return {"source": self.pin["source"], "version": self.pin["version"], "repository": self.pin["repository"],
                "tag": self.pin["tag"], "commit": self.pin["commit"], "license": self.pin["license"],
                "path": self.path, "sha256": self.digest, "files": len(self.files)}


def fetch_vendored(config, cache, verify_digest=True):
    """Clone every pinned module at its tag (or reuse the cache), check the commit and the digest."""
    vendor = config["vendor"]
    out = []
    for pin in vendor["modules"]:
        clone = Path(cache) / f"{pin['repository'].rstrip('/').rsplit('/', 1)[-1]}-{pin['tag']}"
        if not (clone / ".git").exists():
            clone.parent.mkdir(parents=True, exist_ok=True)
            r = subprocess.run(["git", "-c", "advice.detachedHead=false", "clone", "-q", "--depth", "1", "--branch", pin["tag"],
                                f"{pin['repository']}.git", str(clone)], capture_output=True, env=clean_env(), check=False)
            if r.returncode != 0:
                raise SnapshotError(f"cannot fetch {pin['repository']} {pin['tag']}: {r.stderr.decode().strip()}")
        head = run_git("rev-parse", "HEAD^{commit}", cwd=clone).decode().strip()
        if head != pin["commit"]:
            raise SnapshotError(f"{pin['repository']} {pin['tag']} is commit {head}, the pin says {pin['commit']}")
        blobs = Blobs(clone)
        files = {}
        for path, (mode, blob) in git_files(head, cwd=clone).items():
            parts = path.split("/")
            # Upstream tests and examples stay out at any depth: nested module tests carry fixture
            # credentials that secret scanners flag in every bundle.
            if set(parts[:-1]) & set(vendor["exclude"]) or any(p.startswith(".") for p in parts):
                continue
            if path.endswith(".md"):
                # Upstream documentation stays upstream; the LICENSE stays with the code.
                continue
            if mode == "120000":
                raise SnapshotError(f"{pin['repository']}: symlink {path} is not vendored")
            files[path] = (0o755 if mode == "100755" else 0o644, blobs.read(blob))
        blobs.close()
        if "LICENSE" not in files:
            raise SnapshotError(f"{pin['repository']} {pin['tag']} has no LICENSE")
        path = f"{vendor['path']}/{pin['source']}/{pin['version']}"
        module = Vendored(pin, path, files)
        if verify_digest and module.digest != pin["sha256"]:
            raise SnapshotError(f"{pin['source']} {pin['version']}: vendored files hash to {module.digest}, the pin says {pin['sha256']}")
        out.append(module)
    return out


# --- the reference tree -----------------------------------------------------------------------

MODULE_START = re.compile(r'^module\s+"([^"]+)"\s*\{\s*$')
ATTRIBUTE = re.compile(r'^(\s*)([A-Za-z_][A-Za-z0-9_-]*)(\s*)=(\s*)(.*)$')


def realign(lines, index):
    """Re-pad the `=` of the run of single-line attributes around lines[index], as terraform fmt does."""
    def single(i):
        m = ATTRIBUTE.match(lines[i])
        return m and not re.search(r"[\[{(]\s*(#.*)?$|<<-?\w+$", m.group(5)) and m.group(1) == ATTRIBUTE.match(lines[index]).group(1)

    start = end = index
    while start > 0 and single(start - 1):
        start -= 1
    while end + 1 < len(lines) and single(end + 1):
        end += 1
    width = max(len(ATTRIBUTE.match(lines[i]).group(2)) for i in range(start, end + 1))
    for i in range(start, end + 1):
        m = ATTRIBUTE.match(lines[i])
        lines[i] = f"{m.group(1)}{m.group(2).ljust(width)} = {m.group(5)}"


def patch_module_calls(path, text, vendored_by_source):
    """Point every registry module call of a .tf file at its vendored copy.

    Returns (new text, [calls]); a registry call without a pin is an error."""
    lines = text.split("\n")
    calls = []
    i = 0
    while i < len(lines):
        m = MODULE_START.match(lines[i])
        if not m:
            i += 1
            continue
        end = next((j for j in range(i + 1, len(lines)) if lines[j] == "}"), None)
        if end is None:
            raise SnapshotError(f"{path}: module {m.group(1)} has no closing brace at column 0")
        src_i = ver_i = None
        for j in range(i + 1, end):
            a = ATTRIBUTE.match(lines[j])
            if a and a.group(1) == "  " and a.group(2) == "source":
                src_i = j
            if a and a.group(1) == "  " and a.group(2) == "version":
                ver_i = j
        if src_i is None:
            i = end + 1
            continue
        source = re.match(r'"([^"]+)"', ATTRIBUTE.match(lines[src_i]).group(5))
        parts = registry_parts(source.group(1)) if source else None
        if not parts:
            if source and not source.group(1).startswith(("./", "../")):
                # git::, https://, s3:: and the like would be downloaded at init: nothing to vendor them from.
                raise SnapshotError(f"{path}: module {m.group(1)} has the remote source {source.group(1)}, which cannot be vendored")
            i = end + 1
            continue
        base, sub = parts
        if ver_i is None:
            raise SnapshotError(f"{path}: module {m.group(1)} calls {base} without a version")
        version_value = re.match(r'"([^"]+)"', ATTRIBUTE.match(lines[ver_i]).group(5))
        version = version_value.group(1).removeprefix("v") if version_value else None
        if not version or not re.fullmatch(r"\d+\.\d+\.\d+", version):
            raise SnapshotError(f"{path}: module {m.group(1)} calls {base} at {version_value.group(1) if version_value else '?'}: only exact versions can be vendored")
        module = vendored_by_source.get((base, version))
        if not module:
            raise SnapshotError(f"{path}: module {m.group(1)} calls {base} {version}, which config.json does not vendor")
        target = f"{module.path}/{sub}" if sub else module.path
        relative = posixpath.relpath(target, posixpath.dirname(path))
        if not relative.startswith("."):
            relative = f"./{relative}"
        indent = ATTRIBUTE.match(lines[src_i]).group(1)
        lines[src_i] = f'{indent}source = "{relative}"'
        del lines[ver_i]
        end -= 1
        realign(lines, src_i if src_i < ver_i else src_i - 1)
        calls.append({"module": m.group(1), "source": source.group(1), "version": version, "vendoredAt": module.path})
        i = end + 1
    return "\n".join(lines), calls


class ReferenceTree:
    """The repository at one commit, plus the vendored modules and the lock overlays, with every
    registry module call patched to its vendored copy. Reads are lazy; patches are recorded."""

    def __init__(self, commit, vendored, overlays):
        self.commit = commit
        self.git = git_files(commit)
        self.blobs = Blobs()
        self.vendored = vendored
        self.by_source = {(v.pin["source"], v.pin["version"]): v for v in vendored}
        self.entries = {p: ("git", mode, blob) for p, (mode, blob) in self.git.items()}
        for v in vendored:
            for rel, (mode, data) in v.files.items():
                self.entries[f"{v.path}/{rel}"] = ("data", "100755" if mode == 0o755 else "100644", data)
        self.overlays = {}
        for path, (origin, data) in overlays.items():
            if path in self.entries:
                raise SnapshotError(f"{path} exists at {commit[:12]}: remove the overlay {origin}")
            self.entries[path] = ("data", "100644", data)
            self.overlays[path] = origin
        self.patches = {}
        self.cache = {}

    def exists(self, path):
        return path in self.entries

    def raw_mode(self, path):
        return self.entries[path][1]

    def under(self, prefix):
        prefix = prefix.rstrip("/")
        return sorted(p for p in self.entries if p == prefix or p.startswith(prefix + "/"))

    def read_raw(self, path):
        kind, _, ref = self.entries[path]
        return self.blobs.read(ref) if kind == "git" else ref

    def read(self, path):
        """Content of a file, patched; a symlink is read as its target text (see resolve)."""
        if path not in self.cache:
            data = self.read_raw(path)
            if path.endswith(".tf") and self.raw_mode(path) != "120000" and b"module" in data:
                text, calls = patch_module_calls(path, data.decode(), self.by_source)
                if calls:
                    patched = text.encode()
                    self.patches[path] = {"path": path, "sha256Before": sha256(data), "sha256After": sha256(patched), "calls": calls}
                    data = patched
            self.cache[path] = data
        return self.cache[path]

    def resolve(self, path, depth=0):
        """(content, executable, symlink target or None), symlinks dereferenced."""
        if self.raw_mode(path) == "120000":
            if depth > 8:
                raise SnapshotError(f"{path}: symlink loop")
            target = posixpath.normpath(posixpath.join(posixpath.dirname(path), self.read_raw(path).decode()))
            content, executable, _ = self.resolve(target, depth + 1)
            return content, executable, target
        return self.read(path), self.raw_mode(path) == "100755", None

    def vendored_at(self, directory):
        for v in self.vendored:
            if directory == v.path or directory.startswith(v.path + "/"):
                return v
        return None

    def provenance(self, paths):
        """(vendored modules, patches) behind a set of paths, for a bundle lock."""
        paths = set(paths)
        modules = [v for v in self.vendored if any(p.startswith(v.path + "/") for p in paths)]
        third_party = [{"source": v.pin["source"], "version": v.pin["version"], "repository": v.pin["repository"],
                        "commit": v.pin["commit"], "license": v.pin["license"], "vendored_at": v.path, "sha256": v.digest}
                       for v in modules]
        patches = [{"path": p["path"], "sha256_before": p["sha256Before"], "sha256_after": p["sha256After"]}
                   for path, p in sorted(self.patches.items()) if path in paths]
        return third_party, patches


class EcsTree:
    """The interface of the ECS generator's Tree (bundle.py) over the reference tree."""

    def __init__(self, tree):
        self.tree = tree
        self.ref = tree.commit
        self.modes = {p: tree.raw_mode(p) for p in tree.entries}

    def files(self, prefix):
        return [p for p in self.tree.under(prefix) if p != prefix.rstrip("/")]

    def read(self, path):
        return self.tree.read(path)

    def mode(self, path):
        return 0o755 if self.modes[path] == "100755" else 0o644

    def provenance(self, paths):
        return self.tree.provenance(paths)


class KubeSource:
    """The interface of the Kubernetes generator's GitSource (tools/bundle.py) over the reference tree."""

    def __init__(self, tree, error):
        self.tree, self.error, self.commit = tree, error, tree.commit

    def ls(self, path):
        entries = [(self.tree.raw_mode(p), "", p) for p in self.tree.under(path)]
        if not entries:
            raise self.error(f"{path} does not exist at {self.commit}")
        return entries

    def read(self, path):
        if not self.tree.exists(path):
            raise self.error(f"{path} does not exist at {self.commit}")
        return self.tree.resolve(path)

    def vendored(self, directory):
        v = self.tree.vendored_at(directory)
        if not v:
            return None
        return {"path": v.path, "source": v.pin["source"], "version": v.pin["version"],
                "files": sorted(f"{v.path}/{rel}" for rel in v.files)}


def terraform_closure(tree, roots):
    """Every file the roots need: each reached directory recursively (tests aside), a vendored
    module whole, following local module sources from the .tf files."""
    files, pending, seen = set(), list(roots), set()
    while pending:
        directory = pending.pop()
        if directory in seen:
            continue
        seen.add(directory)
        vendored = tree.vendored_at(directory)
        if vendored:
            if vendored.path in seen and vendored.path != directory:
                continue
            seen.add(vendored.path)
            reached = [f"{vendored.path}/{rel}" for rel in vendored.files]
            tf = [p for p in reached if p.endswith(".tf")]
        else:
            reached = [p for p in tree.under(directory) if not EXCLUDED_PARTS & set(p[len(directory):].split("/"))]
            if not reached:
                raise SnapshotError(f"{directory} does not exist at {tree.commit[:12]}")
            tf = [p for p in reached if posixpath.dirname(p) == directory and p.endswith(".tf")]
        files.update(reached)
        for path in tf:
            # A symlinked .tf is read through its target; its sources stay relative to the link's
            # directory, as Terraform reads them.
            for source in re.findall(r'^\s*source\s*=\s*"(\.\.?/[^"]+)"', tree.resolve(path)[0].decode(), re.MULTILINE):
                pending.append(posixpath.normpath(posixpath.join(posixpath.dirname(path), source)))
    return files


def expand_roots(tree, patterns):
    roots = []
    for pattern in patterns:
        if pattern.endswith("/*"):
            base = pattern[:-2]
            rests = [p[len(base) + 1:] for p in tree.under(base)]
            roots += [f"{base}/{d}" for d in sorted({r.split("/")[0] for r in rests if "/" in r})]
        else:
            roots.append(pattern)
    return sorted(set(roots))


def lock_providers(text):
    return dict(re.findall(r'provider "registry\.terraform\.io/([^"]+)" \{\s*version\s*=\s*"([^"]+)"', text))


def check_locks(tree, roots):
    """Every root has a lock covering what it and its modules require, with five platforms."""
    problems = []
    for root in roots:
        lock = f"{root}/.terraform.lock.hcl"
        if not tree.exists(lock):
            problems.append(f"{root} has no provider lock: commit one or run snapshot.py lock-roots")
            continue
        text = tree.read(lock).decode()
        required = set()
        for path in terraform_closure(tree, [root]):
            if path.endswith(".tf"):
                # Two segments: a provider. Module sources are local paths once patched.
                required |= set(re.findall(r'source\s*=\s*"(?:registry\.terraform\.io/)?([a-z0-9-]+/[a-z0-9-]+)"', tree.resolve(path)[0].decode()))
        locked = set(lock_providers(text))
        problems += [f"{root}: lock misses {p}" for p in sorted(required - locked)]
        for block in re.findall(r'provider "[^"]+" \{.*?\n\}', text, re.DOTALL):
            if block.count("h1:") < len(LOCK_PLATFORMS):
                problems.append(f"{root}: {block.splitlines()[0]} has fewer than {len(LOCK_PLATFORMS)} platform hashes")
    return problems


def read_overlays(config, commit):
    """Lock files of config.lockOverlays at the commit: <dir>/<root>/terraform.lock.hcl."""
    base = config["lockOverlays"]
    out = {}
    for path, (_, blob) in git_files(commit).items():
        if path.startswith(base + "/") and path.endswith("/terraform.lock.hcl"):
            root = path[len(base) + 1:-len("/terraform.lock.hcl")]
            out[f"{root}/.terraform.lock.hcl"] = (path, run_git("cat-file", "blob", blob))
    return out


# --- build ------------------------------------------------------------------------------------


def family_inputs_clean(config, commit, allow_dirty):
    """The generators read their rules and code from the working tree: it must be the commit."""
    head = run_git("rev-parse", "HEAD^{commit}").decode().strip()
    paths = [HERE_REL, ".camunda-version"]
    for family in config["families"].values():
        paths += [posixpath.dirname(family["generator"]), posixpath.dirname(family["rules"])]
    dirty = run_git("status", "--porcelain", "--untracked-files=no", "--", *paths).decode().splitlines()
    problems = []
    if head != commit:
        problems.append(f"the working tree is at {head[:12]}, not {commit[:12]}: check out the commit first")
    if dirty:
        problems.append("local changes to the generators or their rules: " + ", ".join(d[3:] for d in dirty))
    if problems and not allow_dirty:
        raise SnapshotError("; ".join(problems))
    return problems


class Collector:
    def __init__(self):
        self.blobs = {}
        self.reasons = []

    def blob(self, data):
        digest = sha256(data)
        self.blobs[digest] = data
        return digest

    def reason(self, text):
        if text not in self.reasons:
            self.reasons.append(text)
        return self.reasons.index(text)


def bundle_entry(collector, family, target, choices, status, name, files, tool_zip, patches):
    """files: path -> (mode, bytes). Reference files go to a shared set, the rest stay per bundle."""
    zipped = zip_bytes(name, files)
    if zipped != tool_zip:
        raise SnapshotError(f"{name}: the generator's zip differs from the snapshot's zip format")
    listing = [[p, f"{m:04o}", collector.blob(d)] for p, (m, d) in sorted(files.items())]
    return {
        "family": family, "target": target, "choices": choices, "status": status,
        "zip": {"sha256": sha256(zipped), "size": len(zipped)},
        "files": [e for e in listing if not e[0].startswith("reference/")],
        "reference": [e for e in listing if e[0].startswith("reference/")],
        "patches": sorted(p for p in patches if f"reference/{p}" in files),
    }


def build_ecs(config, family_id, tree, collector, scratch):
    family = config["families"][family_id]
    ecs = load_module("snapshot_ecs_bundle", REPO / family["generator"])
    contract_bytes = tree.read(family["rules"])
    contract = json.loads(contract_bytes)
    etree = EcsTree(tree)
    target = family["target"]
    axes = list(contract["choices"])
    entries, bundles = {}, {}
    for choices in ecs.combinations(contract):
        reasons = ecs.refusals(contract, choices)
        key = choice_key(axes, choices)
        if reasons:
            entries[key] = {"refused": [collector.reason(r) for r in reasons]}
            continue
        name, files = ecs.render(contract, choices, ref=tree.commit, tree=etree)
        tool_zip = ecs.write_zip(name, files, scratch).read_bytes()
        bundles[name] = bundle_entry(collector, family_id, target["id"], choices, contract["support"]["status"], name,
                                     files, tool_zip, tree.patches)
        entries[key] = {"bundle": name}
    stages = sorted({s for plan in contract["plans"].values() for s in plan})
    providers = {}
    for s in stages:
        lock = f"{ecs.STAGES_REL}/{s}/.terraform.lock.hcl"
        for source, version in lock_providers(tree.read(lock).decode()).items():
            providers.setdefault(source, set()).add(version)
    image_map = ecs.images(contract, etree)
    out = {
        "kind": family["kind"], "title": family["title"],
        "rules": {"schema": contract["schema"], "sha256": collector.blob(contract_bytes), "format": "json"},
        "camunda": {"minor": contract["reference"]["camunda_minor"], "channel": contract["reference"]["channel"],
                    "release": contract["reference"]["release"], "images": image_map},
        "support": contract["support"],
        "choices": {k: {"values": v["values"], "description": v["description"]} for k, v in contract["choices"].items()},
        "selector": {"axes": [], "entries": {choice_key([], {}): {"target": target["id"]}}},
        "targets": {target["id"]: {
            "title": target["title"], "graphReferences": target["graphReferences"], "axes": axes, "entries": entries,
            "providers": {k: sorted(v) for k, v in sorted(providers.items())},
            "thirdParty": tree.provenance([p[len("reference/"):] for b in bundles.values() for p, _, _ in b["reference"]])[0],
        }},
    }
    return out, bundles


def build_kube(config, family_id, tree, collector):
    family = config["families"][family_id]
    kube = load_module("snapshot_kube_bundle", REPO / family["generator"])
    catalog = kube.load_catalog()
    if catalog.sha256 != sha256(tree.read(family["rules"])):
        raise SnapshotError(f"{family['rules']} in the working tree differs from the commit")
    source = KubeSource(tree, kube.BundleError)
    graph_version = catalog.data["graph"]["version"]
    contract_bytes = (json.dumps(kube.contract(catalog), indent=2, sort_keys=True) + "\n").encode()
    data = catalog.data
    choices_spec = {k: {"values": [str(o) for o in v]} for k, v in data["choices"].items()}

    selector_axes = family["selector"]
    selector = {}
    for values in itertools.product(*(choices_spec[a]["values"] for a in selector_axes)):
        current = dict(zip(selector_axes, values))
        try:
            selector[choice_key(selector_axes, current)] = {"target": kube.select_target(catalog, current)["id"]}
        except kube.BundleError as e:
            selector[choice_key(selector_axes, current)] = {"refused": [collector.reason(str(e))]}

    targets, bundles = {}, {}
    for target in data["targets"]:
        if not set(selector_axes) <= set(target["match"]):
            raise SnapshotError(f"target {target['id']} does not match on every selector axis {selector_axes}")
        axes = list(target["match"]) + list(target["options"])
        entries = {}
        for values in itertools.product(*([str(o) for o in target["match"][a]] if a in target["match"] else choices_spec[a]["values"]
                                          for a in axes)):
            current = dict(zip(axes, values))
            key = choice_key(axes, current)
            # Only the resolution of the choices may refuse them. Once they resolve, an error of the
            # reference (chart pin, missing file) is the snapshot's fault and stops the build: it must
            # not reach the docs as a "No bundle" for readers.
            try:
                kube.resolve(catalog, current)
            except kube.BundleError as e:
                entries[key] = {"refused": [collector.reason(str(e))]}
                continue
            try:
                name, files = kube.build_bundle(catalog, current, None, graph_version=graph_version, source=source)
            except kube.BundleError as e:
                raise SnapshotError(f"{target['id']} {current}: the choices resolve, but the bundle fails: {e}") from e
            files = {p: (0o755 if x else 0o644, c) for p, (c, x) in files.items()}
            with tempfile.TemporaryDirectory() as tmp:
                zpath = Path(tmp) / "b.zip"
                kube.write_zip(zpath, name, {p: (c, m == 0o755) for p, (m, c) in files.items()})
                tool_zip = zpath.read_bytes()
            lock = json.loads(files["camunda-bundle.lock.json"][1])
            bundles[name] = bundle_entry(collector, family_id, target["id"], current, lock["support"]["status"], name,
                                         files, tool_zip, tree.patches)
            entries[key] = {"bundle": name}
        roots = target["bundle"]["terraform"]
        providers = {}
        for root in roots:
            for s, v in lock_providers(tree.read(f"{root}/.terraform.lock.hcl").decode()).items():
                providers.setdefault(s, set()).add(v)
        closure = terraform_closure(tree, roots)
        targets[target["id"]] = {
            "title": target["title"], "provider": target["provider"], "graphReferences": [target["graphReference"]],
            "topology": target["topology"], "status": target["status"], "axes": axes, "entries": entries,
            "providers": {k: sorted(v) for k, v in sorted(providers.items())},
            "thirdParty": tree.provenance(closure)[0],
        }
    out = {
        "kind": family["kind"], "title": family["title"],
        "rules": {"schema": data["apiVersion"], "catalogVersion": catalog.version, "catalogSha256": catalog.sha256,
                  "graphVersion": graph_version, "sha256": collector.blob(contract_bytes), "format": "json"},
        "camunda": data["camunda"], "chart": data["chart"], "images": data["images"],
        "choices": choices_spec,
        "selector": {"axes": selector_axes, "entries": selector},
        "targets": targets,
    }
    return out, bundles


def require_bundles(family_id, bundles):
    """A family that offers no bundle at all is a broken build, never a valid snapshot."""
    if not bundles:
        raise SnapshotError(f"{family_id}: no choice set gives a bundle; the snapshot would refuse every reader")


def build(commit_ref="HEAD", tag=None, vendor_cache=None, allow_dirty=False, scratch=None):
    """Returns (name, {relative output path: bytes})."""
    commit = run_git("rev-parse", f"{commit_ref}^{{commit}}").decode().strip()
    config_bytes = run_git("show", f"{commit}:{CONFIG_REL}")
    config = json.loads(config_bytes)
    dirty = family_inputs_clean(config, commit, allow_dirty)
    if tag:
        tagged = run_git("rev-parse", f"{tag}^{{commit}}").decode().strip()
        if tagged != commit:
            raise SnapshotError(f"tag {tag} is {tagged[:12]}, not {commit[:12]}")
    vendored = fetch_vendored(config, vendor_cache or REPO / "debug" / "reference-snapshot" / "vendor-cache")
    tree = ReferenceTree(commit, vendored, read_overlays(config, commit))
    camunda_minor = tree.read(".camunda-version").decode().strip()
    name = f"camunda-reference-{camunda_minor}-{tag or commit[:12]}"
    scratch = Path(scratch or tempfile.mkdtemp(prefix="snapshot-", dir=scratch_root()))
    scratch.mkdir(parents=True, exist_ok=True)

    collector = Collector()
    families, bundles = {}, {}
    for family_id, family in config["families"].items():
        if family["kind"] == "terraform":
            families[family_id], found = build_ecs(config, family_id, tree, collector, scratch)
        else:
            families[family_id], found = build_kube(config, family_id, tree, collector)
        require_bundles(family_id, found)
        overlap = set(found) & set(bundles)
        if overlap:
            raise SnapshotError(f"bundle names collide: {sorted(overlap)}")
        bundles.update(found)

    # The channel and minor every family states must agree with the reference.
    channels = {f["camunda"]["channel"] for f in families.values()}
    minors = {f["camunda"]["minor"] for f in families.values()}
    if minors != {camunda_minor} or len(channels) != 1:
        raise SnapshotError(f".camunda-version is {camunda_minor}; the families state minors {sorted(minors)}, channels {sorted(channels)}")

    # Reference files shared by bundles become sets.
    sets = {}
    for b in bundles.values():
        listing = b.pop("reference")
        set_id = sha256(json.dumps(listing).encode())[:16]
        sets[set_id] = listing
        b["sets"] = [set_id]

    # The tree: what the bundles copy, the families' own files, and every root's closure.
    roots = expand_roots(tree, config["terraformRoots"])
    problems = check_locks(tree, roots)
    if problems:
        raise SnapshotError("; ".join(problems))
    paths = set()
    for listing in sets.values():
        paths |= {p[len("reference/"):] for p, _, _ in listing}
    for family in config["families"].values():
        for inc in family["include"]:
            for p in tree.under(inc):
                if EXCLUDED_PARTS & set(p.split("/")) or any(p == x or p.startswith(x + "/") for x in family["exclude"]):
                    continue
                paths.add(p)
    paths |= terraform_closure(tree, roots)
    paths |= {"LICENSE", ".camunda-version", CONFIG_REL}
    tree_files, symlinks = {}, {}
    for p in sorted(paths):
        content, executable, target = tree.resolve(p)
        tree_files[p] = (0o755 if executable else 0o644, content)
        if target:
            symlinks[p] = target
    for p, (m, d) in tree_files.items():
        collector.blob(d)
    # A bundle's reference file is the tree's file, byte for byte.
    for listing in sets.values():
        for p, _, digest in listing:
            if sha256(tree_files[p[len("reference/"):]][1]) != digest:
                raise SnapshotError(f"{p}: a bundle carries other bytes than the tree")

    reference = {
        "repository": config["repository"], "commit": commit, "tag": tag, "camundaMinor": camunda_minor,
        "channel": channels.pop(), "publishable": bool(tag) and not dirty,
    }
    generator_paths = [f"{HERE_REL}/snapshot.py", f"{HERE_REL}/bundle.mjs", f"{HERE_REL}/bundle-cli.mjs"] + [f["generator"] for f in config["families"].values()]
    record = {
        "schema": RECORD_SCHEMA,
        "name": name,
        "reference": reference,
        "config": {"path": CONFIG_REL, "sha256": sha256(config_bytes)},
        "generators": {p: sha256(tree.read(p)) for p in generator_paths},
        "families": {
            fid: {
                "rules": {"path": config["families"][fid]["rules"], "sha256": sha256(tree.read(config["families"][fid]["rules"]))},
                "bundles": sum(1 for b in bundles.values() if b["family"] == fid),
                "refused": sum(1 for t in f["targets"].values() for e in t["entries"].values() if "refused" in e),
            }
            for fid, f in families.items()
        },
        "vendored": [v.record() for v in vendored],
        "patches": [tree.patches[p] for p in sorted(tree.patches) if p in tree_files],
        "overlays": [{"path": p, "from": o, "sha256": sha256(tree_files[p][1])} for p, o in sorted(tree.overlays.items()) if p in tree_files],
        "dereferencedSymlinks": symlinks,
        "terraformRoots": roots,
        "tree": [[p, f"{m:04o}", sha256(d)] for p, (m, d) in sorted(tree_files.items())],
    }
    if dirty:
        record["dirty"] = dirty
    record_bytes = canonical_json(record)
    manifest = {
        "schema": MANIFEST_SCHEMA,
        "name": name,
        "reference": reference,
        "record": {"path": "snapshot.json", "sha256": sha256(record_bytes)},
        "zip": "store-only; entries <bundle name>/<path>, sorted by path, dated 1980-01-01 00:00, Unix mode in the external attributes",
        "patches": record["patches"],
        "vendored": record["vendored"],
        "reasons": collector.reasons,
        "families": families,
        "bundles": dict(sorted(bundles.items())),
        "sets": dict(sorted(sets.items())),
    }
    manifest_bytes = canonical_json(manifest)
    tree.blobs.close()

    out = {f"{name}/snapshot.json": record_bytes, f"{name}/manifest.json": manifest_bytes}
    for digest, data in sorted(collector.blobs.items()):
        out[f"{name}/blobs/{digest}"] = data
    out[f"{name}.zip"] = zip_bytes(name, {p[len(name) + 1:]: (0o644, d) for p, d in out.items()})
    out[f"{name}-reference.zip"] = zip_bytes(f"{name}-reference", tree_files)
    sums = [f"{sha256(out[p])}  {p}\n" for p in (f"{name}.zip", f"{name}-reference.zip", f"{name}/manifest.json", f"{name}/snapshot.json")]
    out["SHA256SUMS"] = "".join(sums).encode()
    return name, out


def write_out(out_dir, files):
    out_dir = Path(out_dir)
    if out_dir.exists():
        # Replace a previous snapshot, never an unrelated directory (`build .` would wipe the checkout).
        if any(out_dir.iterdir()) and not (out_dir / "SHA256SUMS").is_file():
            raise SnapshotError(f"{out_dir} is not empty and holds no snapshot (no SHA256SUMS): choose another output directory")
        shutil.rmtree(out_dir)
    for path, data in files.items():
        f = out_dir / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        f.chmod(0o644)


# --- consume: the Python twin of bundle.mjs ---------------------------------------------------


def lookup(manifest, family_id, choices):
    """{"bundle": name} or {"refused": [reasons]} for a choice set (only the family's axes are read)."""
    family = manifest["families"].get(family_id)
    if not family:
        return {"refused": [f"unknown family {family_id}"]}
    for axis, spec in family["choices"].items():
        # Compared as JSON, as bundle.mjs does: True is not 1, "1" is not 1.
        if axis in choices and json.dumps(choices[axis]) not in [json.dumps(v) for v in spec["values"]]:
            return {"refused": [f"{axis} = {json.dumps(choices[axis])} is not one of {json.dumps(spec['values'], separators=(',', ':'))}"]}
    selector = family["selector"]
    hit = selector["entries"].get(choice_key(selector["axes"], choices))
    if hit is None:
        return {"refused": [f"missing choice: one of {', '.join(selector['axes'])}"]}
    if "refused" in hit:
        return {"refused": [manifest["reasons"][i] for i in hit["refused"]]}
    target = family["targets"][hit["target"]]
    missing = [a for a in target["axes"] if a not in choices]
    if missing:
        return {"refused": [f"missing choices: {', '.join(missing)}"]}
    hit = target["entries"].get(choice_key(target["axes"], choices))
    if hit is None:
        return {"refused": ["no entry for these choices"]}
    if "refused" in hit:
        return {"refused": [manifest["reasons"][i] for i in hit["refused"]]}
    return {"bundle": hit["bundle"]}


def assemble(manifest, name, read_blob):
    """(zip bytes) of a bundle, every blob and the zip checked against the manifest."""
    b = manifest["bundles"][name]
    listing = b["files"] + [e for s in b["sets"] for e in manifest["sets"][s]]
    files = {}
    for path, mode, digest in listing:
        data = read_blob(digest)
        if sha256(data) != digest:
            raise SnapshotError(f"{name}: blob of {path} does not match its sha256")
        files[path] = (int(mode, 8), data)
    zipped = zip_bytes(name, files)
    if sha256(zipped) != b["zip"]["sha256"] or len(zipped) != b["zip"]["size"]:
        raise SnapshotError(f"{name}: the zip does not match the manifest")
    return zipped


def verify(out_dir):
    out_dir = Path(out_dir)
    problems = []
    sums = (out_dir / "SHA256SUMS").read_text().splitlines()
    for line in sums:
        digest, path = line.split("  ", 1)
        if not (out_dir / path).is_file() or sha256((out_dir / path).read_bytes()) != digest:
            problems.append(f"SHA256SUMS: {path}")
    name = next(p.split("/")[0] for p in (line.split("  ", 1)[1] for line in sums) if p.endswith("/manifest.json"))
    root = out_dir / name
    manifest_bytes = (root / "manifest.json").read_bytes()
    record_bytes = (root / "snapshot.json").read_bytes()
    manifest, record = json.loads(manifest_bytes), json.loads(record_bytes)
    if canonical_json(manifest) != manifest_bytes or canonical_json(record) != record_bytes:
        problems.append("manifest.json or snapshot.json is not in canonical form")
    if manifest["record"]["sha256"] != sha256(record_bytes):
        problems.append("manifest.json names another snapshot.json")
    blobs = {p.name for p in (root / "blobs").iterdir()}
    for digest in sorted(blobs):
        if sha256((root / "blobs" / digest).read_bytes()) != digest:
            problems.append(f"blob {digest} does not match its name")
    named = {d for b in manifest["bundles"].values() for _, _, d in b["files"]}
    named |= {d for s in manifest["sets"].values() for _, _, d in s}
    named |= {d for _, _, d in record["tree"]}
    named |= {f["rules"]["sha256"] for f in manifest["families"].values()}
    problems += [f"blob {d} is missing" for d in sorted(named - blobs)]
    problems += [f"blob {d} is not named anywhere" for d in sorted(blobs - named)]
    for bundle_name in manifest["bundles"]:
        try:
            assemble(manifest, bundle_name, lambda d: (root / "blobs" / d).read_bytes())
        except (SnapshotError, OSError) as e:
            problems.append(str(e))
    # Every entry of every target resolves to an existing bundle or to reasons.
    for fid, family in manifest["families"].items():
        for target in family["targets"].values():
            for key, entry in target["entries"].items():
                if "bundle" in entry and entry["bundle"] not in manifest["bundles"]:
                    problems.append(f"{fid} {key}: unknown bundle {entry['bundle']}")
    # The reference zip holds exactly the tree of the record.
    with zipfile.ZipFile(out_dir / f"{name}-reference.zip") as z:
        listing = [[i.filename.split("/", 1)[1], f"{(i.external_attr >> 16) & 0o777:04o}", sha256(z.read(i))] for i in z.infolist()]
    if listing != record["tree"]:
        problems.append("the reference zip differs from the tree of snapshot.json")
    with zipfile.ZipFile(out_dir / f"{name}.zip") as z:
        for i in z.infolist():
            if (out_dir / i.filename).read_bytes() != z.read(i):
                problems.append(f"{name}.zip: {i.filename} differs from the directory")
    return problems


# --- maintainer: provider locks of the roots that commit none ---------------------------------


def lock_roots(vendor_cache=None):
    commit = run_git("rev-parse", "HEAD^{commit}").decode().strip()
    config = json.loads((REPO / CONFIG_REL).read_text())
    vendored = fetch_vendored(config, vendor_cache or REPO / "debug" / "reference-snapshot" / "vendor-cache")
    tree = ReferenceTree(commit, vendored, {})
    roots = [r for r in expand_roots(tree, config["terraformRoots"]) if not tree.exists(f"{r}/.terraform.lock.hcl")]
    work = Path(tempfile.mkdtemp(prefix="lock-roots-", dir=scratch_root()))
    for root in roots:
        files = terraform_closure(tree, [root])
        for p in files:
            f = work / p
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(tree.resolve(p)[0])
        # providers lock needs the modules installed; init without a backend touches no state.
        for cmd in (["init", "-backend=false", "-input=false"], ["providers", "lock", *(f"-platform={p}" for p in LOCK_PLATFORMS)]):
            print("+ terraform", *cmd, flush=True)
            subprocess.run(["terraform", f"-chdir={work / root}", *cmd], check=True)
        target = REPO / config["lockOverlays"] / root / "terraform.lock.hcl"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(work / root / ".terraform.lock.hcl", target)
        print(target.relative_to(REPO))
    tree.blobs.close()
    shutil.rmtree(work)


def pin_vendor(vendor_cache=None):
    """Maintainer: write the digest of each module's vendored files into config.json (after a bump)."""
    path = REPO / CONFIG_REL
    text = path.read_text()
    config = json.loads(text)
    for module in fetch_vendored(config, vendor_cache or REPO / "debug" / "reference-snapshot" / "vendor-cache", verify_digest=False):
        pattern = re.compile(rf'("commit": "{re.escape(module.pin["commit"])}",\s*"license": "[^"]*",\s*"sha256": ")[^"]*(")')
        text, count = pattern.subn(lambda m, d=module.digest: m.group(1) + d + m.group(2), text)
        if count != 1:
            raise SnapshotError(f"cannot place the digest of {module.pin['source']} {module.pin['version']} in {CONFIG_REL}")
        print(f"{module.pin['source']} {module.pin['version']}: {module.digest} ({len(module.files)} files)")
    path.write_text(text)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("build")
    p.add_argument("out")
    p.add_argument("--commit", default="HEAD")
    p.add_argument("--tag")
    p.add_argument("--vendor-cache")
    p.add_argument("--allow-dirty", action="store_true", help="development only: the manifest is marked not publishable")
    p = sub.add_parser("verify")
    p.add_argument("out")
    p = sub.add_parser("bundle")
    p.add_argument("out")
    p.add_argument("family")
    p.add_argument("choices")
    p.add_argument("zip")
    p = sub.add_parser("lock-roots")
    p.add_argument("--vendor-cache")
    p = sub.add_parser("pin-vendor")
    p.add_argument("--vendor-cache")
    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            with tempfile.TemporaryDirectory(prefix="snapshot-", dir=scratch_root()) as scratch:
                name, files = build(args.commit, args.tag, args.vendor_cache, args.allow_dirty, scratch)
            write_out(args.out, files)
            print(f"{args.out}/{name}")
            return 0
        if args.command == "verify":
            problems = verify(args.out)
            for prob in problems:
                print(f"FAIL {prob}", file=sys.stderr)
            if not problems:
                print("snapshot ok")
            return 1 if problems else 0
        if args.command == "bundle":
            out = Path(args.out)
            name = next(line.split("  ", 1)[1].split("/")[0] for line in (out / "SHA256SUMS").read_text().splitlines()
                        if line.endswith("/manifest.json"))
            manifest = json.loads((out / name / "manifest.json").read_text())
            result = lookup(manifest, args.family, json.loads(Path(args.choices).read_text()))
            if "refused" in result:
                print("No bundle for these choices:", file=sys.stderr)
                for reason in result["refused"]:
                    print(f"- {reason}", file=sys.stderr)
                return 2
            Path(args.zip).write_bytes(assemble(manifest, result["bundle"], lambda d: (out / name / "blobs" / d).read_bytes()))
            print(result["bundle"])
            return 0
        if args.command == "lock-roots":
            lock_roots(args.vendor_cache)
            return 0
        if args.command == "pin-vendor":
            pin_vendor(args.vendor_cache)
            return 0
    except SnapshotError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    sys.exit(main())
