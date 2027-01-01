"""Unit tests of release.py: local fixtures and a stub `gh` only, no build, no network, no GitHub.

A fixture snapshot stands in for `snapshot.py build`; it is small but complete, so snapshot.py
verify and bundle-cli.mjs --check-all run on it for real. The stub `gh` keeps the draft releases it
is asked to create in a state file and answers the release API from it.
"""

import contextlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import release
import snapshot

TAG = "8.11.0"
COMMIT = "a" * 40
OTHER = "b" * 40
NAME = f"camunda-reference-8.11-{TAG}"
REASONS = ["Amazon EC2 is not Kubernetes.", "No such size."]


def bundle_name(i):
    return f"camunda-8.11-eks-single-region-{i:08x}"


def fixture_snapshot(out, tag=TAG, commit=COMMIT, publishable=True, extra=b"", bundles=2):
    """Write a valid snapshot of tag at commit with `bundles` bundles and two refusals, as snapshot.py build would."""
    name = f"camunda-reference-8.11-{tag}"
    rules = snapshot.canonical_json({"schema": "fixture/v1", "graphVersion": 2})
    tf = b"terraform {}\n"
    blobs = {snapshot.sha256(d): d for d in (rules, tf)}
    sizes = [f"s{i}" for i in range(bundles)]
    entries, manifest_bundles = {'["eks","sx"]': {"refused": [1]}}, {}
    for i, size in enumerate(sizes):
        b = bundle_name(i)
        readme = f"# bundle {i}\n".encode() + extra
        blobs[snapshot.sha256(readme)] = readme
        zipped = snapshot.zip_bytes(b, {"README.md": (0o644, readme), "reference/main.tf": (0o644, tf)})
        entries[snapshot.choice_key(["platform", "size"], {"platform": "eks", "size": size})] = {"bundle": b}
        manifest_bundles[b] = {"family": "f", "target": "t", "choices": {"platform": "eks", "size": size}, "status": "product",
                               "files": [["README.md", "0644", snapshot.sha256(readme)]], "sets": ["s"], "patches": [],
                               "zip": {"sha256": snapshot.sha256(zipped), "size": len(zipped)}}
    tree = {"main.tf": (0o644, tf)}
    reference = {"repository": "https://github.com/camunda/camunda-deployment-references", "commit": commit, "tag": tag,
                 "camundaMinor": "8.11", "channel": "next", "publishable": publishable}
    record = snapshot.canonical_json({"schema": snapshot.RECORD_SCHEMA, "name": name, "reference": reference,
                                      "tree": [[p, f"{m:04o}", snapshot.sha256(d)] for p, (m, d) in tree.items()]})
    manifest = snapshot.canonical_json({
        "schema": snapshot.MANIFEST_SCHEMA, "name": name, "reference": reference,
        "record": {"path": "snapshot.json", "sha256": snapshot.sha256(record)}, "reasons": REASONS,
        "families": {"f": {"rules": {"sha256": snapshot.sha256(rules), "graphVersion": 2},
                           "choices": {"platform": {"values": ["eks", "ec2"]}, "size": {"values": [*sizes, "sx"]}},
                           "selector": {"axes": ["platform"], "entries": {'["eks"]': {"target": "t"}, '["ec2"]': {"refused": [0]}}},
                           "targets": {"t": {"axes": ["platform", "size"], "graphReferences": ["eks-single-region"],
                                             "status": "product", "entries": entries}}}},
        "bundles": manifest_bundles,
        "sets": {"s": [["reference/main.tf", "0644", snapshot.sha256(tf)]]},
    })
    files = {f"{name}/snapshot.json": record, f"{name}/manifest.json": manifest}
    for digest, data in blobs.items():
        files[f"{name}/blobs/{digest}"] = data
    files[f"{name}.zip"] = snapshot.zip_bytes(name, {p[len(name) + 1:]: (0o644, d) for p, d in files.items()})
    files[f"{name}-reference.zip"] = snapshot.zip_bytes(f"{name}-reference", tree)
    files["SHA256SUMS"] = "".join(f"{snapshot.sha256(files[p])}  {p}\n" for p in (
        f"{name}.zip", f"{name}-reference.zip", f"{name}/manifest.json", f"{name}/snapshot.json")).encode()
    snapshot.write_out(out, files)
    return name, snapshot.sha256(files[f"{name}.zip"]), snapshot.sha256(manifest)


