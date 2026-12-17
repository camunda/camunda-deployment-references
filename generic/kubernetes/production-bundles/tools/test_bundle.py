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
EXAMPLES = sorted(p.parent for p in (bundle.CATALOG_DIR / "examples").glob("*/choices.yml"))

# The choices of the EKS example; tests change one answer at a time.
BASE = {
    "platform": "eks", "regions": "1", "storage": "search", "signIn": "keycloak", "tls": "https",
    "connect": "yes", "analyze": "yes", "design": "yes", "managementPlane": "hub",
    "retention": "weeks", "backup": "none",
}
MULTI = {
    "platform": "eks", "regions": "3", "storage": "rdbms", "signIn": "builtin", "tls": "http",
    "connect": "yes", "analyze": "no", "design": "no", "managementPlane": "none",
    "retention": "weeks", "backup": "none",
}
# The default answer of every question of Find Your Architecture (camunda-docs, GuidedDeployment/model.js):
# process automation only, built-in sign-in, no management plane, plain HTTP.
DEFAULTS = {
    "platform": "eks", "regions": "1", "storage": "search", "signIn": "builtin", "tls": "http",
    "connect": "no", "analyze": "no", "design": "no", "managementPlane": "none",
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

    def test_unknown_option_statuses_and_constraint_conditions_are_refused(self):
        # Every option of every target, whether or not the target has constraints of its own.
        for target_id, key in (("eks-dual-region", "signIn"), ("eks-single-region", "signIn"), ("eks-single-region", "backup")):
            with self.subTest(target=target_id, key=key):
                catalog = copy.deepcopy(self.catalog)
                options = catalog.target(target_id)["options"][key]
                options[next(iter(options))] = "bogus"
                self.assertTrue(any(f"target {target_id}: {key}=" in e and "unknown status bogus" in e
                                    for e in bundle.check_catalog(catalog)))
        catalog = copy.deepcopy(self.catalog)
        catalog.target("eks-single-region")["constraints"][0]["require"] = {"signIn": ["nobody"]}
        self.assertIn("target eks-single-region constraint management-plane-none-needs-builtin-sign-in: unknown option signIn=nobody",
                      bundle.check_catalog(catalog))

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

    def test_runtime_dollars_and_mounted_key_files(self):
        # `$(` and lower-case shell variables reach the container untouched by envsubst; any other `$` is refused.
        self.assertEqual(bundle.bare_dollars({"a": "$(K8S_NAME).x", "b": "$(( $(date +%s) + 1 ))", "c": 'echo "$host"', "d": "${CAMUNDA_DOMAIN}"}), [])
        for text in ("${timeout:-720}", "$HOME", "${X:-1}", "cost: 5$"):
            self.assertEqual(bundle.bare_dollars({"a": text}), [text])
        # An env value that is the mountPath of a volume names a key file mounted from a Secret.
        mounted = {"env": [{"name": "SSL_CERTIFICATEPRIVATEKEY", "value": "/certs/tls.key"}],
                   "extraVolumeMounts": [{"name": "key", "mountPath": "/certs/tls.key"}]}
        self.assertEqual(bundle.literal_secrets(mounted), [])
        self.assertEqual(bundle.literal_secrets({"env": [{"name": "SSL_CERTIFICATEPRIVATEKEY", "value": "/certs/tls.key"}]}), ["env[name=SSL_CERTIFICATEPRIVATEKEY]"])
        # The Route annotation names a Secret; any other annotation ending in `secret` is a credential.
        self.assertEqual(bundle.literal_secrets({"annotations": {"route.openshift.io/destination-ca-certificate-secret": "cert"}}), [])
        self.assertEqual(bundle.literal_secrets({"annotations": {"example.com/client-secret": "s3cr3t"}}), ["annotations.example.com/client-secret"])

    def test_only_the_pinned_image_runs_in_init_containers(self):
        catalog = copy.deepcopy(self.catalog)
        layer = catalog.layers["topology/eks-multi-region"]["content"]
        self.assertEqual(layer["orchestration"]["initContainers"][0]["image"], bundle.ORCHESTRATION_IMAGE_TEMPLATE)
        self.assertEqual(bundle.check_catalog(catalog), [])
        layer["orchestration"]["initContainers"][0]["image"] = "busybox:latest"
        self.assertTrue(any("images are pinned by the catalog" in e for e in bundle.check_catalog(catalog)))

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
        self.refused({**BASE, "platform": "rosa", "regions": "3"}, "No OpenShift reference spans three regions")
        self.refused({**BASE, "platform": "gke", "regions": "2"}, "No Google Cloud reference spans several regions")
        self.refused({**BASE, "platform": "aks", "regions": "3"}, "No Azure reference spans several regions")
        self.refused({**DUAL, "storage": "rdbms"}, "Dual-region deployments support Elasticsearch only")
        self.refused({**DUAL, "platform": "rosa", "storage": "rdbms"}, "Dual-region deployments support Elasticsearch only")
        self.refused({**MULTI, "storage": "search"}, "shares one relational database")
        self.refused({**BASE, "platform": "ecs"}, "not Kubernetes")
        self.refused({**MULTI, "signIn": "keycloak"}, "basic authentication only")
        self.refused({**BASE, "managementPlane": "none", "design": "no", "analyze": "no"},
                     "management-plane-none-needs-builtin-sign-in on eks-single-region")
        self.refused({**DEFAULTS, "tls": "https"}, "builtin-sign-in-needs-port-forward on eks-single-region")
        self.refused({**BASE, "platform": "rosa", "storage": "rdbms"}, "optimize-needs-search")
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
        self.assertEqual(counts, {
            "eks-single-region": 76, "eks-single-region-rdbms": 40, "eks-dual-region": 4, "eks-multi-region-rdbms": 4,
            "aks-single-region": 76, "aks-single-region-rdbms": 40,
            "rosa-single-region": 76, "rosa-single-region-rdbms": 40, "rosa-dual-region": 4,
            "gke-single-region": 76, "gke-single-region-rdbms": 40,
        })
        # Every target names its provider, and every provider of the graph has at least one target.
        self.assertEqual({t["provider"] for t in self.catalog.data["targets"]}, {"aws", "azure", "gcp"})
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


class DefaultAnswersTest(unittest.TestCase):
    """Keeping every default answer of the docs ends in a bundle on every Kubernetes target."""

    @classmethod
    def setUpClass(cls):
        cls.catalog = bundle.load_catalog()

    def targets(self):
        for target in self.catalog.data["targets"]:
            match = {key: values[0] for key, values in target["match"].items()}
            yield target["id"], {**DEFAULTS, **match, "backup": next(iter(target["options"]["backup"]))}

    def test_every_target_has_a_default_bundle(self):
        for target_id, choices in self.targets():
            with self.subTest(target=target_id):
                plan = bundle.resolve(self.catalog, choices)
                self.assertEqual(plan.target["id"], target_id)
                self.assertEqual({c for c, on in plan.components.items() if on}, {"orchestration-cluster"})
                for release in plan.releases:
                    values = release["values"]
                    self.assertEqual(values["global"]["security"]["authentication"]["method"], "basic")
                    self.assertFalse(values["global"]["identity"]["auth"]["enabled"])
                    for root in ("connectors", "identity", "camundaHub", "optimize"):
                        self.assertEqual(values[root], {"enabled": False}, root)
                    self.assertNotIn("keycloak", json.dumps(values).lower())
                self.assertNotIn("Connectors configuration", " ".join(plan.support["securityNotes"]))
                self.assertIn("`demo`/`demo`", " ".join(plan.support["securityNotes"]))

    def test_single_region_built_in_sign_in_needs_no_management_secret(self):
        for target_id, choices in self.targets():
            if self.catalog.target(target_id)["topology"] != "combined":
                continue
            with self.subTest(target=target_id):
                plan = bundle.resolve(self.catalog, {**choices, "connect": "yes"})
                self.assertTrue(plan.components["connectors"])
                names = {s["name"] for s in plan.secrets}
                self.assertFalse(names & {"identity-secret-for-components", "keycloak-initial-admin", "identity-postgres-secret",
                                          "webmodeler-postgres-secret", "webmodeler-secret", "pg-identity-secret", "pg-hub-secret"})
                self.assertFalse({p["name"] for p in plan.placeholders} & {"DB_IDENTITY_NAME", "DB_WEBMODELER_NAME", "CAMUNDA_DOMAIN"})
                self.assertEqual(plan.support["options"]["signIn"]["status"], "product")
                self.assertTrue(any("Built-in sign-in without a management plane" in n for n in plan.support["notes"]))

    def test_existing_choice_sets_keep_their_values(self):
        # The new options add bundles: a choice set accepted before resolves to the same values.
        plan = bundle.resolve(self.catalog, BASE)
        self.assertNotIn("identity/builtin", plan.releases[0]["layers"])
        self.assertEqual(plan.releases[0]["values"]["global"]["security"]["authentication"]["method"], "oidc")
        dual = bundle.resolve(self.catalog, DUAL)
        self.assertTrue(dual.components["connectors"])
        self.assertIn("Connectors configuration", " ".join(dual.support["securityNotes"]))


class ProviderTargetTest(unittest.TestCase):
    """What each provider's targets add on top of the EKS layers."""

    @classmethod
    def setUpClass(cls):
        cls.catalog = bundle.load_catalog()

    def resolve(self, **changes):
        return bundle.resolve(self.catalog, {**BASE, **changes})

    def test_multi_region_releases_form_one_zone_aware_cluster(self):
        plan = bundle.resolve(self.catalog, MULTI)
        self.assertEqual(plan.target["id"], "eks-multi-region-rdbms")
        self.assertEqual([(r["id"], r["namespace"], r["kubeContext"]) for r in plan.releases],
                         [("region-0", "camunda", "cluster-london"), ("region-1", "camunda", "cluster-paris"), ("region-2", "camunda", "cluster-zurich")])
        partitioning = [r["values"]["orchestration"]["partitioning"] for r in plan.releases]
        self.assertEqual([p["zone"] for p in partitioning], ["london", "paris", "zurich"])
        # One topology, described identically in every region; no zone holds half the replicas.
        self.assertEqual(len({json.dumps(p["zones"]) for p in partitioning}), 1)
        replicas = [z["numberOfReplicas"] for z in partitioning[0]["zones"]]
        self.assertEqual(sum(replicas), int(plan.releases[0]["values"]["orchestration"]["replicationFactor"]))
        self.assertTrue(all(2 * r < sum(replicas) for r in replicas))
        for release, zone in zip(plan.releases, ["london", "paris", "zurich"]):
            orchestration = release["values"]["orchestration"]
            env = {e["name"]: e.get("value") for e in orchestration["env"]}
            self.assertEqual(env["CAMUNDA_CLUSTER_NETWORK_ADVERTISEDHOST"], f"$(K8S_NAME).{zone}.camunda-zeebe-{zone}.camunda.svc.clusterset.local.")
            self.assertEqual(orchestration["initContainers"][0]["image"], bundle.ORCHESTRATION_IMAGE_TEMPLATE)
            self.assertNotIn("logLevel", orchestration)
            self.assertEqual(orchestration["data"]["secondaryStorage"]["rdbms"]["url"], "${CAMUNDA_RDBMS_URL}")
            self.assertEqual(release["values"]["global"]["security"]["authentication"]["method"], "basic")
        self.assertEqual([s["name"] for s in plan.secrets], ["camunda-rdbms-secret"])
        self.assertIn("demo", " ".join(plan.support["securityNotes"]))
        self.assertTrue(any("EXPERIMENTAL" in n for n in plan.support["notes"]))

    def test_rosa_dual_region_follows_the_openshift_reference(self):
        plan = bundle.resolve(self.catalog, {**DUAL, "platform": "rosa"})
        self.assertEqual([(r["namespace"], r["kubeContext"]) for r in plan.releases],
                         [("camunda-cluster-region-0", "cluster-region-0"), ("camunda-cluster-region-1", "cluster-region-1")])
        for i, release in enumerate(plan.releases):
            values = release["values"]
            self.assertEqual(values["global"]["compatibility"]["openshift"]["adaptSecurityContext"], "force")
            self.assertEqual(values["orchestration"]["partitioning"], {"numberOfZones": 2, "zoneIndex": i})
            env = {e["name"]: e.get("value") for e in values["orchestration"]["env"]}
            # Region 0 is the ACM hub: Submariner knows it as `local-cluster`, whatever the cluster is called.
            cluster_id = "local-cluster" if i == 0 else "cluster-region-1"
            self.assertEqual(env["CAMUNDA_CLUSTER_NETWORK_ADVERTISEDHOST"],
                             f"$(K8S_NAME).{cluster_id}.camunda-zeebe.camunda-cluster-region-{i}.svc.clusterset.local")
        self.assertTrue(any("CLUSTER_0='local-cluster'" in n for n in plan.support["notes"]))
        self.assertIn("generic/openshift/dual-region/procedure/generate-zeebe-helm-values.sh",
                      {p["source"].get("script") for p in plan.placeholders})

    def test_rosa_single_region_uses_routes_and_operators(self):
        values = self.resolve(platform="rosa").releases[0]["values"]
        self.assertEqual(values["global"]["ingress"]["className"], "openshift-default")
        self.assertEqual(values["global"]["compatibility"]["openshift"]["adaptSecurityContext"], "force")
        grpc = values["orchestration"]["ingress"]["grpc"]
        self.assertEqual(grpc["tls"]["secretName"], "camunda-platform-router-tls")
        self.assertEqual(grpc["annotations"]["route.openshift.io/termination"], "reencrypt")
        self.assertEqual(values["identity"]["externalDatabase"]["host"], "pg-identity-rw")
        self.assertEqual(values["camundaHub"]["restapi"]["externalDatabase"]["host"], "pg-hub-rw")
        plan = self.resolve(platform="rosa")
        secrets = {s["name"]: s for s in plan.secrets}
        self.assertIn("camunda-platform-service-ca", secrets)
        # Secrets referenced as a whole (`secretName`) are listed too: the router certificate the gRPC Route carries.
        self.assertEqual(secrets["camunda-platform-router-tls"]["keys"], ["tls.crt", "tls.key"])
        self.assertIn("copy-router-tls-secret.sh", secrets["camunda-platform-router-tls"]["createdBy"])
        self.assertIn("camunda-platform-internal-service-certificate", secrets)
        # The steps of the reference CI, HTTP/2 on the IngressController first.
        routes = next(n for n in plan.support["notes"] if "OpenShift Routes" in n)
        self.assertLess(routes.index("enable-ingress-http2.sh"), routes.index("copy-router-tls-secret.sh"))
        no_domain = self.resolve(platform="rosa", tls="http").releases[0]["values"]
        self.assertNotIn("ingress", no_domain["global"])
        self.assertNotIn("camunda-platform-service-ca", [s["name"] for s in self.resolve(platform="rosa", tls="http").secrets])
        rdbms = self.resolve(platform="rosa", storage="rdbms", analyze="no")
        self.assertEqual(rdbms.target["id"], "rosa-single-region-rdbms")
        self.assertEqual(rdbms.releases[0]["values"]["orchestration"]["data"]["secondaryStorage"]["rdbms"]["url"], "jdbc:postgresql://pg-camunda-rw:5432/camunda")
        self.assertEqual(rdbms.support["options"]["tls"]["status"], "reference")
        # deploy.sh only creates pg-camunda when the filter names it.
        self.assertTrue(any("CLUSTER_FILTER=pg-camunda," in n for n in rdbms.support["notes"]))

    def test_tls_secrets_of_the_ingress_are_declared(self):
        for platform in ("eks", "aks", "gke"):
            names = {s["name"]: s for s in self.resolve(platform=platform).secrets}
            self.assertIn("cert-manager", names["camunda-c8-tls"]["createdBy"])
            self.assertIn("zeebe-c8-tls-grpc", names)
            self.assertNotIn("camunda-c8-tls", {s["name"] for s in self.resolve(platform=platform, tls="http").secrets})
        # `-` is the OpenShift Ingress Operator's certificate, not a Secret of the namespace.
        self.assertEqual(bundle.secret_refs({"tls": {"secretName": "-"}}), set())
        self.assertEqual(bundle.secret_refs({"tls": {"secretName": "x"}}), {("x", bundle.WHOLE_SECRET)})

    def test_aks_and_gke_rdbms_use_their_managed_postgresql(self):
        for platform, target, script in (
            ("aks", "aks-single-region-rdbms", "azure/kubernetes/aks-single-region-rdbms/procedure/vars-create-db.sh"),
            ("gke", "gke-single-region-rdbms", "gcp/kubernetes/gke-single-region-rdbms/procedure/vars-create-db.sh"),
        ):
            plan = self.resolve(platform=platform, storage="rdbms", analyze="no")
            self.assertEqual(plan.target["id"], target)
            rdbms = plan.releases[0]["values"]["orchestration"]["data"]["secondaryStorage"]["rdbms"]
            self.assertTrue(rdbms["url"].endswith("?sslmode=require"))
            self.assertEqual(rdbms["secret"]["existingSecret"], "orchestration-postgres-secret")
            self.assertEqual({p["source"].get("script") for p in plan.placeholders if p["name"].startswith("DB_")}, {script})
            self.assertEqual(plan.components["optimize"], False)

    def test_gke_is_a_reference_validated_offline_only(self):
        plan = self.resolve(platform="gke")
        self.assertEqual(plan.target["provider"], "gcp")
        self.assertEqual(plan.target["bundle"]["terraform"], ["gcp/kubernetes/gke-single-region/terraform/cluster"])
        self.assertNotIn("validated", {o["status"] for o in plan.support["options"].values()})
        self.assertTrue(any("validated offline only" in n for n in plan.support["notes"]))
        self.assertEqual(plan.releases[0]["values"]["global"]["ingress"]["className"], "contour")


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
    """Each committed example is exactly what the generator writes, `reference/` aside."""

    def test_there_is_an_example_per_provider(self):
        providers = set()
        for example in EXAMPLES:
            choices, _, _ = bundle.read_choices(example / "choices.yml")
            providers.add(bundle.select_target(bundle.load_catalog(), {k: str(v) for k, v in choices.items()})["provider"])
        self.assertEqual(providers, {"aws", "azure", "gcp"})

    def test_every_bundle_carries_the_chart_build_script(self):
        lock = json.loads((EXAMPLE / "bundle" / "camunda-bundle.lock.json").read_text())
        commit = lock["reference"]["commit"]
        if subprocess.run(["git", "-C", str(bundle.REPO_ROOT), "cat-file", "-e", f"{commit}^{{commit}}"], capture_output=True, check=False).returncode:
            self.skipTest(f"reference commit {commit} not in this clone (shallow checkout)")
        _, files = bundle.build_bundle(bundle.load_catalog(), DUAL, commit, graph_version=2)
        self.assertIn(f"reference/{bundle.CHART_BUILD_SCRIPT}", files)
        self.assertIn("fixed namespace and kube context", files["README.md"][0].decode())

    def test_examples_are_up_to_date(self):
        for example in EXAMPLES:
            with self.subTest(example=example.name):
                lock = json.loads((example / "bundle" / "camunda-bundle.lock.json").read_text())
                commit = lock["reference"]["commit"]
                if subprocess.run(["git", "-C", str(bundle.REPO_ROOT), "cat-file", "-e", f"{commit}^{{commit}}"], capture_output=True, check=False).returncode:
                    self.skipTest(f"reference commit {commit} not in this clone (shallow checkout)")
                choices, topology, graph_version = bundle.read_choices(example / "choices.yml")
                _, files = bundle.build_bundle(bundle.load_catalog(), choices, commit, topology, graph_version=graph_version)
                committed = sorted(p.relative_to(example / "bundle").as_posix() for p in (example / "bundle").rglob("*") if p.is_file())
                self.assertEqual(committed, sorted(p for p in files if not p.startswith("reference/")))
                for path in committed:
                    self.assertEqual((example / "bundle" / path).read_bytes(), files[path][0],
                                     f"{example.name}/bundle/{path} is stale: run tools/regenerate-examples.sh (examples/README.md)")

if __name__ == "__main__":
    unittest.main()
