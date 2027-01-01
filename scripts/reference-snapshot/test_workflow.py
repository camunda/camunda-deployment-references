"""The release workflow is the signer release.py names, with the trigger, permissions and step order it relies on."""

import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import release

try:
    import yaml
except ImportError:  # validate.sh requires PyYAML, so CI always runs these tests
    yaml = None

ENVIRONMENT = "reference-release"
INPUTS = {"bundles", "zip-sha256", "manifest-sha256", "sums-sha256"}


@unittest.skipIf(yaml is None, "PyYAML not installed")
class ReleaseWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = release.REPO / release.SIGNER_WORKFLOW
        cls.workflow = yaml.safe_load(cls.path.read_text())
        cls.jobs = cls.workflow["jobs"]
        cls.steps = cls.jobs["release"]["steps"]

    def step(self, pattern):
        """Index of the one step whose `uses` or `run` matches pattern."""
        found = [i for i, s in enumerate(self.steps) if re.search(pattern, s.get("uses", "") + s.get("run", ""))]
        self.assertEqual(len(found), 1, pattern)
        return found[0]

    def test_signer_workflow_is_this_file(self):
        self.assertTrue(self.path.is_file(), f"SIGNER_WORKFLOW {release.SIGNER_WORKFLOW} is not in the repository")
        self.assertTrue(release.SIGNER_WORKFLOW.startswith(".github/workflows/"))

    def test_dispatched_by_hand_on_a_tag_with_the_expectations(self):
        on = self.workflow.get("on", self.workflow.get(True))  # PyYAML reads the key `on` as True
        self.assertEqual(set(on), {"workflow_dispatch"})
        inputs = on["workflow_dispatch"]["inputs"]
        self.assertEqual(set(inputs), INPUTS)
        self.assertTrue(all(i["required"] for i in inputs.values()))
        for job in self.jobs.values():
            self.assertEqual(job["if"], "github.ref_type == 'tag'")
        self.assertIs(self.workflow["concurrency"]["cancel-in-progress"], False)

    def test_least_privilege(self):
        self.assertEqual(self.workflow["permissions"], {})
        self.assertEqual(self.jobs["release"]["permissions"], {"contents": "write", "id-token": "write", "attestations": "write"})
        for name, job in self.jobs.items():
            if name != "release":
                self.assertEqual(job["permissions"], {}, name)

    def test_only_the_release_job_names_the_environment_after_the_check(self):
        self.assertEqual(self.jobs["release"]["environment"], ENVIRONMENT)
        self.assertEqual(self.jobs["release"]["needs"], "environment")
        self.assertNotIn("environment", self.jobs["environment"], "a job naming a missing environment creates it, unprotected")
        self.assertEqual(self.jobs["environment"]["steps"][0]["env"]["ENVIRONMENT"], ENVIRONMENT)

    def test_inputs_reach_the_scripts_through_env_only(self):
        for job in self.jobs.values():
            for step in job["steps"]:
                self.assertNotIn("${{", step.get("run", ""), "no expression is expanded into a script")
        self.assertEqual({v for v in self.jobs["release"]["env"].values()}, {f"${{{{ inputs.{i} }}}}" for i in INPUTS})

    def test_actions_are_pinned_by_commit_and_restore_no_cache(self):
        for job in self.jobs.values():
            for step in job["steps"]:
                if "uses" in step:
                    self.assertRegex(step["uses"], r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$")
                    self.assertNotIn("cache", step.get("with", {}))
        self.assertIs(self.steps[self.step(r"^actions/setup-node@")]["with"]["package-manager-cache"], False)

    def test_build_attest_verify_then_upload_a_draft(self):
        order = [self.step(r"release\.py build dist "), self.step(r"^actions/attest@"),
                 self.step(r"release\.py verify-provenance dist .*--run$"), self.step(r"release\.py publish dist .*--publish --resume$")]
        self.assertEqual(order, sorted(order))
        self.assertEqual(self.steps[order[1]]["with"], {"subject-checksums": "dist/SHA256SUMS"})
        self.assertEqual(order[-1], len(self.steps) - 1, "nothing runs after the draft upload")


if __name__ == "__main__":
    unittest.main()
