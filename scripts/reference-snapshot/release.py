#!/usr/bin/env python3
"""Release a tagged reference snapshot as GitHub release assets.

  release.py build DIST --tag TAG --commit SHA --expect-bundles N
                        [--expect-zip-sha256 H] [--expect-manifest-sha256 H] [--expect-sums-sha256 H]
                        [--vendor-cache DIR]
      Build the snapshot of TAG twice (different umask, time zone, locale and working directory),
      require the same bytes, verify it in full (snapshot.py verify and bundle-cli.mjs --check-all),
      check the tag, the commit, the bundle count and the expected hashes, then write the release
      assets into DIST:

        <bundle>.zip             one per bundle the docs can reach: the download of a choice set
        docs-manifest.json       what the docs read: choice sets, refusals, status, asset URLs, hashes
        <name>.zip               the full snapshot, for offline use and reproduction
        <name>-reference.zip     the reference tree, plain files
        <name>.release.json      tag, commit, hashes and URLs of the assets above
        SHA256SUMS               every asset above, in `sha256sum -c` format: the attestation subjects

  release.py publish DIST --tag TAG --commit SHA --expect-bundles N --expect-zip-sha256 H
                     --expect-manifest-sha256 H --expect-sums-sha256 H [--publish [--resume]]
      Check DIST against the exact expected tag, commit, count and hashes, then print the `gh`
      commands that create a draft release with those assets. Only with --publish are they run: a
      check that the tag on GitHub is the commit and has no release yet, `gh release create
      --verify-tag --draft --latest=false` with the metadata (--prerelease unless the tag is X.Y.Z),
      the bundles in batches paced under GitHub's content-creation limit, then a check that the
      draft holds exactly the assets of SHA256SUMS.
      With --resume, an incomplete draft of this release is finished instead: its assets must match
      by digest, and only the missing ones are uploaded. Nothing is public until a maintainer
      publishes the draft.

  release.py verify-provenance DIST --tag TAG --commit SHA --expect-bundles N --expect-zip-sha256 H
                               --expect-manifest-sha256 H --expect-sums-sha256 H [--bundle FILE] [--run]
      Check DIST as publish does, then print (with --run: run) `gh attestation verify` for every
      asset, with the signer workflow, source tag and commit the build provenance must name.

A build of the same commit, tag, vendored pins and generators gives the same bytes (README.md), so
the expected hashes can be taken from a rehearsal build and checked at release time.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import snapshot

REPO = snapshot.REPO
RELEASE_SCHEMA = "camunda-reference-snapshot-release/v1"
DOCS_SCHEMA = "camunda-reference-docs-manifest/v1"
DOCS_ASSET = "docs-manifest.json"
SUMS = "SHA256SUMS"
TAG_RE = re.compile(r"^[0-9]+\.[0-9]+[0-9A-Za-z.-]*$")
# A final release is `X.Y.Z`; an alpha or a weekly tag is a pre-release.
FINAL_TAG_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
# Bundle names are `camunda-<minor>-<target>-<8 hex>`; the snapshot's own assets are `camunda-reference-…`.
BUNDLE_RE = re.compile(r"^camunda-(?!reference-)[0-9a-z][0-9a-z.-]*$")
# The release workflow the provenance must come from (README, "Attestation"); test_workflow.py ties the two.
SIGNER_WORKFLOW = ".github/workflows/internal_global_reference_snapshot_release.yml"
PREDICATE_TYPE = "https://slsa.dev/provenance/v1"
OIDC_ISSUER = "https://token.actions.githubusercontent.com"
# Documented limits: "Up to 1000 release assets may be associated with a single release"
# (docs.github.com, About releases); "No more than 1024 subjects can be attested at the same time" (actions/attest).
MAX_RELEASE_ASSETS = 1000
MAX_ATTESTATION_SUBJECTS = 1024
# GitHub's secondary rate limit: "no more than 80 content-generating requests per minute and no more
# than 500 content-generating requests per hour" (docs.github.com, Rate limits for the REST API). Every
# asset upload is one. publish sends a batch a minute and stops before the hourly figure; --resume
# then finishes the draft.
UPLOAD_BATCH = 40
UPLOAD_INTERVAL = 60
HOURLY_BUDGET = 450
PAGE = 100


class ReleaseError(Exception):
    pass


def check_arguments(tag, commit, *digests):
    if not TAG_RE.match(tag):
        raise ReleaseError(f"tag {tag!r} is not a reference tag such as 8.11.0 or 8.11-26w50a")
    if not COMMIT_RE.match(commit):
        raise ReleaseError(f"commit {commit!r} is not a full 40-character sha")
    for digest in digests:
        if digest is not None and not SHA256_RE.match(digest):
            raise ReleaseError(f"{digest!r} is not a sha256")


def rev_parse(ref):
    return snapshot.run_git("rev-parse", f"{ref}^{{commit}}").decode().strip()


def repository_slug(manifest):
    """owner/name of the reference repository the snapshot records (inside the pinned zip)."""
    url = manifest["reference"]["repository"]
    slug = url.removeprefix("https://github.com/")
    if slug == url or not re.match(r"^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$", slug):
        raise ReleaseError(f"the snapshot's repository {url!r} is not a github.com repository")
    return slug


def asset_url(slug, tag, asset):
    return f"https://github.com/{slug}/releases/download/{tag}/{asset}"


def fixed_assets(name):
    """The assets every release has besides its bundles and SHA256SUMS."""
    return {f"{name}.zip", f"{name}-reference.zip", f"{name}.release.json", DOCS_ASSET}


def read_sums(sums_file):
    """The asset -> sha256 map of a release's SHA256SUMS; a malformed line is an error, not a traceback."""
    sums = {}
    for line in sums_file.read_text().splitlines():
        digest, sep, asset = line.partition("  ")
        if not sep or not SHA256_RE.match(digest) or not asset or "/" in asset or asset in sums:
            raise ReleaseError(f"{sums_file}: malformed line {line!r}")
        sums[asset] = digest
    return sums


