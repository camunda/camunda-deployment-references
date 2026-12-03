"""Unit and regression tests of bundle.py. No Helm, cluster or network needed:

    python3 -m unittest discover -s generic/kubernetes/production-bundles/tools -p 'test_*.py'
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import bundle
import yaml

EXAMPLE = bundle.CATALOG_DIR / "examples" / "eks-single-region"

# The choices of the EKS example; tests change one answer at a time.
BASE = {
    "platform": "eks", "regions": "1", "storage": "search", "signIn": "keycloak", "tls": "https",
    "connect": "yes", "analyze": "yes", "design": "yes", "managementPlane": "hub",
    "retention": "weeks", "backup": "none",
}
DUAL = {
    "platform": "eks", "regions": "2", "storage": "search", "signIn": "builtin", "tls": "http",
    "connect": "yes", "analyze": "no", "design": "no", "managementPlane": "none",
    "retention": "weeks", "backup": "create",
}


def files_of(values: dict, path: str) -> list[str]:
    return [item["file"] for item in bundle.get_path(values, path) or []]


def helm_merge(dst, src):
    """What Helm does with two -f files: maps merge, everything else (lists included) is replaced."""
    if isinstance(dst, dict) and isinstance(src, dict):
        out = dict(dst)
        for key, value in src.items():
            out[key] = helm_merge(dst[key], value) if key in dst else value
        return out
    return src


class CatalogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = bundle.load_catalog()

    def test_catalog_passes_its_checks(self):
        errors, _ = bundle.check()
        self.assertEqual(errors, [])

    def test_schema_rejects_unknown_keys_and_bad_digests(self):
        schema = json.loads(bundle.SCHEMA_PATH.read_text())
        data = copy.deepcopy(self.catalog.data)
        data["images"][0]["digest"] = "sha256:short"
        data["targets"][0]["surprise"] = True
        errors = bundle.schema_errors(data, schema, schema)
        self.assertTrue(any("digest" in e for e in errors), errors)
        self.assertTrue(any("unknown key surprise" in e for e in errors), errors)

    def test_layer_boundaries_are_enforced(self):
        catalog = copy.deepcopy(self.catalog)
        layer = catalog.layers["components/hub"]["content"]
        layer["orchestration"] = {
            "enabled": True,
            "extraConfiguration": [{"file": "x.yaml", "content": "a: 1"}],
            "env": [{"name": "SOME_PASSWORD", "value": "hunter2"}],
        }
        layer["global"] = {"topology": {"mode": "split"}}
        errors = "\n".join(bundle.check_catalog(catalog))
        self.assertIn("application configuration belongs in an appConfig fragment", errors)
        self.assertIn("component enablement comes from the `components` rules", errors)
        self.assertIn("credential in clear", errors)
        self.assertIn("split topologies are not generated", errors)

    def test_chart_pin_drift_in_the_working_tree_is_a_warning(self):
        # Renovate bumps build-camunda-chart.sh on its own: that must not fail every pull request.
        catalog = copy.deepcopy(self.catalog)
        catalog.data["chart"]["source"]["commit"] = "0" * 40
        self.assertFalse(any("pin-chart" in e for e in bundle.check_catalog(catalog)))
        self.assertTrue(any("pin-chart" in w for w in bundle.chart_pin_warnings(catalog)))

    def test_bundle_refuses_a_reference_commit_with_another_chart_pin(self):
        other = "1" * 40
        real_git, real_read = bundle.git, bundle.read_reference_file
        try:
            bundle.git = lambda *args: b"f" * 40 + b"\n" if args[0] == "rev-parse" else real_git(*args)
            bundle.read_reference_file = lambda ref, path, depth=0: (
                (f'_chart_default_git_ref="{other}"\n'.encode(), True, None)
                if path == bundle.CHART_BUILD_SCRIPT else real_read(ref, path, depth))
            with self.assertRaisesRegex(bundle.BundleError, f"builds chart commit {other}"):
                bundle.build_bundle(self.catalog, BASE, "some-ref", graph_version=2)
        finally:
            bundle.git, bundle.read_reference_file = real_git, real_read

    def test_retention_is_not_left_to_a_disabled_exporter(self):
        catalog = copy.deepcopy(self.catalog)
        dual = catalog.target("eks-dual-region")
        for release in dual["releases"]:
            release["appConfig"] = [{"fragment": "orchestration/no-camunda-exporter"}, {"fragment": "orchestration/retention-search"}]
        self.assertTrue(any("retention is ignored" in e for e in bundle.check_catalog(catalog)))


class MergeTest(unittest.TestCase):
    def test_name_keyed_lists_merge_by_name(self):
        overrides: list = []
        out = bundle.merge(
            {"env": [{"name": "A", "value": "1"}, {"name": "B", "value": "1"}]},
            {"env": [{"name": "B", "value": "2"}, {"name": "C", "value": "3"}]},
            "", "layer2", overrides,
        )
        self.assertEqual(out["env"], [{"name": "A", "value": "1"}, {"name": "B", "value": "2"}, {"name": "C", "value": "3"}])
        self.assertEqual(overrides, [{"path": "env[name=B].value", "by": "layer2", "change": "replaced"}])

    def test_other_lists_set_twice_are_refused(self):
        with self.assertRaisesRegex(bundle.BundleError, "Helm would replace this one"):
            bundle.merge({"a": {"users": ["admin"]}}, {"a": {"users": ["other"]}}, "", "layer2", [])
        self.assertEqual(bundle.merge({"a": ["x"]}, {"a": ["x"]}, "", "layer2", []), {"a": ["x"]})

    def test_type_changes_are_refused(self):
        with self.assertRaisesRegex(bundle.BundleError, "changes the type"):
            bundle.merge({"a": {"b": 1}}, {"a": "flat"}, "", "layer2", [])

    def test_conflicting_fragments_are_refused(self):
        bundle.merge_fragment({"a": {"b": 1}}, {"a": {"c": 2}}, "f.yaml", "f2")
        with self.assertRaisesRegex(bundle.BundleError, "conflicts"):
            bundle.merge_fragment({"a": {"b": 1}}, {"a": {"b": 2}}, "f.yaml", "f2")


class ExtraConfigurationRegressionTest(unittest.TestCase):
    """Helm replaces lists, so two overlays that each bring an extraConfiguration entry
    keep only the last one. The generator must keep every entry."""

    @classmethod
    def setUpClass(cls):
        cls.catalog = bundle.load_catalog()

    def test_helm_overlay_drops_entries(self):
        # The failure mode the generator exists to avoid, shown with two of the catalog's fragments.
        first = {"orchestration": {"extraConfiguration": [{"file": "orchestration-oidc.yaml", "content": "a: 1"}]}}
        second = {"orchestration": {"extraConfiguration": [{"file": "orchestration-retention.yaml", "content": "b: 1"}]}}
        merged = helm_merge(first, second)
        self.assertEqual(files_of(merged, "orchestration.extraConfiguration"), ["orchestration-retention.yaml"])

    def test_generated_values_keep_every_entry(self):
        plan = bundle.resolve(self.catalog, {**BASE, "storage": "rdbms", "analyze": "no"})
        values = plan.releases[0]["values"]
        self.assertEqual(
            files_of(values, "orchestration.extraConfiguration"),
            ["orchestration-camunda-exporter.yaml", "orchestration-oidc.yaml", "orchestration-retention.yaml"],
        )
        self.assertEqual(files_of(values, "camundaHub.restapi.extraConfiguration"), ["webmodeler-mail.yaml"])
        retention = yaml.safe_load(values["orchestration"]["extraConfiguration"][2]["content"])
        self.assertEqual(retention["camunda"]["data"]["secondary-storage"]["rdbms"]["history"]["default-history-ttl"], "${HISTORY_RETENTION_TTL}")

    def test_fragments_follow_the_choices(self):
        values = bundle.resolve(self.catalog, {**BASE, "tls": "http"}).releases[0]["values"]
        self.assertEqual(files_of(values, "orchestration.extraConfiguration"), ["orchestration-retention.yaml"])

    def test_fragment_of_a_disabled_component_is_dropped(self):
        values = bundle.resolve(self.catalog, {**BASE, "design": "no", "managementPlane": "identity", "analyze": "no"}).releases[0]["values"]
        self.assertEqual(values["camundaHub"], {"enabled": False})


class ResolveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = bundle.load_catalog()

    def refused(self, choices, pattern, **kwargs):
        with self.assertRaisesRegex(bundle.BundleError, pattern):
            bundle.resolve(self.catalog, choices, **kwargs)

    def test_components_follow_the_graph(self):
        plan = bundle.resolve(self.catalog, {**BASE, "analyze": "no", "connect": "no"})
        self.assertEqual(plan.components, {
            "orchestration-cluster": True, "connectors": False, "optimize": False,
            "management-identity": True, "hub": True,
        })
        values = plan.releases[0]["values"]
        self.assertEqual(values["optimize"], {"enabled": False})
        self.assertEqual(values["connectors"], {"enabled": False})
        self.assertNotIn("optimize", [i["component"] for i in plan.images])

    def test_graph_constraints(self):
        self.refused({**BASE, "managementPlane": "identity"}, "design-needs-hub")
        self.refused({**BASE, "storage": "rdbms"}, "optimize-needs-search")
        self.refused({**BASE, "signIn": "oidc", "tls": "http"}, "external-oidc-needs-https")

    def test_target_refusals(self):
        self.refused({**BASE, "backup": "create"}, "creates no backup bucket")
        self.refused({**DUAL, "tls": "https"}, "exposes no ingress")
        self.refused({**BASE, "platform": "rosa"}, "OpenShift Routes")
        self.refused({**BASE, "platform": "gke"}, "No reference architecture for Google Cloud")
        self.refused({**BASE, "platform": "aks", "storage": "rdbms"}, "Not curated")
        self.refused({k: v for k, v in BASE.items() if k != "retention"}, "missing choices: retention")

    def test_topologies(self):
        self.refused(BASE, "no reference architecture in this repository deploys", topology="split")
        self.refused(BASE, "is combined", topology="multi-cluster")
        self.assertEqual(bundle.resolve(self.catalog, BASE, topology="combined").topology, "combined")
        dual = bundle.resolve(self.catalog, DUAL)
        self.assertEqual(dual.topology, "multi-cluster")
        self.assertEqual([(r["id"], r["namespace"], r["kubeContext"]) for r in dual.releases],
                         [("region-0", "camunda-london", "cluster-london"), ("region-1", "camunda-paris", "cluster-paris")])
        zones = [r["values"]["orchestration"]["partitioning"] for r in dual.releases]
        self.assertEqual(zones, [{"numberOfZones": 2, "zoneIndex": 0}, {"numberOfZones": 2, "zoneIndex": 1}])
        # Retention goes to both regions' exporters: the built-in exporter is off.
        for release in dual.releases:
            item = next(i for i in release["values"]["orchestration"]["extraConfiguration"] if i["file"] == "orchestration-retention.yaml")
            config = yaml.safe_load(item["content"])["camunda"]["data"]
            self.assertNotIn("secondary-storage", config)
            exporters = config["exporters"]
            self.assertEqual(sorted(exporters), ["camundaregion0", "camundaregion1"])
            for exporter in exporters.values():
                self.assertEqual(exporter["args"]["history"]["retention"],
                                 {"enabled": True, "minimumAge": "${HISTORY_RETENTION_MINIMUM_AGE}"})
            env = {e["name"] for e in release["values"]["orchestration"]["env"]}
            self.assertTrue({"CAMUNDA_DATA_EXPORTERS_CAMUNDAREGION0_CLASSNAME", "CAMUNDA_DATA_EXPORTERS_CAMUNDAREGION1_CLASSNAME"} <= env)

    def test_external_oidc_with_hub(self):
        plan = bundle.resolve(self.catalog, {**BASE, "signIn": "oidc"})
        values = plan.releases[0]["values"]
        # Pusher keys from a Secret, whatever the sign-in: generated ones change on every upgrade.
        self.assertEqual(values["camundaHub"]["restapi"]["pusher"]["secret"]["existingSecretKey"], "hub-pusher-app-secret")
        # Audiences are application configuration, complete because Spring replaces lists.
        self.assertNotIn("backwardsCompatibleAudiences", values["orchestration"]["security"]["authentication"]["oidc"])
        item = next(i for i in values["orchestration"]["extraConfiguration"] if i["file"] == "orchestration-oidc-audiences.yaml")
        audiences = yaml.safe_load(item["content"])["camunda"]["security"]["authentication"]["oidc"]["audiences"]
        self.assertEqual(audiences, ["${CONNECTORS_CLIENT_ID}", "${ORCHESTRATION_CLIENT_ID}", "${RESOURCE_SERVER_IDENTIFIER}", "${WEBMODELER_API_CLIENT_ID}"])
        secret = next(s for s in plan.secrets if s["name"] == "identity-secret-for-components")
        self.assertIn("create-oidc-secrets.sh", secret["createdBy"])
        self.assertIn("hub-pusher-app-key", secret["keys"])
        without_hub = bundle.resolve(self.catalog, {**BASE, "signIn": "oidc", "design": "no", "managementPlane": "identity"})
        item = next(i for i in without_hub.releases[0]["values"]["orchestration"]["extraConfiguration"] if i["file"] == "orchestration-oidc-audiences.yaml")
        self.assertNotIn("WEBMODELER", item["content"])

    def test_graph_version_must_match_the_catalog(self):
        for version, pattern in ((3, "graph version 3, this catalog maps graph version 2"), (None, "no graphVersion"), ("2", "must be an integer, not str"), (2.0, "must be an integer, not float"), (True, "must be an integer, not bool")):
            with self.assertRaisesRegex(bundle.BundleError, pattern):
                bundle.build_bundle(self.catalog, BASE, None, graph_version=version)
        _, files = bundle.build_bundle(self.catalog, BASE, None, graph_version=2)
        self.assertEqual(json.loads(files["camunda-bundle.lock.json"][0])["graph"], {"version": 2, "docs": "next"})

    def test_graph_version_refusal_from_the_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            choices = Path(tmp) / "choices.yml"
            choices.write_text(yaml.safe_dump({"graphVersion": 3, "choices": BASE}))
            self.assertEqual(bundle.main(["values", "--choices", str(choices), "--out", str(Path(tmp) / "out")]), 2)
            self.assertFalse((Path(tmp) / "out").exists())

    def test_readme_notes_follow_the_choices(self):
        readme = lambda choices: bundle.build_bundle(self.catalog, choices, None, graph_version=2)[1]["README.md"][0].decode()
        keycloak, oidc = readme(BASE), readme({**BASE, "signIn": "oidc"})
        self.assertNotIn("Cognito", keycloak)
        self.assertIn("Cognito", oidc)
        for text in (keycloak, oidc):
            self.assertIn("Security: change these before production", text)
            self.assertIn("accepts anonymous requests", text)
            self.assertIn("EKS API endpoint is public", text)
            # The CIDR list is an argument of the upstream module call, not a variable of aws/modules/eks-cluster.
            self.assertIn("add `endpoint_public_access_cidrs` to the `module \"eks\"` call in aws/modules/eks-cluster/cluster.tf", text)
        self.assertNotIn("anonymous", readme({**BASE, "storage": "rdbms", "analyze": "no"}))
        # A private API endpoint untags the public subnets the ingress load balancer needs; without an ingress it does not matter.
        self.assertIn("`expose_public_elb = true`", keycloak)
        self.assertNotIn("expose_public_elb", readme({**BASE, "tls": "http"}))
        self.assertNotIn("expose_public_elb", readme(DUAL))

    def test_external_oidc_pins_the_username_claim(self):
        values = bundle.resolve(self.catalog, {**BASE, "signIn": "oidc"}).releases[0]["values"]
        claims = {i["file"]: yaml.safe_load(i["content"]) for i in values["orchestration"]["extraConfiguration"]}
        self.assertEqual(claims["orchestration-oidc-claims.yaml"]["camunda"]["security"]["authentication"]["oidc"]["username-claim"], "${OIDC_USERNAME_CLAIM}")
        hub = {i["file"]: yaml.safe_load(i["content"]) for i in values["camundaHub"]["restapi"]["extraConfiguration"]}
        self.assertEqual(hub["hub-user-id-claim.yaml"]["camunda"]["security"]["authentication"]["oidc"]["username-claim"], "${OIDC_USERNAME_CLAIM}")
        # camunda.identity.username-claim is Hub's display name, not the claim it identifies users by.
        self.assertFalse(any("identity" in yaml.safe_load(i["content"]).get("camunda", {}) for i in values["camundaHub"]["restapi"]["extraConfiguration"]))
        self.assertNotIn("usernameClaim", values["orchestration"]["security"]["authentication"]["oidc"])
        self.assertEqual(values["orchestration"]["security"]["initialization"]["defaultRoles"]["admin"]["users"], ["${OIDC_ADMIN_USERNAME}"])

    def test_username_claim_example_is_an_immutable_claim(self):
        # Hub keys accounts by this claim: a docs generator showing the example must not suggest a mutable one,
        # and `sub`, Hub's default, moves no existing account.
        placeholders = self.catalog.data["placeholders"]
        self.assertEqual(placeholders["OIDC_USERNAME_CLAIM"]["example"], "sub")
        self.assertNotIn("@", placeholders["OIDC_ADMIN_USERNAME"]["example"])
        self.assertIn("Avoid `email` and\n`preferred_username`".replace("\n", " "), placeholders["OIDC_USERNAME_CLAIM"]["description"])

    def test_secret_rows_name_each_creator_once(self):
        plan = bundle.resolve(self.catalog, BASE)
        secret = next(s for s in plan.secrets if s["name"] == "identity-secret-for-components")
        self.assertEqual(secret["createdBy"], "you")
        self.assertNotIn("identity-admin-client-token", secret["keys"])
        self.assertNotIn("/tests/", secret["note"])
        oidc = next(s for s in bundle.resolve(self.catalog, {**BASE, "signIn": "oidc"}).secrets if s["name"] == "identity-secret-for-components")
        self.assertTrue(oidc["createdBy"].startswith("generic/kubernetes/single-region/procedure/create-oidc-secrets.sh ("))

    def test_target_status_caps_the_bundle(self):
        plan = bundle.resolve(self.catalog, BASE)
        self.assertEqual(plan.support["targetStatus"], "reference")
        self.assertNotEqual(plan.support["status"], "validated")

    def test_every_accepted_combination_resolves_cleanly(self):
        result = bundle.matrix(self.catalog)
        counts = {t["id"]: len(t["accepted"]) for t in result["targets"]}
        self.assertEqual(counts, {"eks-single-region": 72, "eks-single-region-rdbms": 36, "eks-dual-region": 2, "aks-single-region": 72})
        for target in result["targets"]:
            for item in target["accepted"]:
                plan = bundle.resolve(self.catalog, item["choices"])
                for release in plan.releases:
                    self.assertEqual(bundle.literal_secrets(release["values"]), [])
                    # Each extraConfiguration file appears once per component.
                    for path, key, child, _ in bundle.walk(release["values"]):
                        if key == "extraConfiguration":
                            names = [i["file"] for i in child]
                            self.assertEqual(len(names), len(set(names)), (item["choices"], path))


@unittest.skipUnless(shutil.which("envsubst") and shutil.which("bash"), "needs bash and envsubst")
class DeployScriptTest(unittest.TestCase):
    """Run the generated deploy-helm.sh against a stub `helm`: no cluster involved."""

    def test_placeholders_are_substituted_before_install(self):
        catalog = bundle.load_catalog()
        _, files = bundle.build_bundle(catalog, BASE, None, graph_version=2)
        lock = json.loads(files["camunda-bundle.lock.json"][0])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle.write_dir(root / "bundle", files)
            (root / "chart").mkdir()
            (root / "chart" / "Chart.yaml").write_text(f"version: {catalog.data['chart']['version']}\n")
            (root / "bin").mkdir()
            (root / "bin" / "helm").write_text(f'#!/bin/bash\necho "$*" >>"{root}/helm.calls"\n')
            (root / "bin" / "helm").chmod(0o755)
            env = {"PATH": f"{root}/bin:{os.environ['PATH']}"}
            run = subprocess.run(["bash", str(root / "bundle" / "deploy-helm.sh"), str(root / "chart")],
                                 env=env, capture_output=True, text=True, check=False)
            self.assertNotEqual(run.returncode, 0)
            self.assertIn("export these placeholders first", run.stderr)

            env.update({item["name"]: item["example"] for item in lock["placeholders"]})
            run = subprocess.run(["bash", str(root / "bundle" / "deploy-helm.sh"), str(root / "chart")],
                                 env=env, capture_output=True, text=True, check=False)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            values = (root / "bundle" / "generated" / "camunda.values.yml").read_text()
            self.assertNotIn("${", values)
            self.assertEqual(yaml.safe_load(values)["global"]["host"], "camunda.example.com")
            self.assertIn("upgrade --install camunda", (root / "helm.calls").read_text())


@unittest.skipUnless(shutil.which("envsubst") and shutil.which("bash") and shutil.which("git"), "needs bash, envsubst and git")
class DeployChartCheckTest(unittest.TestCase):
    """deploy-helm.sh installs the chart of the lock's git tree, and only the explicit override installs another."""

    def run_deploy(self, root: Path, chart: Path, **extra: str) -> subprocess.CompletedProcess:
        env = {"PATH": self.path, **{i["name"]: i["example"] for i in self.lock["placeholders"]}, **extra}
        return subprocess.run(["bash", str(root / "bundle" / "deploy-helm.sh"), str(chart)], env=env, capture_output=True, text=True, check=False)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        # A git checkout laid out like the one build-camunda-chart.sh leaves.
        checkout, self.chart = self.root / "helm", self.root / "helm" / "charts" / "camunda-platform-8.11"
        self.chart.mkdir(parents=True)
        catalog = bundle.load_catalog()
        (self.chart / "Chart.yaml").write_text(f"version: {catalog.data['chart']['version']}\n")
        git = ["git", "-C", str(checkout), "-c", "user.name=test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false"]
        # A git hook or `rebase --exec` exports GIT_DIR and GIT_INDEX_FILE: drop them, or these commands would
        # write to the repository under test instead of the scratch checkout.
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        quiet = {"capture_output": True, "env": {**env, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}}
        subprocess.run(["git", "init", "-q", str(checkout)], check=True, **quiet)
        subprocess.run([*git, "add", "."], check=True, **quiet)
        subprocess.run([*git, "commit", "-q", "--no-verify", "-m", "chart"], check=True, **quiet)
        tree = subprocess.run([*git, "rev-parse", "HEAD:charts/camunda-platform-8.11"], text=True, check=True, **quiet).stdout.strip()
        self.catalog = copy.deepcopy(catalog)
        self.catalog.data["chart"]["source"]["tree"] = tree
        _, files = bundle.build_bundle(self.catalog, BASE, None, graph_version=2)
        self.lock = json.loads(files["camunda-bundle.lock.json"][0])
        bundle.write_dir(self.root / "bundle", files)
        (self.root / "bin").mkdir()
        (self.root / "bin" / "helm").write_text(f'#!/bin/bash\necho "$*" >>"{self.root}/helm.calls"\n')
        (self.root / "bin" / "helm").chmod(0o755)
        self.path = f"{self.root}/bin:{os.environ['PATH']}"

    def test_the_pinned_tree_installs(self):
        # Untracked files are what `helm dependency update` adds; they are not the chart's source.
        (self.chart / "charts").mkdir()
        (self.chart / "charts" / "common-1.0.0.tgz").write_bytes(b"dependency")
        run = self.run_deploy(self.root, self.chart)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertNotIn("WARN", run.stderr)

    def test_local_changes_are_refused(self):
        (self.chart / "Chart.yaml").write_text((self.chart / "Chart.yaml").read_text() + "# edited\n")
        run = self.run_deploy(self.root, self.chart)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("or has local changes", run.stderr)
        self.assertFalse((self.root / "helm.calls").exists())

    def test_another_tree_needs_the_override(self):
        (self.root / "bundle" / "deploy-helm.sh").write_text(
            (self.root / "bundle" / "deploy-helm.sh").read_text().replace(self.lock["chart"]["source"]["tree"], "0" * 40))
        run = self.run_deploy(self.root, self.chart)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("CAMUNDA_BUNDLE_ALLOW_OTHER_CHART=true", run.stderr)
        self.assertFalse((self.root / "helm.calls").exists())
        run = self.run_deploy(self.root, self.chart, CAMUNDA_BUNDLE_ALLOW_OTHER_CHART="true")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("WARN: ", run.stderr)
        self.assertIn("upgrade --install camunda", (self.root / "helm.calls").read_text())

    def test_a_chart_outside_git_is_checked_by_version_only(self):
        plain = self.root / "plain"
        plain.mkdir()
        shutil.copy(self.chart / "Chart.yaml", plain / "Chart.yaml")
        run = self.run_deploy(self.root, plain, GIT_CEILING_DIRECTORIES=str(self.root))
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("is not a git checkout: only its version was checked", run.stderr)

    def test_the_lock_tree_is_the_one_checked(self):
        script = (self.root / "bundle" / "deploy-helm.sh").read_text()
        self.assertIn(f'chart_tree="{self.lock["chart"]["source"]["tree"]}"', script)


