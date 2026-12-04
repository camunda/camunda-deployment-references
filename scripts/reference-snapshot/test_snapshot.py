"""Unit tests of snapshot.py and bundle.mjs that need no network and no snapshot build.

The full build (twice, byte-compared), verify and the offline Terraform checks are in validate.sh.
"""

import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import snapshot

PIN = {"source": "terraform-aws-modules/vpc/aws", "version": "6.7.3", "repository": "https://github.com/terraform-aws-modules/terraform-aws-vpc",
       "tag": "v6.7.3", "commit": "0" * 40, "license": "Apache-2.0"}
VPC = snapshot.Vendored(PIN, "vendor/terraform/terraform-aws-modules/vpc/aws/6.7.3", {"main.tf": (0o644, b"")})
IAM = snapshot.Vendored({**PIN, "source": "terraform-aws-modules/iam/aws", "version": "6.12.0"},
                        "vendor/terraform/terraform-aws-modules/iam/aws/6.12.0", {"main.tf": (0o644, b"")})
BY_SOURCE = {("terraform-aws-modules/vpc/aws", "6.7.3"): VPC, ("terraform-aws-modules/iam/aws", "6.12.0"): IAM}

NETWORK = """module "vpc" {
  count = var.byo_vpc ? 0 : 1

  source  = "terraform-aws-modules/vpc/aws"
  version = "v6.7.3"

  name = "x"
}

module "local" {
  source = "../other"
}
"""


def node():
    return shutil.which("node")


class PatchTest(unittest.TestCase):
    def test_registry_call_points_at_the_vendored_copy(self):
        text, calls = snapshot.patch_module_calls("aws/modules/network/main.tf", NETWORK, BY_SOURCE)
        self.assertIn('  source = "../../../vendor/terraform/terraform-aws-modules/vpc/aws/6.7.3"\n', text)
        self.assertNotIn("version", text)
        self.assertIn('module "local" {\n  source = "../other"\n}', text)
        self.assertEqual(calls, [{"module": "vpc", "source": "terraform-aws-modules/vpc/aws", "version": "6.7.3",
                                  "vendoredAt": VPC.path}])

    def test_submodule_source_keeps_its_path(self):
        text, _ = snapshot.patch_module_calls(
            "aws/modules/eks-cluster/iam.tf",
            'module "r" {\n  source  = "terraform-aws-modules/iam/aws//modules/iam-role-for-service-accounts"\n  version = "6.12.0"\n\n'
            '  name            = "x"\n  use_name_prefix = false\n}\n', BY_SOURCE)
        self.assertIn('  source = "../../../vendor/terraform/terraform-aws-modules/iam/aws/6.12.0/modules/iam-role-for-service-accounts"\n', text)
        self.assertIn('  name            = "x"\n', text)

    def test_alignment_follows_the_remaining_group(self):
        text, _ = snapshot.patch_module_calls(
            "a/b.tf", 'module "m" {\n  source  = "terraform-aws-modules/vpc/aws"\n  version = "6.7.3"\n  name    = "x"\n}\n', BY_SOURCE)
        self.assertIn('  source = "../vendor/terraform/terraform-aws-modules/vpc/aws/6.7.3"\n  name   = "x"\n', text)

    def test_patched_text_is_terraform_fmt_clean(self):
        if not shutil.which("terraform"):
            self.skipTest("terraform not installed")
        for source in (NETWORK, 'module "m" {\n  source  = "terraform-aws-modules/vpc/aws"\n  version = "6.7.3" # pinned\n  name    = "x"\n}\n'):
            text, _ = snapshot.patch_module_calls("a/b.tf", source, BY_SOURCE)
            r = subprocess.run(["terraform", "fmt", "-"], input=text, capture_output=True, text=True, check=True)
            self.assertEqual(r.stdout, text)

    def test_unpinned_module_is_refused(self):
        with self.assertRaisesRegex(snapshot.SnapshotError, "does not vendor"):
            snapshot.patch_module_calls("a/b.tf", 'module "m" {\n  source  = "terraform-aws-modules/eks/aws"\n  version = "21.0.0"\n}\n', BY_SOURCE)

    def test_version_constraint_is_refused(self):
        with self.assertRaisesRegex(snapshot.SnapshotError, "only exact versions"):
            snapshot.patch_module_calls("a/b.tf", 'module "m" {\n  source  = "terraform-aws-modules/vpc/aws"\n  version = "~> 6.0"\n}\n', BY_SOURCE)

    def test_missing_version_is_refused(self):
        with self.assertRaisesRegex(snapshot.SnapshotError, "without a version"):
            snapshot.patch_module_calls("a/b.tf", 'module "m" {\n  source = "terraform-aws-modules/vpc/aws"\n}\n', BY_SOURCE)

    def test_local_sources_are_left_alone(self):
        text = 'module "b" {\n  source = "./x"\n}\nmodule "c" {\n  source = "../y"\n}\n'
        self.assertEqual(snapshot.patch_module_calls("a/b.tf", text, BY_SOURCE), (text, []))

    def test_other_remote_sources_are_refused(self):
        for source in ("git::https://example.com/x.git?ref=v1", "github.com/org/repo", "s3::https://bucket/x.zip"):
            with self.assertRaisesRegex(snapshot.SnapshotError, "cannot be vendored"):
                snapshot.patch_module_calls("a/b.tf", f'module "a" {{\n  source = "{source}"\n}}\n', BY_SOURCE)

    def test_fileset_digest_depends_on_mode_path_and_content(self):
        base = {"a.tf": (0o644, b"x")}
        digests = {snapshot.fileset_digest(f) for f in (base, {"a.tf": (0o755, b"x")}, {"b.tf": (0o644, b"x")}, {"a.tf": (0o644, b"y")})}
        self.assertEqual(len(digests), 4)
        self.assertEqual(snapshot.fileset_digest(base), snapshot.fileset_digest(dict(base)))