# A stub gh: logs its arguments, answers the commit check, and keeps releases and their assets in $GH_STUB_STATE.
GH_STUB = r'''
import hashlib, json, os, re, sys
from pathlib import Path
args = sys.argv[1:]
with open(os.environ["GH_STUB_LOG"], "a") as log:
    log.write(" ".join(args) + "\n")
state_file = Path(os.environ["GH_STUB_STATE"])
state = json.loads(state_file.read_text()) if state_file.exists() else {"releases": []}
def save():
    state_file.write_text(json.dumps(state))
def page(items, query):
    q = dict(kv.split("=") for kv in query.split("&"))
    n, p = int(q["per_page"]), int(q["page"])
    return items[(p - 1) * n:p * n]
def asset(path):
    data = Path(path).read_bytes()
    corrupt = os.environ.get("GH_STUB_CORRUPT") == Path(path).name
    return {"name": Path(path).name, "size": len(data), "digest": "sha256:" + hashlib.sha256(data + (b"x" if corrupt else b"")).hexdigest()}
def files(rest):
    return [a for a in rest[:rest.index("--repo")]]
if args[0] == "api":
    path, _, query = args[1].partition("?")
    if "/commits/" in path:
        print(os.environ["GH_STUB_SHA"])
    elif m := re.fullmatch(r"repos/[^/]+/[^/]+/releases/(\d+)/assets", path):
        rel = next(r for r in state["releases"] if r["id"] == int(m.group(1)))
        print(json.dumps(page(rel["assets"], query)))
    elif path.endswith("/releases"):
        print(json.dumps(page([{k: r[k] for k in ("id", "tag_name", "draft", "name") if k in r} for r in state["releases"]], query)))
    sys.exit(0)
if args[:2] == ["release", "create"]:
    state["releases"].append({"id": 100 + len(state["releases"]), "tag_name": args[2], "draft": "--draft" in args,
                              "name": args[args.index("--title") + 1], "assets": [asset(f) for f in files(args[3:])]})
    save()
elif args[:2] == ["release", "upload"]:
    # A rate limit: the upload fails once the release holds GH_STUB_FAIL_AFTER assets.
    if os.environ.get("GH_STUB_FAIL_AFTER") and sum(1 for r in state["releases"] for _ in r["assets"]) >= int(os.environ["GH_STUB_FAIL_AFTER"]):
        print("HTTP 403: You have exceeded a secondary rate limit", file=sys.stderr)
        sys.exit(1)
    rel = next(r for r in state["releases"] if r["tag_name"] == args[2])
    rel["assets"] += [asset(f) for f in files(args[3:]) if Path(f).name != os.environ.get("GH_STUB_DROP")]
    save()
elif args[:2] == ["attestation", "verify"]:
    sys.exit(1 if os.environ.get("GH_STUB_NO_ATTESTATION") else 0)
'''