class ExampleTest(unittest.TestCase):
    """The committed EKS example is exactly what the generator writes, `reference/` aside."""

    def test_every_bundle_carries_the_chart_build_script(self):
        lock = json.loads((EXAMPLE / "bundle" / "camunda-bundle.lock.json").read_text())
        commit = lock["reference"]["commit"]
        if subprocess.run(["git", "-C", str(bundle.REPO_ROOT), "cat-file", "-e", f"{commit}^{{commit}}"], capture_output=True, check=False).returncode:
            self.skipTest(f"reference commit {commit} not in this clone (shallow checkout)")
        _, files = bundle.build_bundle(bundle.load_catalog(), DUAL, commit, graph_version=2)
        self.assertIn(f"reference/{bundle.CHART_BUILD_SCRIPT}", files)
        self.assertIn("fixed namespace and kube context", files["README.md"][0].decode())

    def test_example_is_up_to_date(self):
        lock = json.loads((EXAMPLE / "bundle" / "camunda-bundle.lock.json").read_text())
        commit = lock["reference"]["commit"]
        if subprocess.run(["git", "-C", str(bundle.REPO_ROOT), "cat-file", "-e", f"{commit}^{{commit}}"], capture_output=True, check=False).returncode:
            self.skipTest(f"reference commit {commit} not in this clone (shallow checkout)")
        choices, topology, graph_version = bundle.read_choices(EXAMPLE / "choices.yml")
        _, files = bundle.build_bundle(bundle.load_catalog(), choices, commit, topology, graph_version=graph_version)
        committed = sorted(p.relative_to(EXAMPLE / "bundle").as_posix() for p in (EXAMPLE / "bundle").rglob("*") if p.is_file())
        self.assertEqual(committed, sorted(p for p in files if not p.startswith("reference/")))
        for path in committed:
            self.assertEqual((EXAMPLE / "bundle" / path).read_bytes(), files[path][0],
                             f"{path} is stale: run the command in examples/eks-single-region/README.md")


if __name__ == "__main__":
    unittest.main()
