"""Offline tests of procedure/compose.sh: the wiring between the stages, and the handoff
between the management plane and an Orchestration Cluster. Terraform is never run: the
`wiring` action stops before it, and the apply/destroy tests put a stub on PATH that answers
`output -json` with the fixtures in fixtures/outputs.

Run: python3 -m unittest discover -s aws/containers/ecs-guided/test -p 'test_*.py'
"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
GUIDED = HERE.parent
COMPOSE = GUIDED / "procedure" / "compose.sh"
FIXTURES = HERE / "fixtures" / "outputs"
EXAMPLES = GUIDED / "examples"
TOOL_VERSIONS = GUIDED.parents[2] / ".tool-versions"

CLUSTER_STAGES = ["network", "compute", "object-storage", "storage", "exposure", "identity", "camunda"]
MANAGEMENT_STAGES = ["network", "compute", "storage", "exposure", "oidc-provider", "management-identity", "hub"]

STUB_TERRAFORM = """#!/bin/bash
# Records each call and answers `output -json` with the fixture of the stage.
set -euo pipefail
echo "$*" >>"$STUB_LOG"
dir=""
for a in "$@"; do
  case "$a" in -chdir=*) dir="${a#-chdir=}" ;; esac
done
stage="$(basename "$dir")"
for a in "$@"; do
  if [[ "$a" == "output" ]]; then
    cat "$FIXTURES/$stage.outputs.json" 2>/dev/null || echo '{}'
  fi
