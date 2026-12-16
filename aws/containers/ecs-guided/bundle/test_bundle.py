"""Unit tests of the bundle contract and its reference implementation. No Terraform, no AWS.

Run: python3 -m unittest discover -s aws/containers/ecs-guided/bundle -p 'test_*.py'
"""

import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bundle

CONTRACT = bundle.load_contract()


def golden(name, **changes):
    return {**CONTRACT["golden"][name], **changes}


class TempDir(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bundle-test-", dir=os.environ.get("TEST_TMPDIR")))
        self.addCleanup(shutil.rmtree, self.tmp)


class Contract(unittest.TestCase):
    def test_contract_holds(self):
        self.assertEqual(bundle.check(CONTRACT), [])

    def test_matrix_counts(self):
        rows = list(bundle.combinations(CONTRACT))
        supported = [c for c in rows if not bundle.refusals(CONTRACT, c)]
        self.assertEqual(len(rows), CONTRACT["matrix"]["combinations"])
        self.assertEqual(len(supported), CONTRACT["matrix"]["supported"])
        self.assertTrue(all(c["regions"] == 1 for c in supported))

    def test_every_choice_value_is_in_a_golden_bundle(self):
        for name, spec in CONTRACT["choices"].items():
            covered = {g[name] for g in CONTRACT["golden"].values()}
            self.assertEqual(covered, set(spec["values"]) - ({2, 3} if name == "regions" else set()), name)

    def test_undeclared_variable_is_reported(self):
        broken = copy.deepcopy(CONTRACT)
        broken["variables"].append({"layout": "cluster", "stage": "camunda", "name": "no_such_variable", "value": 1, "comment": "x"})
        self.assertIn("camunda declares no variable no_such_variable", bundle.check(broken))

    def test_image_on_another_minor_is_reported(self):
        broken = copy.deepcopy(CONTRACT)
        broken["images"]["connectors"]["minor"] = "8.10"
        problems = bundle.check(broken)
        self.assertTrue(any("connectors image" in p and "is not on 8.10" in p for p in problems), problems)

    def test_release_channel_mismatch_is_reported(self):
        broken = copy.deepcopy(CONTRACT)
        broken["reference"]["channel"] = "stable"
        self.assertTrue(any("pre-release on the stable channel" in p for p in bundle.check(broken)))

    def test_changed_matrix_is_reported(self):
        broken = copy.deepcopy(CONTRACT)
        broken["refusals"] = broken["refusals"][1:]
        self.assertTrue(any(p.startswith("matrix:") for p in bundle.check(broken)))

    def test_undescribed_placeholder_is_reported(self):
        broken = copy.deepcopy(CONTRACT)
        del broken["placeholders"]["VPC_ID"]
        self.assertIn("placeholder VPC_ID is not described", bundle.check(broken))

    def test_unknown_choice_value_in_a_rule_is_reported(self):
        broken = copy.deepcopy(CONTRACT)
        broken["warnings"].append({"when": {"database": ["db.t2.micro"]}, "text": "x"})
        self.assertTrue(any("'db.t2.micro' is not a value" in p for p in bundle.check(broken)))

    @unittest.skipUnless(shutil.which("jq"), "compose.sh needs jq")
    def test_overriding_the_wiring_is_reported(self):
        broken = copy.deepcopy(CONTRACT)
        broken["variables"].append({"layout": "cluster", "stage": "compute", "name": "vpc_id", "value": "vpc-1", "comment": "x"})
        broken["golden"] = {}
        broken["matrix"] = CONTRACT["matrix"]
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as scratch:
            os.environ["BUNDLE_SCRATCH"] = scratch
            try:
                problems = bundle.check_wiring(broken, bundle.Tree())
            finally:
                del os.environ["BUNDLE_SCRATCH"]
        self.assertTrue(problems)
        self.assertTrue(all("cluster/compute.tfvars overrides the wired vpc_id" in p for p in problems), problems[:3])


class Refusals(unittest.TestCase):
    def test_refused_examples_give_their_gaps(self):
        with self.assertRaises(bundle.Refused) as e:
            bundle.render(CONTRACT, CONTRACT["refused_examples"]["two-regions"])
        reasons = "\n".join(e.exception.reasons)
        self.assertIn("(G6, G7, G8)", reasons)
        self.assertIn("(G3)", reasons)

    def test_management_plane_needs_its_own_oidc_provider(self):
        reasons = bundle.refusals(CONTRACT, CONTRACT["refused_examples"]["management-plane-own-oidc"])
        self.assertEqual(len(reasons), 1)
        self.assertIn("not wired by compose.sh", reasons[0])

    def test_management_plane_identity_without_management_plane(self):
        reasons = bundle.refusals(CONTRACT, golden("http-basic", identity="management-plane"))
        self.assertIn("identity = management-plane needs the management plane. (G3)", reasons)

    def test_unknown_choice_value_refused(self):
        reasons = bundle.refusals(CONTRACT, golden("http-basic", database="db.t2.micro"))
        self.assertEqual(reasons, ["database = 'db.t2.micro' is not one of ['burstable', 'provisioned', 'serverless']"])

    def test_missing_choice_refused(self):
        choices = golden("http-basic")
        del choices["backup"]
        self.assertIn("missing choice backup", bundle.refusals(CONTRACT, choices))

    def test_cli_exits_2_with_reasons(self):
        r = subprocess.run([sys.executable, bundle.__file__, "render", "two-regions", os.devnull], check=False, capture_output=True,
                           text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("not available", r.stderr)


class Rendering(TempDir):
    def tfvars(self, files, config, stage):
        return files[f"config/{config}/{stage}.tfvars"][1].decode()

    def test_backup_switch(self):
        _, on = bundle.render(CONTRACT, golden("http-basic"))
        _, off = bundle.render(CONTRACT, golden("http-basic", backup="none"))
        self.assertNotIn("create_backup_bucket", self.tfvars(on, "cluster", "object-storage"))
        self.assertIn("create_backup_bucket = false", self.tfvars(off, "cluster", "object-storage"))

    def test_serverless_v2(self):
        _, files = bundle.render(CONTRACT, golden("serverless-no-backup"))
        storage = self.tfvars(files, "cluster", "storage")
        self.assertIn('db_instance_class = "db.serverless"', storage)
        self.assertIn("max_capacity = 8", storage)
        _, provisioned = bundle.render(CONTRACT, golden("byo-https-oidc"))
        self.assertNotIn("db_serverless_capacity", self.tfvars(provisioned, "cluster", "storage"))

    def test_images_are_set_from_the_stage_defaults(self):
        _, files = bundle.render(CONTRACT, golden("http-basic"))
        tree = bundle.Tree()
        oc = bundle.variable_default(tree, "camunda", "orchestration_cluster_image")
        self.assertIn(f'orchestration_cluster_image = "{oc}"', self.tfvars(files, "cluster", "camunda"))
        lock = json.loads(files["camunda-bundle.lock.json"][1])
        self.assertEqual(lock["camunda"]["images"]["orchestration_cluster"], oc)
        self.assertEqual(lock["camunda"]["channel"], "next")

    def test_management_layout(self):
        name, files = bundle.render(CONTRACT, golden("management-plane"))
        self.assertIn("-management-", name)
        self.assertNotIn("config/cluster/network.tfvars", files)
        self.assertIn("config/management/hub.tfvars", files)
        self.assertNotIn("authentication_mode", self.tfvars(files, "cluster", "identity"))
        self.assertIn("https://REPLACE_ME_PUBLIC_HOSTNAME", self.tfvars(files, "management", "oidc-provider"))
        deploy = files["deploy.sh"][1].decode()
        self.assertLess(deploy.index("SKIP_STAGES=hub"), deploy.index("CLUSTER_ID=main"))
        self.assertLess(deploy.index("CLUSTER_ID=main"), deploy.index("ONLY_STAGES=hub"))

    def test_existing_vpc_placeholders_are_listed(self):
        _, files = bundle.render(CONTRACT, golden("byo-https-oidc"))
        lock = json.loads(files["camunda-bundle.lock.json"][1])
        names = {p["name"] for p in lock["placeholders"]}
        self.assertTrue({"VPC_ID", "PRIVATE_SUBNET_ID_3", "OIDC_ORCHESTRATION_CLIENT_SECRET_ARN"} <= names)
        rendered = "".join(b.decode() for p, (_, b) in files.items() if p.startswith("config/"))
        for placeholder in names:
            self.assertIn(f"REPLACE_ME_{placeholder}", rendered)

    def test_no_provider_lock_or_test_left_out_or_in(self):
        _, files = bundle.render(CONTRACT, golden("http-basic"))
        locks = [p for p in files if p.endswith(".terraform.lock.hcl")]
        self.assertEqual(len(locks), 7)
        self.assertFalse([p for p in files if "/tests/" in p or p.endswith(".tftest.hcl")])

    def test_readme_states_the_terraform_floor_and_the_debug_dir(self):
        _, files = bundle.render(CONTRACT, golden("http-basic"))
        text = files["README.md"][1].decode()
        self.assertIn("Terraform >= 1.9", text)
        self.assertIn("never a sensitive output", text)
        self.assertIn(b"debug/\n", files[".gitignore"][1])
        for path, (_, data) in files.items():
            if path.endswith("/config.tf") and "/terraform/" in path:
                self.assertIn('required_version = ">= 1.9.0"', data.decode(), path)

    def test_lock_lists_every_file(self):
        _, files = bundle.render(CONTRACT, golden("http-basic"))
        lock = json.loads(files["camunda-bundle.lock.json"][1])
        listed = {entry["path"]: entry["sha256"] for entry in lock["files"]}
        self.assertEqual(set(listed), set(files) - {"camunda-bundle.lock.json"})
        for path, digest in listed.items():
            self.assertEqual(hashlib.sha256(files[path][1]).hexdigest(), digest, path)

    def test_byte_identical_zip(self):
        name, files = bundle.render(CONTRACT, golden("byo-https-oidc"))
        a = bundle.write_zip(name, files, self.tmp / "a")
        _, again = bundle.render(CONTRACT, golden("byo-https-oidc"))
        b = bundle.write_zip(name, again, self.tmp / "b")
        self.assertEqual(a.read_bytes(), b.read_bytes())
        with zipfile.ZipFile(a) as z:
            infos = z.infolist()
        self.assertEqual([i.filename for i in infos], sorted(i.filename for i in infos))
        self.assertTrue(all(i.date_time == bundle.ZIP_DATE and not i.extra and i.compress_type == zipfile.ZIP_STORED for i in infos))
        modes = {i.filename.split("/", 1)[1]: (i.external_attr >> 16) & 0o777 for i in infos}
        self.assertEqual(modes["deploy.sh"], 0o755)
        self.assertEqual(modes["README.md"], 0o644)

    def test_different_choices_give_different_bundles(self):
        a, _ = bundle.render(CONTRACT, golden("http-basic"))
        b, _ = bundle.render(CONTRACT, golden("http-basic", tls="https"))
        self.assertNotEqual(a, b)

    def test_deploy_refuses_unfilled_placeholders_before_terraform(self):
        name, files = bundle.render(CONTRACT, golden("http-basic"))
        root = bundle.write_dir(name, files, self.tmp)
        stub = self.tmp / "bin"
        stub.mkdir()
        (stub / "terraform").write_text("#!/bin/bash\ntouch \"$CALLED\"\n")
        (stub / "terraform").chmod(0o755)
        env = {**os.environ, "PATH": f"{stub}:{os.environ['PATH']}", "CALLED": str(self.tmp / "called"),
               "TF_STATE_BUCKET": "b", "TF_STATE_REGION": "eu-west-1"}
        r = subprocess.run(["bash", str(root / "deploy.sh"), "apply"], check=False, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("REPLACE_ME_PREFIX", r.stderr)
        self.assertFalse((self.tmp / "called").exists())

    def test_verify_detects_tampering_and_extra_files(self):
        name, files = bundle.render(CONTRACT, golden("http-basic"))
        root = bundle.write_dir(name, files, self.tmp)
        self.assertEqual(bundle.verify(root), [])
        (root / "config" / "cluster" / "camunda.tfvars").write_text("zone = \"zone-b\"\n")
        (root / "extra.sh").write_text("echo\n")
        problems = bundle.verify(root)
        self.assertIn("checksum mismatch config/cluster/camunda.tfvars", problems)
        self.assertIn("not in the lock: extra.sh", problems)


if __name__ == "__main__":
    unittest.main()