def is_release_dir(dist):
    """True when dist holds exactly the assets of one release: SHA256SUMS, and what it lists, of one name."""
    entries = {p.name: p for p in dist.iterdir()}
    if SUMS not in entries or not all(p.is_file() and not p.is_symlink() for p in entries.values()):
        return False
    try:
        sums = read_sums(entries[SUMS])
    except (ReleaseError, UnicodeDecodeError):
        return False
    records = [n for n in sums if n.endswith(".release.json")]
    if set(entries) != set(sums) | {SUMS} or len(records) != 1:
        return False
    fixed = fixed_assets(records[0].removesuffix(".release.json"))
    return fixed <= set(sums) and all(BUNDLE_RE.match(n.removesuffix(".zip")) and n.endswith(".zip") for n in set(sums) - fixed)


def check_target(dist):
    """dist may be replaced: it is absent, empty, or a previous release."""
    dist = Path(dist)
    if dist.exists() and (not dist.is_dir() or (any(dist.iterdir()) and not is_release_dir(dist))):
        raise ReleaseError(f"{dist} is not empty and holds no release assets: choose another directory")


# --- what the docs read -----------------------------------------------------------------------


def reachable_bundles(manifest):
    """The bundles a choice set can reach: selector -> target -> entry."""
    found = set()
    for family in manifest["families"].values():
        for hit in family["selector"]["entries"].values():
            if "target" in hit:
                found |= {e["bundle"] for e in family["targets"][hit["target"]]["entries"].values() if "bundle" in e}
    return found


def attestation(slug, tag, commit):
    """What `gh attestation verify` must find in the build provenance of every asset."""
    return {
        "certOidcIssuer": OIDC_ISSUER,
        "predicateType": PREDICATE_TYPE,
        "repository": slug,
        "signerWorkflow": f"{slug}/{SIGNER_WORKFLOW}",
        "sourceDigest": commit,
        "sourceRef": f"refs/tags/{tag}",
        "subjects": SUMS,
    }


def docs_manifest(manifest, manifest_sha256, tag, snapshot_zip):
    """The docs manifest of a release: the snapshot manifest without file lists, with an asset per bundle."""
    slug = repository_slug(manifest)
    name, ref = manifest["name"], manifest["reference"]
    return {
        "schema": DOCS_SCHEMA,
        "name": name,
        "reference": ref,
        "release": {
            "tag": tag,
            "url": f"https://github.com/{slug}/releases/tag/{tag}",
            "checksums": {"name": SUMS, "url": asset_url(slug, tag, SUMS)},
            "snapshot": {"name": f"{name}.zip", "url": asset_url(slug, tag, f"{name}.zip"), **snapshot_zip,
                         "manifestSchema": manifest["schema"], "manifestSha256": manifest_sha256},
            "attestation": attestation(slug, tag, ref["commit"]),
        },
        "reasons": manifest["reasons"],
        "families": manifest["families"],
        "bundles": {
            b: {"family": e["family"], "target": e["target"], "status": e["status"], "choices": e["choices"], "zip": e["zip"],
                "asset": {"name": f"{b}.zip", "url": asset_url(slug, tag, f"{b}.zip")}}
            for b, e in sorted(manifest["bundles"].items())
        },
    }