class ReleaseTestCase(unittest.TestCase):
    bundles = 2

    def setUp(self):
        if not shutil.which("node"):
            self.skipTest("node not installed")
        self.tmp = Path(tempfile.mkdtemp(prefix="test-release-", dir=snapshot.scratch_root()))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.dist = self.tmp / "dist"
        self.refs = {TAG: COMMIT, "HEAD": COMMIT}
        self.builds = []
        patches = [mock.patch.object(release, "rev_parse", lambda ref: self.refs[ref]),
                   mock.patch.object(release, "run_build", self.fake_build)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        _, self.zip_sha, self.manifest_sha = fixture_snapshot(self.tmp / "probe", bundles=self.bundles)
        self.build_kwargs = {}

    def fake_build(self, out, tag, commit, vendor_cache, variant):
        self.builds.append(variant)
        fixture_snapshot(out, **{"tag": tag, "commit": commit, "bundles": self.bundles, **self.build_kwargs.get(variant, {})})

    def build(self, **kwargs):
        args = {"expect_bundles": self.bundles, "work": self.tmp / "work", **kwargs}
        with contextlib.redirect_stdout(io.StringIO()):
            return release.build_release(self.dist, TAG, COMMIT, **args)

    def expectations(self, **kwargs):
        return {"tag": TAG, "commit": COMMIT, "expect_bundles": self.bundles, "expect_zip": self.zip_sha,
                "expect_manifest": self.manifest_sha, "expect_sums": self.sums_sha, **kwargs}

    @property
    def sums_sha(self):
        return snapshot.sha256((self.dist / "SHA256SUMS").read_bytes())


class BuildTest(ReleaseTestCase):
    def test_writes_the_assets_and_their_checksums(self):
        facts, assets = self.build(expect_zip=self.zip_sha, expect_manifest=self.manifest_sha)
        bundles = [f"{bundle_name(i)}.zip" for i in range(2)]
        self.assertEqual(self.builds, ["a", "b"])
        self.assertEqual(assets, sorted([*bundles, f"{NAME}-reference.zip", f"{NAME}.release.json", f"{NAME}.zip",
                                         "docs-manifest.json"]) + ["SHA256SUMS"])
        self.assertEqual(sorted(p.name for p in self.dist.iterdir()), sorted(assets))
        sums = release.read_sums(self.dist / "SHA256SUMS")
        self.assertEqual(set(sums), set(assets) - {"SHA256SUMS"}, "SHA256SUMS covers every asset, the metadata included")
        for asset, digest in sums.items():
            self.assertEqual(snapshot.sha256((self.dist / asset).read_bytes()), digest)
        record = json.loads((self.dist / f"{NAME}.release.json").read_text())
        self.assertEqual((record["tag"], record["commit"], record["bundles"]), (TAG, COMMIT, 2))
        self.assertEqual(record["manifestSha256"], self.manifest_sha)
        self.assertEqual(record["assets"][f"{NAME}.zip"]["sha256"], self.zip_sha)
        self.assertEqual(record["assets"]["docs-manifest.json"]["sha256"], sums["docs-manifest.json"])
        self.assertEqual(record["assets"][f"{NAME}.zip"]["url"],
                         f"https://github.com/camunda/camunda-deployment-references/releases/download/{TAG}/{NAME}.zip")
        self.assertEqual((facts["zip"]["sha256"], facts["sumsSha256"]), (self.zip_sha, self.sums_sha))
        self.assertFalse((self.tmp / "work").exists(), "the scratch builds are removed")

    def test_bundle_assets_are_the_zips_the_manifest_records(self):
        self.build()
        with release.zipfile.ZipFile(self.dist / f"{NAME}.zip") as z:
            manifest = json.loads(z.read(f"{NAME}/manifest.json"))
        for b, entry in manifest["bundles"].items():
            data = (self.dist / f"{b}.zip").read_bytes()
            self.assertEqual((snapshot.sha256(data), len(data)), (entry["zip"]["sha256"], entry["zip"]["size"]))

    def test_docs_manifest_contract(self):
        self.build()
        docs = json.loads((self.dist / "docs-manifest.json").read_text())
        prefix = f"https://github.com/camunda/camunda-deployment-references/releases/download/{TAG}/"
        self.assertEqual(docs["schema"], "camunda-reference-docs-manifest/v1")
        self.assertEqual((docs["reference"]["tag"], docs["reference"]["commit"], docs["release"]["tag"]), (TAG, COMMIT, TAG))
        self.assertEqual(docs["reasons"], REASONS)
        self.assertEqual(docs["families"]["f"]["rules"]["graphVersion"], 2)
        self.assertEqual(docs["release"]["snapshot"]["url"], f"{prefix}{NAME}.zip")
        self.assertEqual(docs["release"]["snapshot"]["manifestSha256"], self.manifest_sha)
        self.assertEqual(docs["release"]["attestation"], {
            "certOidcIssuer": "https://token.actions.githubusercontent.com",
            "predicateType": "https://slsa.dev/provenance/v1",
            "repository": "camunda/camunda-deployment-references",
            "signerWorkflow": "camunda/camunda-deployment-references/.github/workflows/internal_global_reference_snapshot_release.yml",
            "sourceDigest": COMMIT, "sourceRef": f"refs/tags/{TAG}", "subjects": "SHA256SUMS"})
        b = docs["bundles"][bundle_name(1)]
        self.assertEqual(b["asset"], {"name": f"{bundle_name(1)}.zip", "url": f"{prefix}{bundle_name(1)}.zip"})
        self.assertEqual(set(b), {"family", "target", "status", "choices", "zip", "asset"}, "no file lists")
        self.assertNotIn("sets", docs)
        self.assertNotIn("latest", (self.dist / "docs-manifest.json").read_text())
        self.assertEqual(snapshot.lookup(docs, "f", {"platform": "ec2"}), {"refused": [REASONS[0]]})
        self.assertEqual(snapshot.lookup(docs, "f", {"platform": "eks", "size": "sx"}), {"refused": [REASONS[1]]})

    def test_bundle_mjs_resolves_a_download_from_the_docs_manifest(self):
        self.build()
        docs_sha = snapshot.sha256((self.dist / "docs-manifest.json").read_bytes())
        script = (
            f'import {{ readFile }} from "node:fs/promises";\n'
            f'import {{ loadDocsManifest, download }} from {json.dumps((HERE / "bundle.mjs").as_uri())};\n'
            f'const docs = await loadDocsManifest(await readFile({json.dumps(str(self.dist / "docs-manifest.json"))}), "{docs_sha}");\n'
            'console.log(JSON.stringify([download(docs, "f", { platform: "eks", size: "s1", other: 1 }),'
            ' download(docs, "f", { platform: "ec2" })]));\n'
        )
        r = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True)
        hit, refused = json.loads(r.stdout)
        entry = json.loads((self.dist / "docs-manifest.json").read_text())["bundles"][bundle_name(1)]
        self.assertEqual(hit, {"name": bundle_name(1), "url": entry["asset"]["url"], "sha256": entry["zip"]["sha256"],
                               "size": entry["zip"]["size"], "status": "product"})
        self.assertEqual(refused, {"refused": [REASONS[0]]})

    def test_same_inputs_give_the_same_assets(self):
        self.build()
        first = release.tree_bytes(self.dist)
        self.build()
        self.assertEqual(release.tree_bytes(self.dist), first)

    def test_two_different_builds_stop_the_release(self):
        self.build_kwargs = {"b": {"extra": b"drift"}}
        with self.assertRaisesRegex(release.ReleaseError, "two builds of 8.11.0 differ"):
            self.build()
        self.assertFalse(self.dist.exists())
        self.assertTrue((self.tmp / "work" / "b").exists(), "the differing builds are kept for comparison")

    def test_tag_on_another_commit_is_refused(self):
        self.refs[TAG] = OTHER
        with self.assertRaisesRegex(release.ReleaseError, f"tag {TAG} is {OTHER}"):
            self.build()
        self.assertEqual(self.builds, [])

    def test_working_tree_on_another_commit_is_refused(self):
        self.refs["HEAD"] = OTHER
        with self.assertRaisesRegex(release.ReleaseError, "check out the tag first"):
            self.build()

    def test_arguments_must_be_exact(self):
        for tag, commit, digest in (("main", COMMIT, None), (TAG, COMMIT[:12], None), (TAG, COMMIT, "abc")):
            with self.assertRaises(release.ReleaseError):
                release.build_release(self.dist, tag, commit, 1, expect_zip=digest)
        with self.assertRaises(release.ReleaseError):
            release.build_release(self.dist, TAG, COMMIT, 1, expect_sums="abc")

    def test_bundle_count_must_match(self):
        with self.assertRaisesRegex(release.ReleaseError, "2 bundles, expected 558"):
            self.build(expect_bundles=558)
        self.assertFalse(self.dist.exists())
        self.assertFalse((self.tmp / "work").exists(), "a failed check removes the scratch builds")

    def test_expected_hashes_must_match(self):
        with self.assertRaisesRegex(release.ReleaseError, "expected " + "0" * 64):
            self.build(expect_zip="0" * 64)
        with self.assertRaisesRegex(release.ReleaseError, "manifest.json is .*expected " + "1" * 64):
            self.build(expect_manifest="1" * 64)
        with self.assertRaisesRegex(release.ReleaseError, "SHA256SUMS is .*expected " + "2" * 64):
            self.build(expect_sums="2" * 64)
        self.assertFalse(self.dist.exists(), "no asset is written when an expectation fails")

    def test_expected_sums_pin_every_asset(self):
        self.build()
        sums = self.sums_sha
        self.build(expect_sums=sums)
        self.build_kwargs = {v: {"extra": b"other"} for v in "ab"}
        with self.assertRaisesRegex(release.ReleaseError, f"expected {sums}"):
            self.build(expect_sums=sums)
        self.assertEqual(self.sums_sha, sums, "the previous release is left in place")

    def test_unreachable_bundle_is_refused(self):
        name, _, _ = fixture_snapshot(self.tmp / "orphan")
        manifest = json.loads((self.tmp / "orphan" / name / "manifest.json").read_bytes())
        del manifest["families"]["f"]["targets"]["t"]["entries"]['["eks","s1"]']
        docs = release.docs_manifest(manifest, self.manifest_sha, TAG, {"sha256": self.zip_sha, "size": 1})
        with self.assertRaisesRegex(release.ReleaseError, f"cannot reach: \\['{bundle_name(1)}'\\]"):
            release.check_docs_manifest(manifest, docs, TAG)
        # bundle-cli.mjs --check-all refuses the same snapshot first, in a build.
        def orphan(out, tag, commit, vendor_cache, variant):
            fixture_snapshot(out, tag, commit)
            self.rewrite(out, name, manifest)
        release.run_build = orphan
        with self.assertRaisesRegex(release.ReleaseError, "its own choices look up undefined"):
            self.build()
        self.assertFalse(self.dist.exists())

    def test_asset_name_must_be_a_bundle_name(self):
        def renamed(out, tag, commit, vendor_cache, variant):
            name, _, _ = fixture_snapshot(out, tag, commit)
            manifest = json.loads((Path(out) / name / "manifest.json").read_bytes())
            manifest["bundles"]["../x"] = manifest["bundles"].pop(bundle_name(1))
            manifest["families"]["f"]["targets"]["t"]["entries"]['["eks","s1"]'] = {"bundle": "../x"}
            self.rewrite(out, name, manifest)
        release.run_build = renamed
        with self.assertRaises((release.ReleaseError, snapshot.SnapshotError)):
            self.build()
        self.assertFalse(self.dist.exists())

    @staticmethod
    def rewrite(out, name, manifest):
        """Replace the manifest of a fixture snapshot and keep its zip and checksums consistent."""
        out = Path(out)
        (out / name / "manifest.json").write_bytes(snapshot.canonical_json(manifest))
        files = {p.relative_to(out / name).as_posix(): (0o644, p.read_bytes()) for p in sorted((out / name).rglob("*")) if p.is_file()}
        (out / f"{name}.zip").write_bytes(snapshot.zip_bytes(name, files))
        (out / "SHA256SUMS").write_text("".join(f"{snapshot.sha256((out / p).read_bytes())}  {p}\n" for p in (
            f"{name}.zip", f"{name}-reference.zip", f"{name}/manifest.json", f"{name}/snapshot.json")))

    def test_too_many_assets_for_one_release(self):
        with mock.patch.object(release, "MAX_RELEASE_ASSETS", 6), \
                self.assertRaisesRegex(release.ReleaseError, "7 assets: a GitHub release holds at most 6"):
            self.build()
        self.assertFalse(self.dist.exists())

    def test_unpublishable_snapshot_is_refused(self):
        self.build_kwargs = {v: {"publishable": False} for v in "ab"}
        with self.assertRaisesRegex(release.ReleaseError, "not publishable"):
            self.build()

    def test_snapshot_of_another_commit_is_refused(self):
        self.build_kwargs = {v: {"commit": OTHER} for v in "ab"}
        with self.assertRaisesRegex(release.ReleaseError, "not 8.11.0 at"):
            self.build()

    def test_corrupted_snapshot_fails_verification(self):
        def corrupt(out, tag, commit, vendor_cache, variant):
            name, _, _ = fixture_snapshot(out, tag, commit)
            blob = next((Path(out) / name / "blobs").iterdir())
            blob.write_bytes(b"tampered")
        release.run_build = corrupt
        with self.assertRaisesRegex(release.ReleaseError, "snapshot.py verify"):
            self.build()

    def test_refuses_to_replace_an_unrelated_directory(self):
        self.dist.mkdir()
        (self.dist / "keep.txt").write_text("x")
        with self.assertRaisesRegex(release.ReleaseError, "holds no release"):
            self.build()
        self.assertTrue((self.dist / "keep.txt").exists())
        self.assertEqual(self.builds, [], "refused before building")

    def test_refuses_to_replace_a_snapshot_build_output(self):
        # snapshot.py build writes a SHA256SUMS too: that alone does not make a directory a release.
        name, _, _ = fixture_snapshot(self.dist)
        with self.assertRaisesRegex(release.ReleaseError, "holds no release assets"):
            self.build()
        self.assertTrue((self.dist / name / "manifest.json").exists())

    def test_refuses_a_release_with_an_unlisted_file(self):
        self.build()
        (self.dist / "notes.txt").write_text("x")
        with self.assertRaisesRegex(release.ReleaseError, "holds no release assets"):
            self.build()

    def test_replaces_a_previous_release(self):
        self.build()
        self.build()
        self.assertTrue(release.is_release_dir(self.dist))

    def test_failed_build_removes_the_scratch(self):
        def failing(out, tag, commit, vendor_cache, variant):
            raise release.ReleaseError(f"snapshot.py build ({variant}) failed with exit 1")
        release.run_build = failing
        with self.assertRaisesRegex(release.ReleaseError, "failed with exit 1"):
            self.build()
        self.assertFalse((self.tmp / "work").exists())