MANIFEST = {
    "schema": snapshot.MANIFEST_SCHEMA,
    "reasons": ["two regions are a runbook", "no reference for gke"],
    "families": {
        "f": {
            "choices": {"platform": {"values": ["eks", "gke"]}, "regions": {"values": [1, 2]}, "ilb": {"values": [True, False]}},
            "selector": {"axes": ["platform"], "entries": {'["eks"]': {"target": "t"}, '["gke"]': {"refused": [1]}}},
            "targets": {"t": {"axes": ["platform", "regions", "ilb"], "entries": {
                '["eks",1,true]': {"bundle": "b1"}, '["eks",1,false]': {"bundle": "b1"},
                '["eks",2,true]': {"refused": [0]}, '["eks",2,false]': {"refused": [0]}}}},
        }
    },
    "bundles": {},
    "sets": {},
}


class LookupTest(unittest.TestCase):
    def test_bundle_and_refusals(self):
        self.assertEqual(snapshot.lookup(MANIFEST, "f", {"platform": "eks", "regions": 1, "ilb": True}), {"bundle": "b1"})
        self.assertEqual(snapshot.lookup(MANIFEST, "f", {"platform": "eks", "regions": 2, "ilb": True}), {"refused": ["two regions are a runbook"]})
        self.assertEqual(snapshot.lookup(MANIFEST, "f", {"platform": "gke"}), {"refused": ["no reference for gke"]})

    def test_answers_the_family_does_not_read_are_ignored(self):
        self.assertEqual(snapshot.lookup(MANIFEST, "f", {"platform": "eks", "regions": 1, "ilb": False, "design": "yes"}), {"bundle": "b1"})

    def test_types_are_strict(self):
        for wrong in ({"regions": True}, {"regions": "1"}, {"ilb": 1}):
            result = snapshot.lookup(MANIFEST, "f", {"platform": "eks", "regions": 1, "ilb": True, **wrong})
            self.assertIn("is not one of", result["refused"][0])

    def test_missing_and_unknown(self):
        self.assertIn("missing choices", snapshot.lookup(MANIFEST, "f", {"platform": "eks"})["refused"][0])
        self.assertIn("missing choice", snapshot.lookup(MANIFEST, "f", {})["refused"][0])
        self.assertIn("unknown family", snapshot.lookup(MANIFEST, "nope", {})["refused"][0])

    def test_node_lookup_agrees(self):
        if not node():
            self.skipTest("node not installed")
        cases = [{"platform": "eks", "regions": 1, "ilb": True}, {"platform": "eks", "regions": 2, "ilb": False}, {"platform": "gke"},
                 {"platform": "eks", "regions": True, "ilb": True}, {"platform": "eks"}, {}, {"platform": "eks", "regions": 1, "ilb": False, "x": 1}]
        script = (f"import {{ lookup }} from {json.dumps((HERE / 'bundle.mjs').as_uri())};"
                  "const [m, cases] = JSON.parse(process.argv[1]);"
                  "console.log(JSON.stringify(cases.map((c) => lookup(m, 'f', c))));")
        r = subprocess.run([node(), "--input-type=module", "-e", script, json.dumps([MANIFEST, cases])], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(r.stdout), [snapshot.lookup(MANIFEST, "f", c) for c in cases])