done
"""


@unittest.skipUnless(shutil.which("jq") and shutil.which("bash"), "compose.sh needs bash and jq")
class ComposeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="compose-test-", dir=os.environ.get("TEST_TMPDIR")))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.work = self.tmp / "work"
        # compose.sh runs in self.tmp: asdf shims resolve the pinned jq from .tool-versions in the working directory.
        if TOOL_VERSIONS.is_file():
            shutil.copy(TOOL_VERSIONS, self.tmp / ".tool-versions")

    def seed_outputs(self, stages, work=None):
        out = (work or self.work) / "stages"
        out.mkdir(parents=True, exist_ok=True)
        for s in stages:
            shutil.copy(FIXTURES / f"{s}.outputs.json", out / f"{s}.outputs.json")
        return out

    def compose(self, action, config, env=None, cwd=None):
        e = {k: v for k, v in os.environ.items() if not k.endswith("_OUTPUTS_FILE")}
        for k in ("PLAN", "SKIP_STAGES", "ONLY_STAGES", "CLUSTER_ID", "CLUSTER_REGISTRATIONS_DIR",
                  "STATE_KEY_PREFIX", "WORK_DIR", "TF_STATE_BUCKET", "TF_STATE_REGION"):
            e.pop(k, None)
        e["WORK_DIR"] = str(self.work)
        e.update(env or {})
        return subprocess.run(["bash", str(COMPOSE), action, str(config)], check=False, env=e, cwd=cwd or self.tmp,
                              capture_output=True, text=True)

    def wiring(self, stage, work=None):
        return json.loads(((work or self.work) / "stages" / f"{stage}.wiring.tfvars.json").read_text())

    def assertFails(self, result, *fragments):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        for f in fragments:
            self.assertIn(f, result.stderr)


class ClusterWiring(ComposeCase):
    def test_wiring_needs_no_state_bucket_and_covers_every_stage(self):
        self.seed_outputs(CLUSTER_STAGES)
        r = self.compose("wiring", EXAMPLES / "greenfield")
        self.assertEqual(r.returncode, 0, r.stderr)
        for s in CLUSTER_STAGES:
            self.assertTrue((self.work / "stages" / f"{s}.wiring.tfvars.json").is_file(), s)

    def test_camunda_receives_backup_bucket_and_lease_bucket_of_its_zone(self):
        self.seed_outputs(CLUSTER_STAGES)
        self.assertEqual(self.compose("wiring", EXAMPLES / "greenfield").returncode, 0)
        w = self.wiring("camunda")
        self.assertEqual(w["backup_bucket_name"], "fixture-000000000000-backup")
        self.assertEqual(w["lease_bucket"]["bucket_name"], "fixture-000000000000-lease-zone-a")
        self.assertIsNone(w["oidc"])

    def test_no_backup_bucket_wires_null(self):
        out = self.seed_outputs(CLUSTER_STAGES)
        o = json.loads((out / "object-storage.outputs.json").read_text())
        o["backup_bucket_name"]["value"] = None
        o["backup_access_policy_arn"]["value"] = None
        (out / "object-storage.outputs.json").write_text(json.dumps(o))
        self.assertEqual(self.compose("wiring", EXAMPLES / "serverless-no-backup").returncode, 0)
        w = self.wiring("camunda")
        self.assertIsNone(w["backup_bucket_name"])
        self.assertIsNone(w["backup_access_policy_arn"])

    def test_identity_stays_basic_without_the_management_plane(self):
        self.seed_outputs(CLUSTER_STAGES)
        self.assertEqual(self.compose("wiring", EXAMPLES / "greenfield").returncode, 0)
        self.assertNotIn("external_oidc", self.wiring("identity"))

    def test_network_outputs_file_replaces_the_network_stage(self):
        self.seed_outputs([s for s in CLUSTER_STAGES if s != "network"])
        net = json.loads((FIXTURES / "network.outputs.json").read_text())
        net["vpc_id"]["value"] = "vpc-0management0000001"
        f = self.tmp / "mgmt-network.json"
        f.write_text(json.dumps(net))
        r = self.compose("wiring", EXAMPLES / "management-plane" / "cluster",
                         {"NETWORK_OUTPUTS_FILE": str(f), "SKIP_STAGES": "network"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.wiring("compute")["vpc_id"], "vpc-0management0000001")
        self.assertEqual(self.wiring("camunda")["vpc_id"], "vpc-0management0000001")

    def test_missing_outputs_file_rejected(self):
        r = self.compose("wiring", EXAMPLES / "greenfield", {"STORAGE_OUTPUTS_FILE": str(self.tmp / "nope.json")})
        self.assertFails(r, "STORAGE_OUTPUTS_FILE", "does not exist")


class ManagementPlaneHandoff(ComposeCase):
    def handoff_env(self, **extra):
        env = {"CLUSTER_ID": "emea", "OIDC_PROVIDER_OUTPUTS_FILE": str(FIXTURES / "oidc-provider.outputs.json")}
        env.update(extra)
        return env

    def test_cluster_signs_in_with_its_own_clients(self):
        self.seed_outputs(CLUSTER_STAGES)
        r = self.compose("wiring", EXAMPLES / "management-plane" / "cluster", self.handoff_env())
        self.assertEqual(r.returncode, 0, r.stderr)
        w = self.wiring("identity")
        self.assertEqual(w["authentication_mode"], "oidc")
        self.assertEqual(w["external_oidc"]["orchestration_client_id"], "orchestration-emea")
        self.assertEqual(w["external_oidc"]["connectors_client_id"], "connectors-emea")
        self.assertTrue(w["external_oidc"]["client_secrets_kms_key_arn"].startswith("arn:aws:kms:"))
        self.assertEqual(w["admin_claim_value"], "admin")

    def test_oidc_provider_without_cluster_id_rejected(self):
        env = self.handoff_env()
        del env["CLUSTER_ID"]
        self.assertFails(self.compose("wiring", EXAMPLES / "management-plane" / "cluster", env), "needs CLUSTER_ID")

    def test_unknown_cluster_id_rejected_with_the_known_ones(self):
        r = self.compose("wiring", EXAMPLES / "management-plane" / "cluster", self.handoff_env(CLUSTER_ID="latam"))
        self.assertFails(r, "CLUSTER_ID=latam is not one of the clusters", "apac, emea, main", "realm is imported once")

    def test_malformed_cluster_id_rejected(self):
        r = self.compose("wiring", EXAMPLES / "management-plane" / "cluster", self.handoff_env(CLUSTER_ID="EMEA_1"))
        self.assertFails(r, "must be lowercase")

    def test_registrations_dir_needs_cluster_id(self):
        r = self.compose("wiring", EXAMPLES / "greenfield", {"CLUSTER_REGISTRATIONS_DIR": str(self.tmp / "reg")})
        self.assertFails(r, "CLUSTER_REGISTRATIONS_DIR needs CLUSTER_ID")

    def test_hub_connects_to_every_registered_cluster(self):
        work = self.tmp / "mgmt"
        self.seed_outputs(MANAGEMENT_STAGES[:-1], work)
        reg = self.tmp / "reg"
        reg.mkdir()
        registration = json.loads((FIXTURES / "camunda.outputs.json").read_text())["cluster_registration"]["value"]
        for cid in ("emea", "apac"):
            (reg / f"{cid}.json").write_text(json.dumps(registration))
        r = self.compose("wiring", EXAMPLES / "management-plane",
                         {"PLAN": "management", "WORK_DIR": str(work), "CLUSTER_REGISTRATIONS_DIR": str(reg)})
        self.assertEqual(r.returncode, 0, r.stderr)
        clusters = self.wiring("hub", work)["clusters"]
        self.assertEqual(sorted(clusters), ["apac", "emea"])
        self.assertEqual(clusters["emea"]["version"], "8.11.0")

    def test_hub_without_registered_cluster_rejected(self):
        reg = self.tmp / "reg"
        reg.mkdir()
        r = self.compose("wiring", EXAMPLES / "management-plane",
                         {"PLAN": "management", "CLUSTER_REGISTRATIONS_DIR": str(reg)})
        self.assertFails(r, "no cluster is registered", "SKIP_STAGES=hub")

    def test_management_plane_without_hub_needs_no_cluster(self):
        reg = self.tmp / "reg"
        reg.mkdir()
        r = self.compose("wiring", EXAMPLES / "management-plane",
                         {"PLAN": "management", "CLUSTER_REGISTRATIONS_DIR": str(reg), "SKIP_STAGES": "hub"})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_management_plane_has_its_own_work_dir_and_state_keys(self):
        stub = self.tmp / "bin"
        stub.mkdir()
        (stub / "terraform").write_text(STUB_TERRAFORM)
        (stub / "terraform").chmod(0o755)
        log = self.tmp / "terraform.log"
        env = {"PLAN": "management", "SKIP_STAGES": "hub", "TF_STATE_BUCKET": "b", "TF_STATE_REGION": "eu-west-1",
               "PATH": f"{stub}:{os.environ['PATH']}", "STUB_LOG": str(log), "FIXTURES": str(FIXTURES)}
        r = subprocess.run(["bash", str(COMPOSE), "apply", str(EXAMPLES / "management-plane")], check=False,
                           env={**{k: v for k, v in os.environ.items() if k not in ("WORK_DIR", "STATE_KEY_PREFIX")}, **env},
                           cwd=self.tmp, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.tmp / "debug" / "management" / "stages" / "network.outputs.json").is_file())
        self.assertIn("key=management/network/terraform.tfstate", log.read_text())


class RegistrationLifecycle(ComposeCase):
    def run_stubbed(self, action, env):
        stub = self.tmp / "bin"
        stub.mkdir(exist_ok=True)
        (stub / "terraform").write_text(STUB_TERRAFORM)
        (stub / "terraform").chmod(0o755)
        base = {"TF_STATE_BUCKET": "b", "TF_STATE_REGION": "eu-west-1", "PATH": f"{stub}:{os.environ['PATH']}",
                "STUB_LOG": str(self.tmp / "terraform.log"), "FIXTURES": str(FIXTURES)}
        return self.compose(action, EXAMPLES / "management-plane" / "cluster", {**base, **env})

    def test_outputs_file_skips_its_stage_without_skip_stages(self):
        # Running the stage anyway would create a VPC that no later stage uses.
        env = {"NETWORK_OUTPUTS_FILE": str(FIXTURES / "network.outputs.json"), "STATE_KEY_PREFIX": "emea/"}
        for action in ("apply", "destroy"):
            r = self.run_stubbed(action, env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("== network: skipped (NETWORK_OUTPUTS_FILE)", r.stdout)
        log = (self.tmp / "terraform.log").read_text()
        self.assertNotIn("/terraform/network", log)
        self.assertIn("key=emea/compute/terraform.tfstate", log)

    def test_saved_outputs_leave_out_sensitive_values(self):
        fixtures = self.tmp / "fixtures"
        shutil.copytree(FIXTURES, fixtures)
        camunda = json.loads((fixtures / "camunda.outputs.json").read_text())
        camunda["admin_user_password"] = {"sensitive": True, "value": "do-not-save-me"}
        (fixtures / "camunda.outputs.json").write_text(json.dumps(camunda))
        r = self.run_stubbed("apply", {"FIXTURES": str(fixtures), "CLUSTER_ID": "emea",
                                       "CLUSTER_REGISTRATIONS_DIR": str(self.tmp / "reg")})
        self.assertEqual(r.returncode, 0, r.stderr)
        saved = self.work / "stages" / "camunda.outputs.json"
        self.assertNotIn("do-not-save-me", saved.read_text())
        self.assertIn("cluster_registration", json.loads(saved.read_text()))
        self.assertEqual(saved.stat().st_mode & 0o077, 0, oct(saved.stat().st_mode))

    def test_apply_registers_and_destroy_unregisters(self):
        reg = self.tmp / "reg"
        env = {"CLUSTER_ID": "emea", "CLUSTER_REGISTRATIONS_DIR": str(reg),
               "OIDC_PROVIDER_OUTPUTS_FILE": str(FIXTURES / "oidc-provider.outputs.json"), "STATE_KEY_PREFIX": "emea/"}
        r = self.run_stubbed("apply", env)
        self.assertEqual(r.returncode, 0, r.stderr)
        registration = json.loads((reg / "emea.json").read_text())
        self.assertEqual(set(registration), {"version", "rest_url", "grpc_url", "readiness_url"})
        self.assertIn("key=emea/camunda/terraform.tfstate", (self.tmp / "terraform.log").read_text())

        r = self.run_stubbed("destroy", env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((reg / "emea.json").exists())


if __name__ == "__main__":
    unittest.main()