def check_docs_manifest(manifest, docs, tag):
    """Every bundle is reachable, has a well-formed name and an asset of this tag, and its own choices look it up."""
    bundles = set(manifest["bundles"])
    reachable = reachable_bundles(manifest)
    if reachable != bundles:
        raise ReleaseError(f"bundles the docs cannot reach: {sorted(bundles - reachable)}; entries without a bundle: {sorted(reachable - bundles)}")
    prefix = f"https://github.com/{repository_slug(manifest)}/releases/download/{tag}/"
    for b, entry in docs["bundles"].items():
        if not BUNDLE_RE.match(b):
            raise ReleaseError(f"bundle name {b!r} cannot be a release asset name")
        if entry["asset"] != {"name": f"{b}.zip", "url": f"{prefix}{b}.zip"}:
            raise ReleaseError(f"{b}: asset {entry['asset']} is not {prefix}{b}.zip")
        if snapshot.lookup(docs, entry["family"], entry["choices"]) != {"bundle": b}:
            raise ReleaseError(f"{b}: its own choices do not look it up in {DOCS_ASSET}")


def check_limits(count):
    if count > MAX_RELEASE_ASSETS:
        raise ReleaseError(f"{count} assets: a GitHub release holds at most {MAX_RELEASE_ASSETS}")
    if count - 1 > MAX_ATTESTATION_SUBJECTS:
        raise ReleaseError(f"{count - 1} subjects: one attestation covers at most {MAX_ATTESTATION_SUBJECTS}")


# --- build ------------------------------------------------------------------------------------


def run_build(out, tag, commit, vendor_cache, variant):
    """One `snapshot.py build` in its own process; the variants differ in everything but the inputs."""
    env = {**os.environ, "TZ": "UTC"} if variant == "a" else {**os.environ, "TZ": "Pacific/Kiritimati", "LC_ALL": "C"}
    cwd = REPO
    if variant == "b":
        # Outside the checkout asdf shims find no .tool-versions (exit 126): bring the pins along.
        cwd = Path(out).parent / "cwd-b"
        cwd.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / ".tool-versions", cwd / ".tool-versions")
    cmd = [sys.executable, str(HERE / "snapshot.py"), "build", str(out), "--commit", commit, "--tag", tag]
    if vendor_cache:
        cmd += ["--vendor-cache", str(vendor_cache)]
    old = os.umask(0o022 if variant == "a" else 0o077)
    try:
        r = subprocess.run(cmd, cwd=cwd, env=env, check=False)
    finally:
        os.umask(old)
    if r.returncode != 0:
        raise ReleaseError(f"snapshot.py build ({variant}) failed with exit {r.returncode}")


def tree_bytes(root):
    root = Path(root)
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def node_check_all(out):
    node = shutil.which("node")
    if not node:
        raise ReleaseError("a release needs node: every bundle is assembled by bundle-cli.mjs, as the browser does")
    r = subprocess.run([node, str(HERE / "bundle-cli.mjs"), "--check-all", str(out)], capture_output=True, text=True, check=False)
    if r.returncode != 0:
        raise ReleaseError(f"bundle-cli.mjs --check-all: {(r.stderr or r.stdout).strip()}")
    return r.stdout.strip()


def snapshot_name(out):
    sums = (Path(out) / SUMS).read_text().splitlines()
    return next(line.split("  ", 1)[1].split("/")[0] for line in sums if line.endswith("/manifest.json"))