class PublishTest(ReleaseTestCase):
    def setUp(self):
        super().setUp()
        self.build()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "gh.log"
        self.state = self.tmp / "gh-state.json"
        gh = self.bin / "gh"
        gh.write_text(f"#!{sys.executable}\n{GH_STUB}")
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
        env = mock.patch.dict(os.environ, {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
                                           "GH_STUB_LOG": str(self.log), "GH_STUB_SHA": COMMIT, "GH_STUB_STATE": str(self.state)})
        env.start()
        self.addCleanup(env.stop)
        self.sleeps = []
        sleep = mock.patch.object(release.time, "sleep", self.sleeps.append)
        sleep.start()
        self.addCleanup(sleep.stop)
        self.assertEqual(shutil.which("gh"), str(self.bin / "gh"))

    def publish(self, really, resume=False, **kwargs):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            release.publish(self.dist, really=really, resume=resume, **self.expectations(**kwargs))
        return out.getvalue()

    def gh_calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def draft_assets(self):
        return {a["name"] for r in json.loads(self.state.read_text())["releases"] for a in r["assets"]}

    def test_dry_run_by_default_calls_nothing(self):
        out = self.publish(really=False)
        self.assertIn("dry run, nothing sent. 7 assets", out)
        self.assertIn(f"gh release create {TAG}", out)
        self.assertIn(f"gh release upload {TAG} <2 bundle zips", out)
        self.assertEqual(self.gh_calls(), [])

    def test_cli_without_the_flag_is_a_dry_run(self):
        with contextlib.redirect_stdout(io.StringIO()):
            rc = release.main(["publish", str(self.dist), "--tag", TAG, "--commit", COMMIT, "--expect-bundles", "2",
                               "--expect-zip-sha256", self.zip_sha, "--expect-manifest-sha256", self.manifest_sha,
                               "--expect-sums-sha256", self.sums_sha])
        self.assertEqual(rc, 0)
        self.assertEqual(self.gh_calls(), [])

    def test_cli_requires_the_expectations(self):
        for missing in ("--expect-sums-sha256", "--expect-bundles", "--expect-zip-sha256"):
            args = {"--expect-bundles": "2", "--expect-zip-sha256": self.zip_sha, "--expect-manifest-sha256": self.manifest_sha,
                    "--expect-sums-sha256": self.sums_sha}
            del args[missing]
            with self.subTest(missing=missing), self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                release.main(["publish", str(self.dist), "--tag", TAG, "--commit", COMMIT, "--publish", *sum(args.items(), ())])
        self.assertEqual(self.gh_calls(), [])

    def test_publish_checks_the_tag_then_creates_a_complete_draft(self):
        self.publish(really=True)
        calls = self.gh_calls()
        self.assertEqual(calls[0], f"api repos/camunda/camunda-deployment-references/commits/{TAG} --jq .sha")
        self.assertEqual(calls[1], "api repos/camunda/camunda-deployment-references/releases?per_page=100&page=1")
        self.assertTrue(calls[2].startswith(f"release create {TAG} "))
        self.assertIn("--verify-tag --draft --latest=false --title", calls[2], "a final tag: no --prerelease, never latest")
        for asset in (f"{NAME}.zip", f"{NAME}-reference.zip", f"{NAME}.release.json", "docs-manifest.json", "SHA256SUMS"):
            self.assertIn(str(self.dist / asset), calls[2])
        self.assertTrue(calls[3].startswith(f"release upload {TAG} "))
        self.assertEqual(self.draft_assets(), {p.name for p in self.dist.iterdir()})
        self.assertFalse(any("--clobber" in c or "edit" in c.split()[:2] for c in calls), "never replaces or publishes")

    def test_uploads_are_paced_a_batch_a_minute(self):
        with mock.patch.object(release, "UPLOAD_BATCH", 1):
            self.publish(really=True)
        self.assertEqual(len([c for c in self.gh_calls() if c.startswith("release upload")]), 2)
        self.assertEqual(self.sleeps, [60, 60], "a pause after the create and between the batches")

    def test_resume_finishes_an_interrupted_draft(self):
        # One bundle per batch: the first reaches the draft, the rate limit stops the second.
        with mock.patch.dict(os.environ, {"GH_STUB_FAIL_AFTER": "6"}), mock.patch.object(release, "UPLOAD_BATCH", 1), \
                self.assertRaisesRegex(release.ReleaseError, "incomplete. Run publish --resume"):
            self.publish(really=True)
        self.assertEqual(len(self.draft_assets()), 6)
        with self.assertRaisesRegex(release.ReleaseError, "publish --resume finishes"):
            self.publish(really=True)
        before = len(self.gh_calls())
        out = self.publish(really=True, resume=True)
        self.assertIn("6 of 7 assets already there", out)
        calls = self.gh_calls()[before:]
        self.assertFalse(any(c.startswith("release create") for c in calls), "resume never creates a second draft")
        uploads = [c for c in calls if c.startswith("release upload")]
        self.assertEqual(len(uploads), 1)
        self.assertEqual(uploads[0].count(".zip"), 1, "only the missing asset is uploaded")
        self.assertNotIn("--clobber", " ".join(calls))
        self.assertEqual(self.draft_assets(), {p.name for p in self.dist.iterdir()})

    def test_alpha_and_weekly_tags_are_prereleases(self):
        for tag, flags in (("8.11-alpha-04bfdef4", ["--draft", "--latest=false", "--prerelease"]),
                           ("8.11-26w50a", ["--draft", "--latest=false", "--prerelease"]),
                           ("8.11.0", ["--draft", "--latest=false"])):
            _, create = release.publish_commands(self.dist, {"repository": "https://github.com/o/r", "tag": tag, "name": "n"}, "notes")
            with self.subTest(tag=tag):
                self.assertEqual(create[create.index("--verify-tag") + 1:create.index("--title")], flags)

    def test_resume_without_a_draft_creates_it(self):
        # A workflow re-run after a failure before the create: --resume then starts the draft.
        out = self.publish(really=True, resume=True)
        self.assertIn("holds the 7 assets", out)
        self.assertEqual(len([c for c in self.gh_calls() if c.startswith("release create")]), 1)
        self.assertEqual(self.draft_assets(), {p.name for p in self.dist.iterdir()})

    def test_resume_refuses_a_draft_asset_that_differs(self):
        os.environ["GH_STUB_CORRUPT"] = f"{NAME}.zip"
        with mock.patch.dict(os.environ, {"GH_STUB_FAIL_AFTER": "6"}), self.assertRaises(release.ReleaseError):
            self.publish(really=True)
        del os.environ["GH_STUB_CORRUPT"]
        with self.assertRaisesRegex(release.ReleaseError, f"draft's {NAME}.zip is .*Delete that asset"):
            self.publish(really=True, resume=True)
        self.assertEqual(len([c for c in self.gh_calls() if c.startswith("release upload")]), 1, "nothing uploaded on resume")

    def test_resume_never_touches_a_published_or_foreign_release(self):
        for existing in ({"draft": False, "name": NAME}, {"draft": True, "name": "something else"}):
            self.state.write_text(json.dumps({"releases": [{"id": 7, "tag_name": TAG, "assets": [], **existing}]}))
            with self.subTest(existing=existing), self.assertRaisesRegex(release.ReleaseError, "--resume finishes only"):
                self.publish(really=True, resume=True)
        self.assertFalse(any(c.startswith("release ") for c in self.gh_calls()))

    def test_existing_release_of_the_tag_stops_before_creating(self):
        self.state.write_text(json.dumps({"releases": [{"id": 7, "tag_name": TAG, "draft": True, "assets": []}]}))
        with self.assertRaisesRegex(release.ReleaseError, "already has a release \\(7\\)"):
            self.publish(really=True)
        self.assertFalse(any(c.startswith("release ") for c in self.gh_calls()))

    def test_lost_upload_fails_the_draft_check(self):
        os.environ["GH_STUB_DROP"] = f"{bundle_name(1)}.zip"
        with self.assertRaisesRegex(release.ReleaseError, f"misses \\['{bundle_name(1)}.zip'\\]"):
            self.publish(really=True)

    def test_corrupted_upload_fails_the_draft_check(self):
        os.environ["GH_STUB_CORRUPT"] = f"{bundle_name(0)}.zip"
        with self.assertRaisesRegex(release.ReleaseError, f"draft's {bundle_name(0)}.zip is .*not the local asset"):
            self.publish(really=True)

    def test_tag_on_github_at_another_commit_stops_before_the_release(self):
        os.environ["GH_STUB_SHA"] = OTHER
        with self.assertRaisesRegex(release.ReleaseError, f"on GitHub is {OTHER}"):
            self.publish(really=True)
        self.assertEqual(len(self.gh_calls()), 1)

    def test_mismatches_stop_before_any_gh_call(self):
        cases = [{"expect_zip": "0" * 64}, {"expect_manifest": "0" * 64}, {"expect_sums": "0" * 64}, {"expect_bundles": 558},
                 {"commit": OTHER}, {"tag": "8.11.1"}]
        for case in cases:
            with self.subTest(case=case), self.assertRaises(release.ReleaseError):
                self.publish(really=True, **case)
        self.assertEqual(self.gh_calls(), [])

    def test_tampered_assets_stop_before_any_gh_call(self):
        sums, pinned = (self.dist / "SHA256SUMS").read_text(), self.sums_sha
        for asset in (f"{NAME}-reference.zip", f"{bundle_name(0)}.zip", "docs-manifest.json"):
            original = (self.dist / asset).read_bytes()
            (self.dist / asset).write_bytes(b"tampered")
            with self.subTest(asset=asset), self.assertRaisesRegex(release.ReleaseError, "does not match SHA256SUMS"):
                self.publish(really=True)
            # A consistent SHA256SUMS does not help: it is pinned by --expect-sums-sha256.
            (self.dist / "SHA256SUMS").write_text(sums.replace(snapshot.sha256(original), snapshot.sha256(b"tampered")))
            with self.subTest(asset=asset, sums="rewritten"), self.assertRaisesRegex(release.ReleaseError, "SHA256SUMS is"):
                self.publish(really=True, expect_sums=pinned)
            (self.dist / asset).write_bytes(original)
            (self.dist / "SHA256SUMS").write_text(sums)
        self.assertEqual(self.gh_calls(), [])

    def test_metadata_must_derive_from_the_pinned_snapshot(self):
        # Even with every hash pinned to it, a docs manifest that is not the one of the zip is refused.
        docs = json.loads((self.dist / "docs-manifest.json").read_text())
        docs["bundles"][bundle_name(0)]["asset"]["url"] = "https://github.com/camunda/camunda-deployment-references/releases/latest/download/x.zip"
        (self.dist / "docs-manifest.json").write_bytes(snapshot.canonical_json(docs))
        sums = release.read_sums(self.dist / "SHA256SUMS")
        sums["docs-manifest.json"] = snapshot.sha256((self.dist / "docs-manifest.json").read_bytes())
        (self.dist / "SHA256SUMS").write_text("".join(f"{d}  {a}\n" for a, d in sorted(sums.items())))
        with self.assertRaisesRegex(release.ReleaseError, "is not the docs manifest of"):
            self.publish(really=True)
        self.assertEqual(self.gh_calls(), [])

    def test_malformed_checksums_stop_before_any_gh_call(self):
        sums = self.dist / "SHA256SUMS"
        good = sums.read_text()
        for bad in (good + "\n", good + "deadbeef x\n", good.replace("  ", " ", 1)):
            sums.write_text(bad)
            with self.subTest(bad=bad[-40:]), self.assertRaisesRegex(release.ReleaseError, "malformed line"):
                self.publish(really=True, expect_sums=snapshot.sha256(bad.encode()))
        self.assertEqual(self.gh_calls(), [])

    def test_extra_file_stops_before_any_gh_call(self):
        (self.dist / "notes.txt").write_text("x")
        with self.assertRaisesRegex(release.ReleaseError, "not in SHA256SUMS"):
            self.publish(really=True)
        self.assertEqual(self.gh_calls(), [])

    def test_verify_provenance_names_the_signer_tag_and_commit(self):
        with contextlib.redirect_stdout(io.StringIO()):
            commands = release.verify_provenance(self.dist, **self.expectations(), bundle="att.jsonl")
        self.assertEqual(self.gh_calls(), [], "without --run nothing is called")
        self.assertEqual(len(commands), 6, "every asset but SHA256SUMS")
        self.assertEqual(commands[0][:3], ["gh", "attestation", "verify"])
        self.assertEqual(commands[0][4:], [
            "--repo", "camunda/camunda-deployment-references",
            "--signer-workflow", "camunda/camunda-deployment-references/.github/workflows/internal_global_reference_snapshot_release.yml",
            "--source-ref", f"refs/tags/{TAG}", "--source-digest", COMMIT,
            "--predicate-type", "https://slsa.dev/provenance/v1",
            "--cert-oidc-issuer", "https://token.actions.githubusercontent.com", "--deny-self-hosted-runners",
            "--bundle", "att.jsonl"])
        with contextlib.redirect_stdout(io.StringIO()):
            release.verify_provenance(self.dist, **self.expectations(), really=True)
        self.assertEqual(len(self.gh_calls()), 6)
        os.environ["GH_STUB_NO_ATTESTATION"] = "1"
        with self.assertRaisesRegex(release.ReleaseError, "no valid build provenance"):
            release.verify_provenance(self.dist, **self.expectations(), really=True)


