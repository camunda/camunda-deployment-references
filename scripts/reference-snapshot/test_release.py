"""Unit tests of release.py: local fixtures and a stub `gh` only, no build, no network, no GitHub.

A fixture snapshot stands in for `snapshot.py build`; it is small but complete, so snapshot.py
verify and bundle-cli.mjs --check-all run on it for real.
"""

import contextlib
import io
import json
import os
import shutil
import stat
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


def fixture_snapshot(out, tag=TAG, commit=COMMIT, publishable=True, extra=b""):
    """Write a valid one-bundle snapshot of tag at commit into out, as snapshot.py build would."""
    name = f"camunda-reference-8.11-{tag}"
    rules = snapshot.canonical_json({"schema": "fixture/v1"})
    readme, tf = b"# bundle\n" + extra, b'terraform {}\n'
    bundle_files = {"README.md": (0o644, readme), "reference/main.tf": (0o644, tf)}
    bundle_zip = snapshot.zip_bytes("b1", bundle_files)
    tree = {"main.tf": (0o644, tf)}
    reference = {"repository": "https://github.com/camunda/camunda-deployment-references", "commit": commit, "tag": tag,
                 "camundaMinor": "8.11", "channel": "next", "publishable": publishable}
    record = snapshot.canonical_json({"schema": snapshot.RECORD_SCHEMA, "name": name, "reference": reference,
                                      "tree": [[p, f"{m:04o}", snapshot.sha256(d)] for p, (m, d) in tree.items()]})
    manifest = snapshot.canonical_json({
        "schema": snapshot.MANIFEST_SCHEMA, "name": name, "reference": reference,
        "record": {"path": "snapshot.json", "sha256": snapshot.sha256(record)}, "reasons": [],
        "families": {"f": {"rules": {"sha256": snapshot.sha256(rules)}, "choices": {"platform": {"values": ["eks"]}},
                           "selector": {"axes": ["platform"], "entries": {'["eks"]': {"target": "t"}}},
                           "targets": {"t": {"axes": ["platform"], "entries": {'["eks"]': {"bundle": "b1"}}}}}},
        "bundles": {"b1": {"family": "f", "choices": {"platform": "eks"}, "status": "product",
                           "files": [["README.md", "0644", snapshot.sha256(readme)]], "sets": ["s"],
                           "zip": {"sha256": snapshot.sha256(bundle_zip), "size": len(bundle_zip)}}},
        "sets": {"s": [["reference/main.tf", "0644", snapshot.sha256(tf)]]},
    })
    files = {f"{name}/snapshot.json": record, f"{name}/manifest.json": manifest}
    for data in (rules, readme, tf):
        files[f"{name}/blobs/{snapshot.sha256(data)}"] = data
    files[f"{name}.zip"] = snapshot.zip_bytes(name, {p[len(name) + 1:]: (0o644, d) for p, d in files.items()})
    files[f"{name}-reference.zip"] = snapshot.zip_bytes(f"{name}-reference", tree)
    files["SHA256SUMS"] = "".join(f"{snapshot.sha256(files[p])}  {p}\n" for p in (
        f"{name}.zip", f"{name}-reference.zip", f"{name}/manifest.json", f"{name}/snapshot.json")).encode()
    snapshot.write_out(out, files)
    return name, snapshot.sha256(files[f"{name}.zip"]), snapshot.sha256(manifest)


class ReleaseTestCase(unittest.TestCase):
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
        _, self.zip_sha, self.manifest_sha = fixture_snapshot(self.tmp / "probe")
        self.build_kwargs = {}

    def fake_build(self, out, tag, commit, vendor_cache, variant):
        self.builds.append(variant)
        fixture_snapshot(out, **{"tag": tag, "commit": commit, **self.build_kwargs.get(variant, {})})

    def build(self, **kwargs):
        args = {"expect_bundles": 1, "work": self.tmp / "work", **kwargs}
        with contextlib.redirect_stdout(io.StringIO()):
            return release.build_release(self.dist, TAG, COMMIT, **args)


