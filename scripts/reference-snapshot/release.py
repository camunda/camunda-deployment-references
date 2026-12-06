#!/usr/bin/env python3
"""Release a tagged reference snapshot as GitHub release assets.

  release.py build DIST --tag TAG --commit SHA --expect-bundles N
                        [--expect-zip-sha256 H] [--expect-manifest-sha256 H] [--vendor-cache DIR]
      Build the snapshot of TAG twice (different umask, time zone, locale and working directory),
      require the same bytes, verify it in full (snapshot.py verify and bundle-cli.mjs --check-all),
      check the tag, the commit, the bundle count and the expected hashes, then write the release
      assets into DIST:

        <name>.zip               the snapshot the docs pin
        <name>-reference.zip     the reference tree, plain files
        <name>.release.json      tag, commit, hashes and the asset URL the docs pin
        SHA256SUMS               the three above, in `sha256sum -c` format

  release.py publish DIST --tag TAG --commit SHA --expect-zip-sha256 H --expect-manifest-sha256 H
                     [--publish]
      Check DIST against the exact expected tag, commit and hashes, then print the `gh` commands
      that create a draft release with those assets. Only with --publish are they run: first a
      check that the tag on GitHub is the commit, then `gh release create --verify-tag --draft`.
      Nothing is published until a maintainer publishes the draft.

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
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import snapshot  # noqa: E402

REPO = snapshot.REPO
RELEASE_SCHEMA = "camunda-reference-snapshot-release/v1"
TAG_RE = re.compile(r"^[0-9]+\.[0-9]+[0-9A-Za-z.-]*$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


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


def repository_slug():
    url = json.loads((REPO / snapshot.CONFIG_REL).read_text())["repository"]
    return url.removeprefix("https://github.com/").removesuffix(".git")


def asset_url(slug, tag, asset):
    return f"https://github.com/{slug}/releases/download/{tag}/{asset}"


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
    """True when dist holds exactly the assets of one release: one .release.json, its two zips, SHA256SUMS."""
    entries = {p.name: p for p in dist.iterdir()}
    if "SHA256SUMS" not in entries or not all(p.is_file() and not p.is_symlink() for p in entries.values()):
        return False
    records = [n for n in entries if n.endswith(".release.json")]
    if len(records) != 1:
        return False
    name = records[0].removesuffix(".release.json")
    return set(entries) == {f"{name}.zip", f"{name}-reference.zip", records[0], "SHA256SUMS"}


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
    sums = (Path(out) / "SHA256SUMS").read_text().splitlines()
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
        "manifestSha256": snapshot.sha256(manifest_bytes),
        "recordSha256": manifest["record"]["sha256"],
        "camundaMinor": ref["camundaMinor"],
        "channel": ref["channel"],
        "zip": {"sha256": snapshot.sha256(zip_bytes), "size": len(zip_bytes)},
    }
    if expect_manifest and facts["manifestSha256"] != expect_manifest:
        raise ReleaseError(f"manifest.json is {facts['manifestSha256']}, expected {expect_manifest}")
    if expect_zip and facts["zip"]["sha256"] != expect_zip:
        raise ReleaseError(f"{name}.zip is {facts['zip']['sha256']}, expected {expect_zip}")
    return facts


def package(out, dist, tag, commit, facts):
    """Write the release assets into dist; returns their names in SHA256SUMS order."""
    out, dist = Path(out), Path(dist)
    name = facts["name"]
    slug = repository_slug()
    assets = {f"{name}.zip": (out / f"{name}.zip").read_bytes(), f"{name}-reference.zip": (out / f"{name}-reference.zip").read_bytes()}
    release = {
        "schema": RELEASE_SCHEMA,
        "name": name,
        "repository": f"https://github.com/{slug}",
        "tag": tag,
        "commit": commit,
        "camundaMinor": facts["camundaMinor"],
        "channel": facts["channel"],
        "bundles": facts["bundles"],
        "manifestSha256": facts["manifestSha256"],
        "recordSha256": facts["recordSha256"],
        "assets": {a: {"sha256": snapshot.sha256(d), "size": len(d), "url": asset_url(slug, tag, a)} for a, d in sorted(assets.items())},
    }
    assets[f"{name}.release.json"] = snapshot.canonical_json(release)
    if dist.exists():
        if any(dist.iterdir()) and not is_release_dir(dist):
            raise ReleaseError(f"{dist} is not empty and holds no release assets: choose another directory")
        shutil.rmtree(dist)
    dist.mkdir(parents=True)
    for asset, data in sorted(assets.items()):
        (dist / asset).write_bytes(data)
    (dist / "SHA256SUMS").write_text("".join(f"{snapshot.sha256(d)}  {a}\n" for a, d in sorted(assets.items())))
    return sorted(assets) + ["SHA256SUMS"]


def build_release(dist, tag, commit, expect_bundles, expect_zip=None, expect_manifest=None, vendor_cache=None, work=None):
    check_arguments(tag, commit, expect_zip, expect_manifest)
    tagged = rev_parse(tag)
    if tagged != commit:
        raise ReleaseError(f"tag {tag} is {tagged}, not {commit}")
    head = rev_parse("HEAD")
    if head != commit:
        raise ReleaseError(f"the working tree is at {head}, not {commit}: check out the tag first")
    work = Path(work or tempfile.mkdtemp(prefix="release-", dir=snapshot.scratch_root()))
    a, b = work / "a", work / "b"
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
        assets = package(a, dist, tag, commit, facts)
    finally:
        if not keep:
            shutil.rmtree(work, ignore_errors=True)
    return facts, assets


# --- publish ----------------------------------------------------------------------------------


def check_dist(dist, tag, commit, expect_zip, expect_manifest):
    """The release record of dist, after checking every asset against SHA256SUMS and the expectations."""
    dist = Path(dist)
    check_arguments(tag, commit, expect_zip, expect_manifest)
    sums_file = dist / "SHA256SUMS"
    if not sums_file.is_file():
        raise ReleaseError(f"{dist}: no SHA256SUMS; run release.py build first")
    sums = read_sums(sums_file)
    present = {p.name for p in dist.iterdir()} - {"SHA256SUMS"}
    if present != set(sums):
        raise ReleaseError(f"{dist}: the files {sorted(present)} are not the assets of SHA256SUMS {sorted(sums)}")
    for asset, digest in sums.items():
        if snapshot.sha256((dist / asset).read_bytes()) != digest:
            raise ReleaseError(f"{asset} does not match SHA256SUMS")
    records = [a for a in sums if a.endswith(".release.json")]
    if len(records) != 1:
        raise ReleaseError(f"{dist}: expected one .release.json, found {records}")
    release = json.loads((dist / records[0]).read_bytes())
    name = release["name"]
    if release.get("schema") != RELEASE_SCHEMA or set(sums) != {f"{name}.zip", f"{name}-reference.zip", f"{name}.release.json"}:
        raise ReleaseError(f"{dist}: not the assets of a release of {name}")
    if release["tag"] != tag or release["commit"] != commit:
        raise ReleaseError(f"{dist} holds {release['tag']} at {release['commit']}, not {tag} at {commit}")
    zip_digest = sums[f"{name}.zip"]
    if zip_digest != expect_zip or release["assets"][f"{name}.zip"]["sha256"] != expect_zip:
        raise ReleaseError(f"{name}.zip is {zip_digest}, expected {expect_zip}")
    with zipfile.ZipFile(dist / f"{name}.zip") as z:
        manifest_digest = snapshot.sha256(z.read(f"{name}/manifest.json"))
    if manifest_digest != expect_manifest or release["manifestSha256"] != expect_manifest:
        raise ReleaseError(f"the manifest in {name}.zip is {manifest_digest}, expected {expect_manifest}")
    return release


def release_notes(release):
    zip_asset = f"{release['name']}.zip"
    return (
        f"Reference snapshot `{release['name']}`: {release['bundles']} bundles, commit {release['commit']}.\n\n"
        f"- `{zip_asset}`: sha256 `{release['assets'][zip_asset]['sha256']}`, {release['assets'][zip_asset]['size']} bytes\n"
        f"- `manifest.json`: sha256 `{release['manifestSha256']}`\n\n"
        "Check a download with `sha256sum -c SHA256SUMS`. See scripts/reference-snapshot/README.md, \"Release\".\n"
    )


def publish_commands(dist, release, notes_file):
    slug = release["repository"].removeprefix("https://github.com/")
    tag = release["tag"]
    assets = [str(Path(dist) / a) for a in sorted(release["assets"]) + [f"{release['name']}.release.json", "SHA256SUMS"]]
    check = ["gh", "api", f"repos/{slug}/commits/{tag}", "--jq", ".sha"]
    create = ["gh", "release", "create", tag, *assets, "--repo", slug, "--verify-tag", "--draft",
              "--title", release["name"], "--notes-file", str(notes_file)]
    return check, create


def publish(dist, tag, commit, expect_zip, expect_manifest, really=False):
    release = check_dist(dist, tag, commit, expect_zip, expect_manifest)
    with tempfile.TemporaryDirectory(prefix="release-notes-", dir=snapshot.scratch_root()) as tmp:
        notes = Path(tmp) / "notes.md"
        notes.write_text(release_notes(release))
        check, create = publish_commands(dist, release, notes)
        if not really:
            print("dry run, nothing sent. With --publish, release.py would run:")
            for cmd in (check, create[:-1] + ["<release notes>"]):
                print("  " + " ".join(cmd))
            print("Release notes:\n" + release_notes(release))
            return release
        r = subprocess.run(check, capture_output=True, text=True, check=False)
        if r.returncode != 0:
            raise ReleaseError(f"{' '.join(check)}: {r.stderr.strip()}")
        if r.stdout.strip() != commit:
            raise ReleaseError(f"tag {tag} on GitHub is {r.stdout.strip()}, not {commit}")
        r = subprocess.run(create, check=False)
        if r.returncode != 0:
            raise ReleaseError(f"gh release create failed with exit {r.returncode}")
    url = release["assets"][f"{release['name']}.zip"]["url"]
    print(f"Draft release {tag} created. Review it, publish it, then pin {url}")
    return release


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("build", "publish"):
        p = sub.add_parser(command)
        p.add_argument("dist")
        p.add_argument("--tag", required=True)
        p.add_argument("--commit", required=True, help="the full sha the tag must point to")
        p.add_argument("--expect-zip-sha256", required=command == "publish")
        p.add_argument("--expect-manifest-sha256", required=command == "publish")
        if command == "build":
            p.add_argument("--expect-bundles", type=int, required=True)
            p.add_argument("--vendor-cache")
        else:
            p.add_argument("--publish", action="store_true", help="create the draft release; without it, print the commands only")
    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            facts, assets = build_release(args.dist, args.tag, args.commit, args.expect_bundles, args.expect_zip_sha256,
                                          args.expect_manifest_sha256, args.vendor_cache)
            print(f"{facts['name']}: {facts['bundles']} bundles")
            print(f"  zip sha256       {facts['zip']['sha256']} ({facts['zip']['size']} bytes)")
            print(f"  manifest sha256  {facts['manifestSha256']}")
            for asset in assets:
                print(f"  {Path(args.dist) / asset}")
            return 0
        publish(args.dist, args.tag, args.commit, args.expect_zip_sha256, args.expect_manifest_sha256, args.publish)
        return 0
    except (ReleaseError, snapshot.SnapshotError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