ZIP_FILES = {"deploy.sh": (0o755, b"#!/bin/bash\necho hi\n"), "README.md": (0o644, b"# x\n"), "reference/a/b.tf": (0o644, b""),
             "config/z.tfvars": (0o644, "é\n".encode())}


class ZipTest(unittest.TestCase):

    def test_zip_is_deterministic_and_sorted(self):
        a = snapshot.zip_bytes("n", ZIP_FILES)
        self.assertEqual(a, snapshot.zip_bytes("n", dict(reversed(list(ZIP_FILES.items())))))
        import io
        import zipfile
        with zipfile.ZipFile(io.BytesIO(a)) as z:
            self.assertEqual([i.filename for i in z.infolist()], [f"n/{p}" for p in sorted(ZIP_FILES)])
            self.assertEqual({i.date_time for i in z.infolist()}, {(1980, 1, 1, 0, 0, 0)})
            self.assertEqual((z.getinfo("n/deploy.sh").external_attr >> 16) & 0o777, 0o755)

    def test_node_writes_the_same_bytes(self):
        if not node():
            self.skipTest("node not installed")
        for name in ("n", "camunda-8.11-aws-ecs-cluster-0123abcd"):
            payload = [{"path": p, "mode": m, "data": d.hex()} for p, (m, d) in ZIP_FILES.items()]
            script = (f"import {{ zip }} from {json.dumps((HERE / 'bundle.mjs').as_uri())};"
                      "const [name, files] = JSON.parse(process.argv[1]);"
                      "const out = zip(name, files.map((f) => ({ ...f, data: Uint8Array.from(Buffer.from(f.data, 'hex')) })));"
                      "process.stdout.write(Buffer.from(out).toString('hex'));")
            r = subprocess.run([node(), "--input-type=module", "-e", script, json.dumps([name, payload])], capture_output=True, text=True, check=True)
            self.assertEqual(bytes.fromhex(r.stdout), snapshot.zip_bytes(name, ZIP_FILES))

    def test_node_choice_key_is_python_choice_key(self):
        if not node():
            self.skipTest("node not installed")
        axes, choices = ["a", "b", "c", "d"], {"a": 1, "b": True, "c": "eks", "e": "x"}
        script = (f"import {{ choiceKey }} from {json.dumps((HERE / 'bundle.mjs').as_uri())};"
                  "const [axes, choices] = JSON.parse(process.argv[1]); process.stdout.write(choiceKey(axes, choices));")
        r = subprocess.run([node(), "--input-type=module", "-e", script, json.dumps([axes, choices])], capture_output=True, text=True, check=True)
        self.assertEqual(r.stdout, snapshot.choice_key(axes, choices))


class BrowserModuleTest(unittest.TestCase):
    """bundle.mjs goes into the docs' browser bundle: webpack fails on a node: import, even a dynamic one."""

    def test_no_node_module_and_no_process(self):
        code = "\n".join(line for line in (HERE / "bundle.mjs").read_text().splitlines() if not line.lstrip().startswith("//"))
        self.assertNotRegex(code, r"""(import|require)\s*\(?\s*["'](node:|fs|path|url|crypto)""")
        self.assertNotIn("process.", code)

    def test_cli_imports_the_browser_module(self):
        self.assertIn('from "./bundle.mjs"', (HERE / "bundle-cli.mjs").read_text())