class BuildTest(ReleaseTestCase):
    def test_writes_the_assets_and_their_checksums(self):
        facts, assets = self.build(expect_zip=self.zip_sha, expect_manifest=self.manifest_sha)
        name = "camunda-reference-8.11-8.11.0"
        self.assertEqual(self.builds, ["a", "b"])
        self.assertEqual(assets, [f"{name}-reference.zip", f"{name}.release.json", f"{name}.zip", "SHA256SUMS"])
        self.assertEqual(sorted(p.name for p in self.dist.iterdir()), sorted(assets))
        for line in (self.dist / "SHA256SUMS").read_text().splitlines():
            digest, asset = line.split("  ")
            self.assertEqual(snapshot.sha256((self.dist / asset).read_bytes()), digest)
        record = json.loads((self.dist / f"{name}.release.json").read_text())
        self.assertEqual((record["tag"], record["commit"], record["bundles"]), (TAG, COMMIT, 1))
        self.assertEqual(record["manifestSha256"], self.manifest_sha)
        self.assertEqual(record["assets"][f"{name}.zip"]["sha256"], self.zip_sha)
        self.assertEqual(record["assets"][f"{name}.zip"]["url"],
                         f"https://github.com/camunda/camunda-deployment-references/releases/download/{TAG}/{name}.zip")
        self.assertEqual(facts["zip"]["sha256"], self.zip_sha)
        self.assertFalse((self.tmp / "work").exists(), "the scratch builds are removed")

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

    def test_bundle_count_must_match(self):
        with self.assertRaisesRegex(release.ReleaseError, "1 bundles, expected 558"):
            self.build(expect_bundles=558)
        self.assertFalse(self.dist.exists())
        self.assertFalse((self.tmp / "work").exists(), "a failed check removes the scratch builds")

    def test_expected_hashes_must_match(self):
        with self.assertRaisesRegex(release.ReleaseError, "expected " + "0" * 64):
            self.build(expect_zip="0" * 64)
        with self.assertRaisesRegex(release.ReleaseError, "manifest.json is .*expected " + "1" * 64):
            self.build(expect_manifest="1" * 64)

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

    def test_refuses_to_replace_a_snapshot_build_output(self):
        # snapshot.py build writes a SHA256SUMS too: that alone does not make a directory a release.
        name, _, _ = fixture_snapshot(self.dist)
        with self.assertRaisesRegex(release.ReleaseError, "holds no release assets"):
            self.build()
        self.assertTrue((self.dist / name / "manifest.json").exists())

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
        self.name = "camunda-reference-8.11-8.11.0"
        # A stub gh first on PATH: it logs its arguments and answers the commit check.
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "gh.log"
        gh = self.bin / "gh"
        gh.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$GH_STUB_LOG"\n[ "$1" = api ] && echo "$GH_STUB_SHA"\nexit 0\n')
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
        env = mock.patch.dict(os.environ, {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
                                           "GH_STUB_LOG": str(self.log), "GH_STUB_SHA": COMMIT})
        env.start()
        self.addCleanup(env.stop)
        self.assertEqual(shutil.which("gh"), str(self.bin / "gh"))

    def publish(self, really, **kwargs):
        args = {"tag": TAG, "commit": COMMIT, "expect_zip": self.zip_sha, "expect_manifest": self.manifest_sha, **kwargs}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            release.publish(self.dist, really=really, **args)
        return out.getvalue()

    def gh_calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_dry_run_by_default_calls_nothing(self):
        out = self.publish(really=False)
        self.assertIn("dry run, nothing sent", out)
        self.assertIn(f"gh release create {TAG}", out)
        self.assertEqual(self.gh_calls(), [])

    def test_cli_without_the_flag_is_a_dry_run(self):
        with contextlib.redirect_stdout(io.StringIO()):
            rc = release.main(["publish", str(self.dist), "--tag", TAG, "--commit", COMMIT,
                               "--expect-zip-sha256", self.zip_sha, "--expect-manifest-sha256", self.manifest_sha])
        self.assertEqual(rc, 0)
        self.assertEqual(self.gh_calls(), [])

    def test_cli_requires_the_expected_hashes(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            release.main(["publish", str(self.dist), "--tag", TAG, "--commit", COMMIT, "--publish"])
        self.assertEqual(self.gh_calls(), [])

    def test_publish_checks_the_tag_then_creates_a_draft(self):
        self.publish(really=True)
        check, create = self.gh_calls()
        self.assertEqual(check, f"api repos/camunda/camunda-deployment-references/commits/{TAG} --jq .sha")
        self.assertTrue(create.startswith(f"release create {TAG} "))
        for asset in (f"{self.name}.zip", f"{self.name}-reference.zip", f"{self.name}.release.json", "SHA256SUMS"):
            self.assertIn(str(self.dist / asset), create)
        self.assertIn("--verify-tag --draft", create)

    def test_tag_on_github_at_another_commit_stops_before_the_release(self):
        os.environ["GH_STUB_SHA"] = OTHER
        with self.assertRaisesRegex(release.ReleaseError, f"on GitHub is {OTHER}"):
            self.publish(really=True)
        self.assertEqual(len(self.gh_calls()), 1)

    def test_mismatches_stop_before_any_gh_call(self):
        cases = [{"expect_zip": "0" * 64}, {"expect_manifest": "0" * 64}, {"commit": OTHER}, {"tag": "8.11.1"}]
        for case in cases:
            with self.subTest(case=case), self.assertRaises(release.ReleaseError):
                self.publish(really=True, **case)
        self.assertEqual(self.gh_calls(), [])

    def test_tampered_asset_stops_before_any_gh_call(self):
        (self.dist / f"{self.name}-reference.zip").write_bytes(b"tampered")
        with self.assertRaisesRegex(release.ReleaseError, "does not match SHA256SUMS"):
            self.publish(really=True)
        self.assertEqual(self.gh_calls(), [])

    def test_malformed_checksums_stop_before_any_gh_call(self):
        sums = self.dist / "SHA256SUMS"
        good = sums.read_text()
        for bad in (good + "\n", good + "deadbeef x\n", good.replace("  ", " ", 1)):
            sums.write_text(bad)
            with self.subTest(bad=bad[-40:]), self.assertRaisesRegex(release.ReleaseError, "malformed line"):
                self.publish(really=True)
        self.assertEqual(self.gh_calls(), [])

    def test_extra_file_stops_before_any_gh_call(self):
        (self.dist / "notes.txt").write_text("x")
        with self.assertRaisesRegex(release.ReleaseError, "not the assets of SHA256SUMS"):
            self.publish(really=True)
        self.assertEqual(self.gh_calls(), [])


if __name__ == "__main__":
    unittest.main()