def check_snapshot(out, tag, commit, expect_bundles, expect_zip=None, expect_manifest=None):
    """Every check a release makes on a built snapshot; returns the facts the release records."""
    out = Path(out)
    problems = snapshot.verify(out)
    if problems:
        raise ReleaseError("snapshot.py verify: " + "; ".join(problems))
    print(node_check_all(out))
    name = snapshot_name(out)
    manifest_bytes = (out / name / "manifest.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    record = json.loads((out / name / "snapshot.json").read_bytes())
    ref = manifest["reference"]
    if ref["tag"] != tag or ref["commit"] != commit:
        raise ReleaseError(f"the snapshot is of {ref['tag']} at {ref['commit']}, not {tag} at {commit}")
    if not ref["publishable"] or record.get("dirty"):
        raise ReleaseError(f"the snapshot is not publishable: {record.get('dirty') or 'no tag'}")
    if name != f"camunda-reference-{ref['camundaMinor']}-{tag}":
        raise ReleaseError(f"unexpected snapshot name {name}")
    bundles = len(manifest["bundles"])
    if bundles != expect_bundles:
        raise ReleaseError(f"the snapshot has {bundles} bundles, expected {expect_bundles}")
    zip_bytes = (out / f"{name}.zip").read_bytes()
    facts = {
        "name": name,
        "bundles": bundles,
        "manifest": manifest,
        "manifestSha256": snapshot.sha256(manifest_bytes),
        "zip": {"sha256": snapshot.sha256(zip_bytes), "size": len(zip_bytes)},
    }
    if expect_manifest and facts["manifestSha256"] != expect_manifest:
        raise ReleaseError(f"manifest.json is {facts['manifestSha256']}, expected {expect_manifest}")
    if expect_zip and facts["zip"]["sha256"] != expect_zip:
        raise ReleaseError(f"{name}.zip is {facts['zip']['sha256']}, expected {expect_zip}")
    return facts


def release_record(manifest, manifest_sha256, tag, snapshot_assets, docs_bytes):
    """<name>.release.json; snapshot_assets maps the two snapshot zips to their sha256 and size."""
    slug = repository_slug(manifest)
    ref = manifest["reference"]
    assets = {**snapshot_assets, DOCS_ASSET: {"sha256": snapshot.sha256(docs_bytes), "size": len(docs_bytes)}}
    return {
        "schema": RELEASE_SCHEMA,
        "name": manifest["name"],
        "repository": f"https://github.com/{slug}",
        "tag": tag,
        "commit": ref["commit"],
        "camundaMinor": ref["camundaMinor"],
        "channel": ref["channel"],
        "bundles": len(manifest["bundles"]),
        "bundleAssets": {"count": len(manifest["bundles"]), "size": sum(b["zip"]["size"] for b in manifest["bundles"].values())},
        "manifestSha256": manifest_sha256,
        "recordSha256": manifest["record"]["sha256"],
        "assets": {a: {**m, "url": asset_url(slug, tag, a)} for a, m in sorted(assets.items())},
        "checksums": {"name": SUMS, "url": asset_url(slug, tag, SUMS)},
        "attestation": attestation(slug, tag, ref["commit"]),
    }


def metadata(manifest, manifest_sha256, tag, snapshot_assets):
    """(docs-manifest.json, <name>.release.json) bytes, derived only from the manifest and the two snapshot zips."""
    name = manifest["name"]
    docs = docs_manifest(manifest, manifest_sha256, tag, snapshot_assets[f"{name}.zip"])
    check_docs_manifest(manifest, docs, tag)
    docs_bytes = snapshot.canonical_json(docs)
    return docs_bytes, snapshot.canonical_json(release_record(manifest, manifest_sha256, tag, snapshot_assets, docs_bytes))


def package(out, dist, tag, facts):
    """Write the release assets into the new directory dist; returns their names in SHA256SUMS order."""
    out, dist = Path(out), Path(dist)
    name, manifest = facts["name"], facts["manifest"]
    check_limits(len(manifest["bundles"]) + len(fixed_assets(name)) + 1)
    dist.mkdir(parents=True)
    sums = {}

    def write(asset, data):
        (dist / asset).write_bytes(data)
        sums[asset] = snapshot.sha256(data)

    snapshot_assets = {}
    for asset in (f"{name}.zip", f"{name}-reference.zip"):
        data = (out / asset).read_bytes()
        write(asset, data)
        snapshot_assets[asset] = {"sha256": sums[asset], "size": len(data)}
    docs_bytes, release_bytes = metadata(manifest, facts["manifestSha256"], tag, snapshot_assets)
    write(DOCS_ASSET, docs_bytes)
    write(f"{name}.release.json", release_bytes)
    blobs = out / name / "blobs"
    for b in sorted(manifest["bundles"]):
        # assemble() checks every blob and the zip against the manifest: the asset is the docs' zip, byte for byte.
        write(f"{b}.zip", snapshot.assemble(manifest, b, lambda d: (blobs / d).read_bytes()))
    (dist / SUMS).write_text("".join(f"{sums[a]}  {a}\n" for a in sorted(sums)))
    return sorted(sums) + [SUMS]


def build_release(dist, tag, commit, expect_bundles, expect_zip=None, expect_manifest=None, expect_sums=None,
                  vendor_cache=None, work=None):
    check_arguments(tag, commit, expect_zip, expect_manifest, expect_sums)
    check_target(dist)
    tagged = rev_parse(tag)
    if tagged != commit:
        raise ReleaseError(f"tag {tag} is {tagged}, not {commit}")
    head = rev_parse("HEAD")
    if head != commit:
        raise ReleaseError(f"the working tree is at {head}, not {commit}: check out the tag first")
    work = Path(work or tempfile.mkdtemp(prefix="release-", dir=snapshot.scratch_root()))
    a, b, staged = work / "a", work / "b", work / "dist"
    keep = False
    try:
        for variant, out in (("a", a), ("b", b)):
            print(f"== build {variant}", flush=True)
            run_build(out, tag, commit, vendor_cache, variant)
        if tree_bytes(a) != tree_bytes(b):
            # Kept for the comparison; every other outcome removes the scratch builds.
            keep = True
            raise ReleaseError(f"two builds of {tag} differ: compare {a} and {b}")
        print("== two builds identical; verify", flush=True)
        facts = check_snapshot(a, tag, commit, expect_bundles, expect_zip, expect_manifest)
        print(f"== package {facts['bundles']} bundles", flush=True)
        assets = package(a, staged, tag, facts)
        facts["sumsSha256"] = snapshot.sha256((staged / SUMS).read_bytes())
        facts["docsSha256"] = snapshot.sha256((staged / DOCS_ASSET).read_bytes())
        if expect_sums and facts["sumsSha256"] != expect_sums:
            raise ReleaseError(f"{SUMS} is {facts['sumsSha256']}, expected {expect_sums}")
        # Only a complete, checked set of assets replaces dist.
        check_target(dist)
        shutil.rmtree(dist, ignore_errors=True)
        shutil.move(str(staged), str(dist))
    finally:
        if not keep:
            shutil.rmtree(work, ignore_errors=True)
    return facts, assets


# --- publish ----------------------------------------------------------------------------------


def check_dist(dist, tag, commit, expect_bundles, expect_zip, expect_manifest, expect_sums):
    """The release record and SHA256SUMS of dist, after checking every asset against the expectations.

    The two metadata files are derived again from the manifest inside the pinned zip and must be
    the same bytes, so every URL, count and hash in them is checked too."""
    dist = Path(dist)
    check_arguments(tag, commit, expect_zip, expect_manifest, expect_sums)
    sums_file = dist / SUMS
    if not sums_file.is_file():
        raise ReleaseError(f"{dist}: no {SUMS}; run release.py build first")
    sums_digest = snapshot.sha256(sums_file.read_bytes())
    if sums_digest != expect_sums:
        raise ReleaseError(f"{SUMS} is {sums_digest}, expected {expect_sums}")
    sums = read_sums(sums_file)
    present = {p.name for p in dist.iterdir()} - {SUMS}
    if present != set(sums):
        raise ReleaseError(f"{dist}: the files {sorted(present - set(sums))} are not in {SUMS}, "
                           f"and {sorted(set(sums) - present)} are missing")
    for asset, digest in sums.items():
        if snapshot.sha256((dist / asset).read_bytes()) != digest:
            raise ReleaseError(f"{asset} does not match {SUMS}")
    records = [a for a in sums if a.endswith(".release.json")]
    if len(records) != 1:
        raise ReleaseError(f"{dist}: expected one .release.json, found {records}")
    name = records[0].removesuffix(".release.json")
    if f"{name}.zip" not in sums:
        raise ReleaseError(f"{dist}: no {name}.zip")
    if sums[f"{name}.zip"] != expect_zip:
        raise ReleaseError(f"{name}.zip is {sums[f'{name}.zip']}, expected {expect_zip}")
    with zipfile.ZipFile(dist / f"{name}.zip") as z:
        manifest_bytes = z.read(f"{name}/manifest.json")
    if snapshot.sha256(manifest_bytes) != expect_manifest:
        raise ReleaseError(f"the manifest in {name}.zip is {snapshot.sha256(manifest_bytes)}, expected {expect_manifest}")
    manifest = json.loads(manifest_bytes)
    ref = manifest["reference"]
    if ref["tag"] != tag or ref["commit"] != commit or not ref["publishable"]:
        raise ReleaseError(f"{dist} holds {ref['tag']} at {ref['commit']}, not a publishable {tag} at {commit}")
    if len(manifest["bundles"]) != expect_bundles:
        raise ReleaseError(f"{name}.zip has {len(manifest['bundles'])} bundles, expected {expect_bundles}")
    expected = fixed_assets(name) | {f"{b}.zip" for b in manifest["bundles"]}
    if set(sums) != expected:
        raise ReleaseError(f"{dist}: {SUMS} lists {sorted(set(sums) - expected)} beyond the release, "
                           f"and misses {sorted(expected - set(sums))}")
    check_limits(len(sums) + 1)
    for b, entry in manifest["bundles"].items():
        size = (dist / f"{b}.zip").stat().st_size
        if sums[f"{b}.zip"] != entry["zip"]["sha256"] or size != entry["zip"]["size"]:
            raise ReleaseError(f"{b}.zip is not the zip the manifest records")
    snapshot_assets = {a: {"sha256": sums[a], "size": (dist / a).stat().st_size} for a in (f"{name}.zip", f"{name}-reference.zip")}
    docs_bytes, release_bytes = metadata(manifest, expect_manifest, tag, snapshot_assets)
    if (dist / DOCS_ASSET).read_bytes() != docs_bytes:
        raise ReleaseError(f"{DOCS_ASSET} is not the docs manifest of {name}.zip")
    if (dist / records[0]).read_bytes() != release_bytes:
        raise ReleaseError(f"{records[0]} is not the release record of {name}.zip")
    return json.loads(release_bytes), sums


def release_notes(release):
    zip_asset, docs = f"{release['name']}.zip", release["assets"][DOCS_ASSET]
    return (
        f"Reference snapshot `{release['name']}`, commit {release['commit']}: {release['bundles']} bundles, "
        f"each a `<bundle>.zip` asset ({release['bundleAssets']['size']} bytes in all).\n\n"
        f"- `{DOCS_ASSET}`: sha256 `{docs['sha256']}`, {docs['size']} bytes. The docs pin it: choice sets, refusals, "
        "support status, and the URL, sha256 and size of every bundle\n"
        f"- `{zip_asset}`: sha256 `{release['assets'][zip_asset]['sha256']}`, {release['assets'][zip_asset]['size']} bytes, "
        "the full snapshot for offline use and reproduction\n"
        f"- `manifest.json`: sha256 `{release['manifestSha256']}`\n\n"
        f"Check a download with `sha256sum -c --ignore-missing {SUMS}`. See scripts/reference-snapshot/README.md, \"Release\".\n"
    )


def gh_json(*args):
    r = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    if r.returncode != 0:
        raise ReleaseError(f"gh {' '.join(args)}: {r.stderr.strip()}")
    return json.loads(r.stdout)


def pages(path):
    """Every item of a paginated list endpoint, page by page."""
    items, page = [], 1
    while True:
        chunk = gh_json("api", f"{path}?per_page={PAGE}&page={page}")
        items += chunk
        if len(chunk) < PAGE:
            return items
        page += 1


def releases_of(slug, tag):
    """The releases of tag, drafts included (they are listed to a token that can push)."""
    return [r for r in pages(f"repos/{slug}/releases") if r["tag_name"] == tag]


def upload_batches(tag, slug, dist, assets):
    return [["gh", "release", "upload", tag, *(str(Path(dist) / a) for a in assets[i:i + UPLOAD_BATCH]), "--repo", slug]
            for i in range(0, len(assets), UPLOAD_BATCH)]


def publish_commands(dist, release, notes_file):
    slug = release["repository"].removeprefix("https://github.com/")
    tag, name = release["tag"], release["name"]
    fixed = sorted(fixed_assets(name)) + [SUMS]
    check = ["gh", "api", f"repos/{slug}/commits/{tag}", "--jq", ".sha"]
    # Never "latest": internal_global_release_stable_branches.yml sets it on the stable releases.
    flags = ["--draft", "--latest=false"] + ([] if FINAL_TAG_RE.match(tag) else ["--prerelease"])
    create = ["gh", "release", "create", tag, *(str(Path(dist) / a) for a in fixed), "--repo", slug, "--verify-tag", *flags,
              "--title", name, "--notes-file", str(notes_file)]
    return check, create


def local_assets(dist, sums):
    """asset -> (sha256, size) of every asset, SHA256SUMS included."""
    dist = Path(dist)
    digests = {**sums, SUMS: snapshot.sha256((dist / SUMS).read_bytes())}
    return {a: (d, (dist / a).stat().st_size) for a, d in digests.items()}


def draft_assets(slug, draft, local):
    """The assets already in the draft; each must be a local asset, fully uploaded, byte for byte."""
    uploaded = {a["name"]: a for a in pages(f"repos/{slug}/releases/{draft['id']}/assets")}
    for asset, got in sorted(uploaded.items()):
        if asset not in local:
            raise ReleaseError(f"the draft of {draft['tag_name']} holds {asset}, which is not an asset of this release")
        digest, size = local[asset]
        if got.get("state", "uploaded") != "uploaded" or got.get("digest") != f"sha256:{digest}" or got.get("size") != size:
            raise ReleaseError(f"the draft's {asset} is {got.get('state')}, {got.get('digest')}, {got.get('size')} bytes: "
                               "not the local asset. Delete that asset from the draft, then run publish --resume")
    return uploaded


def check_draft(slug, tag, release, local):
    """The one draft of tag, of this release, holds exactly the local assets, with their sizes and digests."""
    drafts = [r for r in releases_of(slug, tag) if r.get("draft")]
    if len(drafts) != 1 or drafts[0].get("name") != release["name"]:
        raise ReleaseError(f"expected one draft release {release['name']} of {tag}, found {[r.get('name') for r in drafts]}")
    uploaded = draft_assets(slug, drafts[0], local)
    if set(uploaded) != set(local):
        raise ReleaseError(f"the draft of {tag} misses {sorted(set(local) - set(uploaded))}: run publish --resume")
    return drafts[0]


def publish(dist, tag, commit, expect_bundles, expect_zip, expect_manifest, expect_sums, really=False, resume=False):
    release, sums = check_dist(dist, tag, commit, expect_bundles, expect_zip, expect_manifest, expect_sums)
    slug = release["repository"].removeprefix("https://github.com/")
    local = local_assets(dist, sums)
    fixed = sorted(fixed_assets(release["name"])) + [SUMS]
    with tempfile.TemporaryDirectory(prefix="release-notes-", dir=snapshot.scratch_root()) as tmp:
        notes = Path(tmp) / "notes.md"
        notes.write_text(release_notes(release))
        check, create = publish_commands(dist, release, notes)
        if not really:
            batches = upload_batches(tag, slug, dist, sorted(set(local) - set(fixed)))
            print(f"dry run, nothing sent. {len(local)} assets. With --publish, release.py would run:")
            print("  " + " ".join(check))
            print(f"  gh api repos/{slug}/releases?per_page={PAGE}&page=N   # no release of {tag} yet; "
                  "with --resume, its own draft, whose assets must match")
            print("  " + " ".join(create[:-1] + ["<release notes>"]))
            for cmd in batches:
                print(f"  gh release upload {tag} <{len(cmd) - 6} bundle zips: {Path(cmd[4]).name} .. {Path(cmd[-3]).name}> --repo {slug}")
            print(f"  # one batch every {UPLOAD_INTERVAL} s; the run stops after {HOURLY_BUDGET} uploads, "
                  "then publish --resume finishes the draft an hour later")
            print(f"  gh api repos/{slug}/releases/<draft id>/assets?per_page={PAGE}&page=N   # exactly {SUMS}, sizes and digests")
            print("Release notes:\n" + release_notes(release))
            return release
        r = subprocess.run(check, capture_output=True, text=True, check=False)
        if r.returncode != 0:
            raise ReleaseError(f"{' '.join(check)}: {r.stderr.strip()}")
        if r.stdout.strip() != commit:
            raise ReleaseError(f"tag {tag} on GitHub is {r.stdout.strip()}, not {commit}")
        existing = releases_of(slug, tag)
        sent = 0
        if not existing:
            if subprocess.run(create, check=False).returncode != 0:
                raise ReleaseError(f"gh release create failed: if it left a draft of {tag}, run publish --resume")
            sent = 1 + len(fixed)
            uploaded = set(fixed)
        elif not resume:
            raise ReleaseError(f"{tag} already has a release ({', '.join(str(x['id']) for x in existing)}): review it; "
                               "publish --resume finishes its own incomplete draft")
        elif len(existing) != 1 or not existing[0].get("draft") or existing[0].get("name") != release["name"]:
            raise ReleaseError(f"--resume finishes only the one draft {release['name']} of {tag}; found "
                               f"{[(x['id'], x.get('name'), 'draft' if x.get('draft') else 'published') for x in existing]}")
        else:
            uploaded = set(draft_assets(slug, existing[0], local))
            print(f"resuming draft {existing[0]['id']}: {len(uploaded)} of {len(local)} assets already there, each checked")
        missing = sorted(set(local) - uploaded)
        for i, cmd in enumerate(upload_batches(tag, slug, dist, missing)):
            batch = len(cmd) - 6
            if sent + batch > HOURLY_BUDGET:
                raise ReleaseError(f"paused after {sent} uploads, under GitHub's 500 content-generating requests an hour: "
                                   f"run publish --resume in an hour to upload the {len(missing) - i * UPLOAD_BATCH} assets left")
            if sent:
                time.sleep(UPLOAD_INTERVAL)
            if subprocess.run(cmd, check=False).returncode != 0:
                raise ReleaseError(f"gh release upload failed: the draft of {tag} is incomplete. Run publish --resume "
                                   "(an hour later if GitHub's rate limit stopped it)")
            sent += batch
        draft = check_draft(slug, tag, release, local)
    url = release["assets"][DOCS_ASSET]["url"]
    print(f"Draft release {tag} ({draft['id']}) holds the {len(local)} assets. Review it, publish it, then pin {url}")
    return release


def provenance_commands(dist, release, sums, bundle=None):
    att = release["attestation"]
    extra = ["--bundle", str(bundle)] if bundle else []
    return [["gh", "attestation", "verify", str(Path(dist) / a), "--repo", att["repository"],
             "--signer-workflow", att["signerWorkflow"], "--source-ref", att["sourceRef"], "--source-digest", att["sourceDigest"],
             "--predicate-type", att["predicateType"], "--cert-oidc-issuer", att["certOidcIssuer"], "--deny-self-hosted-runners", *extra]
            for a in sorted(sums)]


def verify_provenance(dist, tag, commit, expect_bundles, expect_zip, expect_manifest, expect_sums, bundle=None, really=False):
    release, sums = check_dist(dist, tag, commit, expect_bundles, expect_zip, expect_manifest, expect_sums)
    commands = provenance_commands(dist, release, sums, bundle)
    if not really:
        print(f"{len(commands)} assets, the subjects of {SUMS}; with --run, release.py would run for each:")
        print("  " + " ".join(commands[0]))
        return commands
    for cmd in commands:
        r = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if r.returncode != 0:
            raise ReleaseError(f"{Path(cmd[3]).name}: no valid build provenance: {(r.stderr or r.stdout).strip()}")
    print(f"{len(commands)} assets carry build provenance of {release['attestation']['signerWorkflow']} at {tag} ({commit})")
    return commands


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("build", "publish", "verify-provenance"):
        checked = command != "build"
        p = sub.add_parser(command)
        p.add_argument("dist")
        p.add_argument("--tag", required=True)
        p.add_argument("--commit", required=True, help="the full sha the tag must point to")
        p.add_argument("--expect-bundles", type=int, required=True)
        p.add_argument("--expect-zip-sha256", required=checked)
        p.add_argument("--expect-manifest-sha256", required=checked)
        p.add_argument("--expect-sums-sha256", required=checked, help=f"sha256 of {SUMS}, which pins every asset")
        if command == "build":
            p.add_argument("--vendor-cache")
        elif command == "publish":
            p.add_argument("--publish", action="store_true", help="create the draft release; without it, print the commands only")
            p.add_argument("--resume", action="store_true", help="finish this release's own incomplete draft of the tag")
        else:
            p.add_argument("--bundle", help="an attestation bundle (gh attestation download) to verify against offline")
            p.add_argument("--run", action="store_true", help="run gh attestation verify; without it, print the command only")
    args = parser.parse_args(argv)
    expectations = (args.expect_bundles, args.expect_zip_sha256, args.expect_manifest_sha256, args.expect_sums_sha256)
    try:
        if args.command == "build":
            facts, assets = build_release(args.dist, args.tag, args.commit, *expectations, vendor_cache=args.vendor_cache)
            print(f"{facts['name']}: {facts['bundles']} bundles, {len(assets)} assets in {args.dist}")
            print(f"  zip sha256        {facts['zip']['sha256']} ({facts['zip']['size']} bytes)")
            print(f"  manifest sha256   {facts['manifestSha256']}")
            print(f"  {DOCS_ASSET} sha256 {facts['docsSha256']}")
            print(f"  {SUMS} sha256   {facts['sumsSha256']}")
            return 0
        if args.command == "publish":
            publish(args.dist, args.tag, args.commit, *expectations, args.publish, args.resume)
        else:
            verify_provenance(args.dist, args.tag, args.commit, *expectations, args.bundle, args.run)
        return 0
    except (ReleaseError, snapshot.SnapshotError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