class FullSizeTest(ReleaseTestCase):
    """The asset count of catalog 0.3.0: 596 bundles, 601 assets, 600 attestation subjects."""

    bundles = 596

    def test_596_bundles_package_and_publish_as_a_draft(self):
        facts, assets = self.build(expect_zip=self.zip_sha, expect_manifest=self.manifest_sha)
        self.assertEqual((facts["bundles"], len(assets)), (596, 601))
        self.assertEqual(len(release.read_sums(self.dist / "SHA256SUMS")), 600)
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        (bin_dir / "gh").write_text(f"#!{sys.executable}\n{GH_STUB}")
        (bin_dir / "gh").chmod(0o755)
        log, state = self.tmp / "gh.log", self.tmp / "gh-state.json"
        sleeps = []
        with mock.patch.dict(os.environ, {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "GH_STUB_LOG": str(log),
                                          "GH_STUB_SHA": COMMIT, "GH_STUB_STATE": str(state)}), \
                mock.patch.object(release.time, "sleep", sleeps.append), contextlib.redirect_stdout(io.StringIO()):
            # 601 uploads are more than GitHub's 500 content-generating requests an hour: the first run
            # stops itself at the budget, and --resume (an hour later) finishes the draft.
            with self.assertRaisesRegex(release.ReleaseError, "paused after 446 uploads.*the 156 assets left"):
                release.publish(self.dist, really=True, **self.expectations())
            first = [c for c in log.read_text().splitlines() if c.startswith("release upload")]
            release.publish(self.dist, really=True, resume=True, **self.expectations())
        calls = log.read_text().splitlines()
        uploads = [c for c in calls if c.startswith("release upload")]
        self.assertEqual((len(first), len(uploads)), (11, 15), "596 bundles in batches of 40, 11 before the pause")
        self.assertTrue(all(c.count(".zip") <= 40 for c in uploads))
        self.assertEqual(sleeps, [60] * 14, "one batch a minute: at most 40 uploads a minute, under 80")
        self.assertEqual(len([c for c in calls if c.startswith("release create")]), 1)
        self.assertTrue(any("assets?per_page=100&page=7" in c for c in calls), "the draft check reads every page")
        uploaded = [a["name"] for r in json.loads(state.read_text())["releases"] for a in r["assets"]]
        self.assertEqual(sorted(uploaded), sorted(p.name for p in self.dist.iterdir()))
        self.assertEqual(len(uploaded), 601)

if __name__ == "__main__":
    unittest.main()