class WriteOutTest(unittest.TestCase):
    def test_refuses_to_replace_a_directory_that_is_not_a_snapshot(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            out.mkdir()
            (out / "keep.txt").write_text("x")
            with self.assertRaisesRegex(snapshot.SnapshotError, "holds no snapshot"):
                snapshot.write_out(out, {"SHA256SUMS": b""})
            self.assertTrue((out / "keep.txt").exists())
            (out / "keep.txt").unlink()
            snapshot.write_out(out, {"SHA256SUMS": b"a"})
            snapshot.write_out(out, {"SHA256SUMS": b"b", "x": b"y"})
            self.assertEqual(sorted(p.name for p in out.iterdir()), ["SHA256SUMS", "x"])


class KubernetesBuildErrorTest(unittest.TestCase):
    """Only a choice refusal may become a refusal; an error of the reference fails the build."""

    def test_mismatched_chart_pin_fails_the_build(self):
        try:
            import yaml  # noqa: F401  (the Kubernetes generator needs it)
        except ImportError:
            self.skipTest("PyYAML not installed")
        config = json.loads((HERE / "config.json").read_text())
        family = "kubernetes-production-bundles"
        script = "generic/kubernetes/single-region/procedure/build-camunda-chart.sh"
        commit = snapshot.run_git("rev-parse", "HEAD^{commit}").decode().strip()
        tree = snapshot.ReferenceTree(commit, [], snapshot.read_overlays(config, commit))
        try:
            # The chart pin is checked before any Terraform file is read, so no vendored module is needed.
            tree.cache[script] = re.sub(rb'_chart_default_git_ref="[0-9a-f]{40}"', b'_chart_default_git_ref="' + b"0" * 40 + b'"',
                                        tree.read_raw(script))
            with self.assertRaisesRegex(snapshot.SnapshotError, "the choices resolve, but the bundle fails: .*builds chart commit 0{40}"):
                snapshot.build_kube(config, family, tree, snapshot.Collector())
        finally:
            tree.blobs.close()

    def test_a_family_without_any_bundle_fails_the_build(self):
        with self.assertRaisesRegex(snapshot.SnapshotError, "no choice set gives a bundle"):
            snapshot.require_bundles("kubernetes-production-bundles", {})
        snapshot.require_bundles("kubernetes-production-bundles", {"b": {}})


class AssembleTest(unittest.TestCase):
    def setUp(self):
        self.files = {"a.txt": (0o644, b"a\n"), "reference/b.tf": (0o644, b"b\n")}
        zipped = snapshot.zip_bytes("b1", self.files)
        self.blobs = {snapshot.sha256(d): d for _, d in self.files.values()}
        self.manifest = {
            "bundles": {"b1": {"files": [["a.txt", "0644", snapshot.sha256(b"a\n")]], "sets": ["s"],
                               "zip": {"sha256": snapshot.sha256(zipped), "size": len(zipped)}}},
            "sets": {"s": [["reference/b.tf", "0644", snapshot.sha256(b"b\n")]]},
        }

    def test_assembles_the_recorded_zip(self):
        self.assertEqual(snapshot.assemble(self.manifest, "b1", self.blobs.__getitem__), snapshot.zip_bytes("b1", self.files))

    def test_tampered_blob_is_refused(self):
        bad = dict(self.blobs)
        bad[snapshot.sha256(b"b\n")] = b"c\n"
        with self.assertRaisesRegex(snapshot.SnapshotError, "does not match its sha256"):
            snapshot.assemble(self.manifest, "b1", bad.__getitem__)

    def test_wrong_zip_digest_is_refused(self):
        self.manifest["bundles"]["b1"]["zip"]["sha256"] = "0" * 64
        with self.assertRaisesRegex(snapshot.SnapshotError, "does not match the manifest"):
            snapshot.assemble(self.manifest, "b1", self.blobs.__getitem__)


if __name__ == "__main__":
    unittest.main()
