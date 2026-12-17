#!/usr/bin/env python3
"""Generate production Helm values bundles from Find Your Architecture choices.

The catalog (../catalog.yml) maps graph choices to ordered values layers and to
application configuration fragments. This tool resolves one choice set against
it and writes final merged values: one file per Helm release, nothing left for
the reader to combine.

Merge semantics, and why they differ from the tools they come from:

- Maps merge key by key and a later layer wins on a scalar, as in Helm and in
  `deploy-camunda prepare-values` (camunda-platform-helm,
  scripts/deploy-camunda/deploy/merge.go, deepMergeMaps).
- Lists whose items all carry a `name` (env, volumes) merge by name, later
  layers overriding entries in place and appending new ones: the `mergeByName`
  rule of deploy-camunda.
- Any other list set by two layers to different values is an error. Helm
  replaces it, which silently drops the earlier entries; deploy-camunda and the
  reference procedures (`yq '. *+ load(...)'`) append it, which duplicates
  entries such as two `extraConfiguration` items for one file.
- A value changing type between layers is an error, where deploy-camunda lets
  the later layer win.
- `extraConfiguration` never comes from a layer. The generator builds it from
  the catalog fragments: fragments for one component and file are deep-merged,
  and two fragments disagreeing on a value is an error.
- A layer or fragment the catalog names must exist. deploy-camunda skips a
  missing layer file without a word.

Not reused from deploy-camunda: its CI scenario catalog (test clients,
credentials, development sizing), `imports:` expansion, environment
substitution at generation time (placeholders stay in the values and are
substituted at deploy time), and interactive prompts.

Commands:
  check          validate the catalog against schema/catalog.schema.json, its
                 layers and fragments, and the chart pin of build-camunda-chart.sh
  values         write the values of one choice set (no reference files)
  bundle         write a full bundle: values, reference Terraform and procedures
                 read from git at one commit, README, lock, optional zip
  contract       write the catalog with layers and fragments inlined, as JSON
  matrix         list every choice set each target accepts, with its support status
  verify-render  check `helm template` output against a bundle lock
  example-env    print `export NAME=example` lines for a bundle's placeholders
  pin-chart      rewrite the chart pin and image digests of the catalog from a
                 camunda-platform-helm checkout at the commit of build-camunda-chart.sh

Requires PyYAML.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import io
import itertools
import json
import posixpath
import re
import shlex
import subprocess
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
CATALOG_DIR = HERE.parent
REPO_ROOT = CATALOG_DIR.parents[2]
CATALOG_PATH = CATALOG_DIR / "catalog.yml"
CATALOG_REL = CATALOG_DIR.relative_to(REPO_ROOT).as_posix()
SCHEMA_PATH = CATALOG_DIR / "schema" / "catalog.schema.json"
CHART_BUILD_SCRIPT = "generic/kubernetes/single-region/procedure/build-camunda-chart.sh"
CHART_REF = re.compile(r'^_chart_default_git_ref="([0-9a-f]{40})"$', re.MULTILINE)

API_VERSION = "production-bundles.camunda.io/v1alpha1"
REFERENCE_REPOSITORY = "https://github.com/camunda/camunda-deployment-references"
GENERATOR = f"{CATALOG_REL}/tools/bundle.py"
STATUS_ORDER = ["validated", "reference", "product"]

# ${NAME}: the only form a placeholder may take. A bare $NAME is refused because
# envsubst would substitute it too.
PLACEHOLDER = re.compile(r"\$\{([A-Z][A-Z0-9_]*)\}")
# `$` forms envsubst leaves alone, whatever the placeholder list: `$(` (a Kubernetes
# dependent env var reference, or command substitution in a container's shell script) and
# `$name` in lower case (a shell variable of such a script). Every other `$`, `${` included,
# is refused, so the only `${` left after substitution is a placeholder that was not exported.
RUNTIME_DOLLAR = re.compile(r"\$(?=\(|[a-z_][a-z0-9_]*)")
# A key or env name that ends with one of these words holds a credential.
SECRET_WORD = re.compile(r"(password|secret|token|credentials?|private[-_]?key)$", re.IGNORECASE)
# Keys whose value names a Secret instead of holding a credential, the OpenShift Route annotation
# that names the Secret of the destination CA included.
SECRET_REF_KEYS = {"existingSecret", "existingSecretKey", "secretName", "route.openshift.io/destination-ca-certificate-secret"}
# Values a layer may not set: the generator owns them.
COMPONENT_ROOTS = ["orchestration", "connectors", "optimize", "identity", "camundaHub", "webModeler", "console"]
# The one image a layer may name: the chart renders orchestration.initContainers through `tpl`,
# so an init container can run the Orchestration Cluster image the catalog pins, digest included.
ORCHESTRATION_IMAGE_TEMPLATE = '{{ include "camundaPlatform.imageByParams" (dict "base" .Values.global "overlay" .Values.orchestration) }}'
INIT_CONTAINER_IMAGE = re.compile(r"^orchestration\.initContainers\[\d+\]\.image$")


class BundleError(Exception):
    """A choice set the catalog refuses, or a catalog that breaks its own rules."""


# --------------------------------------------------------------------------- YAML


class _Dumper(yaml.SafeDumper):
    """Block style, sequences indented under their key (yamllint `indent-sequences`).
    The directory is excluded from yamlfmt: generated files must stay byte-exact."""

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:
        return super().increase_indent(flow, False)


def _str_representer(dumper: yaml.SafeDumper, data: str) -> yaml.ScalarNode:
    if "\n" in data:
        return dumper.represent_scalar("tag:yaml.org,2002:str", data, style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", data)


_Dumper.add_representer(str, _str_representer)


def dump_yaml(data: Any, explicit_start: bool = True) -> str:
    return yaml.dump(
        data, Dumper=_Dumper, sort_keys=False, default_flow_style=False,
        allow_unicode=True, width=4096, explicit_start=explicit_start,
    )


def load_yaml_file(path: Path) -> Any:
    if not path.is_file():
        raise BundleError(f"{path.relative_to(REPO_ROOT) if path.is_relative_to(REPO_ROOT) else path}: file not found")
    with path.open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------- merge


def is_name_keyed(items: list) -> bool:
    return bool(items) and all(isinstance(item, dict) and isinstance(item.get("name"), str) for item in items)


def merge(dst: Any, src: Any, path: str, origin: str, overrides: list[dict]) -> Any:
    """Merge `src` (from layer `origin`) over `dst`. Returns the merged value."""
    if dst is None or src is None:
        if dst is not None and src is None:
            overrides.append({"path": path, "by": origin, "change": "cleared"})
        return copy.deepcopy(src)
    if isinstance(dst, dict) and isinstance(src, dict):
        out = dict(dst)
        for key, value in src.items():
            child = f"{path}.{key}" if path else str(key)
            out[key] = merge(dst[key], value, child, origin, overrides) if key in dst else copy.deepcopy(value)
        return out
    if isinstance(dst, list) and isinstance(src, list):
        if dst == src:
            return dst
        if is_name_keyed(dst) and is_name_keyed(src):
            out = list(dst)
            index = {item["name"]: i for i, item in enumerate(out)}
            for item in src:
                if item["name"] in index:
                    i = index[item["name"]]
                    out[i] = merge(out[i], item, f"{path}[name={item['name']}]", origin, overrides)
                else:
                    index[item["name"]] = len(out)
                    out.append(copy.deepcopy(item))
            return out
        if not dst:
            return copy.deepcopy(src)
        raise BundleError(
            f"{path}: layer {origin} sets a list that an earlier layer already set. Only lists of "
            "`name`-keyed items are merged; Helm would replace this one and drop the earlier items. "
            "Set it in one layer only."
        )
    if isinstance(dst, (dict, list)) or isinstance(src, (dict, list)):
        raise BundleError(f"{path}: layer {origin} changes the type of the value ({type(dst).__name__} to {type(src).__name__})")
    if dst != src:
        overrides.append({"path": path, "by": origin, "change": "replaced"})
    return src


def merge_fragment(dst: dict, src: dict, path: str, origin: str) -> dict:
    """Deep-merge application configuration; a disagreeing value is an error."""
    out = dict(dst)
    for key, value in src.items():
        child = f"{path}.{key}"
        if key not in out:
            out[key] = copy.deepcopy(value)
        elif isinstance(out[key], dict) and isinstance(value, dict):
            out[key] = merge_fragment(out[key], value, child, origin)
        elif out[key] != value:
            raise BundleError(f"{child}: fragment {origin} conflicts with an earlier fragment for the same file")
    return out


# --------------------------------------------------------------------------- schema


_JSON_TYPES = {
    "object": dict, "array": list, "string": str, "boolean": bool,
    "integer": int, "number": (int, float), "null": type(None),
}


def schema_errors(value: Any, schema: dict, root: dict, path: str = "$") -> list[str]:
    """Validate against the JSON Schema subset schema/catalog.schema.json uses:
    $ref (local), type, enum, const, pattern, required, properties,
    additionalProperties, propertyNames, items, minItems, uniqueItems, anyOf.
    Kept dependency-free so `check` runs wherever PyYAML does."""
    if "$ref" in schema:
        node: Any = root
        for part in schema["$ref"].removeprefix("#/").split("/"):
            node = node[part]
        return schema_errors(value, node, root, path)
    if "anyOf" in schema:
        if all(schema_errors(value, option, root, path) for option in schema["anyOf"]):
            return [f"{path}: matches none of the allowed forms"]
        return []
    errors: list[str] = []
    expected = schema.get("type")
    if expected:
        kinds = expected if isinstance(expected, list) else [expected]
        ok = any(isinstance(value, _JSON_TYPES[k]) and not (k in ("integer", "number") and isinstance(value, bool)) for k in kinds)
        if not ok:
            return [f"{path}: expected {' or '.join(kinds)}, got {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} is not one of {schema['enum']}")
    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: must be {schema['const']!r}")
    if "pattern" in schema and isinstance(value, str) and not re.search(schema["pattern"], value):
        errors.append(f"{path}: {value!r} does not match {schema['pattern']}")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}: missing {key}")
        properties = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        for key, child in value.items():
            if "propertyNames" in schema:
                errors += schema_errors(key, schema["propertyNames"], root, f"{path}.{key}")
            if key in properties:
                errors += schema_errors(child, properties[key], root, f"{path}.{key}")
            elif extra is False:
                errors.append(f"{path}: unknown key {key}")
            elif isinstance(extra, dict):
                errors += schema_errors(child, extra, root, f"{path}.{key}")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            errors.append(f"{path}: needs at least {schema['minItems']} items")
        if schema.get("uniqueItems") and len({json.dumps(v, sort_keys=True) for v in value}) != len(value):
            errors.append(f"{path}: items are not unique")
        if "items" in schema:
            for i, child in enumerate(value):
                errors += schema_errors(child, schema["items"], root, f"{path}[{i}]")
    return errors


# --------------------------------------------------------------------------- walkers


def walk(value: Any, path: str = ""):
    """Yield (path, key, value, parent) for every mapping entry."""
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}" if path else str(key)
            yield child_path, key, child, value
            yield from walk(child, child_path)
    elif isinstance(value, list):
        for i, child in enumerate(value):
            yield from walk(child, f"{path}[{i}]")


def strings(value: Any):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, child in value.items():
            yield str(key)
            yield from strings(child)
    elif isinstance(value, list):
        for child in value:
            yield from strings(child)


def placeholders_in(value: Any) -> set[str]:
    found: set[str] = set()
    for text in strings(value):
        found.update(PLACEHOLDER.findall(text))
    return found


def bare_dollars(value: Any) -> list[str]:
    return [text for text in strings(value) if "$" in RUNTIME_DOLLAR.sub("", PLACEHOLDER.sub("", text))]


# Key of a reference to a whole Secret (`secretName`: a TLS Secret, a Secret mounted as a volume).
WHOLE_SECRET = "*"


def secret_refs(value: Any) -> set[tuple[str, str]]:
    """(Secret, key) pairs the values reference; a `secretName` references the whole Secret. `-` is the
    OpenShift Ingress Operator's own certificate, not a Secret of the namespace."""
    refs: set[tuple[str, str]] = set()
    for _, key, child, parent in walk(value):
        if key == "existingSecret" and isinstance(child, str):
            refs.add((child, str(parent.get("existingSecretKey", ""))))
        elif key == "secretKeyRef" and isinstance(child, dict):
            refs.add((str(child.get("name")), str(child.get("key"))))
        elif key == "secretName" and isinstance(child, str) and child != "-":
            refs.add((child, WHOLE_SECRET))
    return refs


def literal_secrets(value: Any) -> list[str]:
    """Paths that hold a credential in clear instead of a Secret reference. An env value that
    is the mountPath of a volume in the same values names a mounted file (a key mounted from a
    Secret), not the credential itself."""
    found = []
    for path, key, child, _ in walk(value):
        if isinstance(child, (str, int, float)) and str(key) not in SECRET_REF_KEYS and SECRET_WORD.search(str(key)):
            found.append(path)
    mounted = {child for _, key, child, _ in walk(value) if key == "mountPath" and isinstance(child, str)}
    for path, key, child, _ in walk(value):
        if key == "env" and isinstance(child, list):
            for item in child:
                if (isinstance(item, dict) and SECRET_WORD.search(str(item.get("name", ""))) and "value" in item
                        and item["value"] not in mounted):
                    found.append(f"{path}[name={item['name']}]")
    return found


def get_path(data: dict, dotted: str) -> Any:
    node: Any = data
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def set_path(data: dict, dotted: str, value: Any) -> None:
    parts = dotted.split(".")
    node = data
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    node[parts[-1]] = value


# --------------------------------------------------------------------------- catalog


def matches(condition: dict | None, choices: dict) -> bool:
    return all(str(choices.get(key)) in [str(v) for v in allowed] for key, allowed in (condition or {}).items())


@dataclass
class Catalog:
    data: dict
    sha256: str
    layers: dict[str, dict] = field(default_factory=dict)
    fragments: dict[str, dict] = field(default_factory=dict)

    @property
    def version(self) -> str:
        return self.data["catalogVersion"]

    def target(self, target_id: str) -> dict:
        for target in self.data["targets"]:
            if target["id"] == target_id:
                return target
        raise BundleError(f"unknown target {target_id}")


def load_catalog(path: Path = CATALOG_PATH) -> Catalog:
    raw = path.read_bytes()
    catalog = Catalog(yaml.safe_load(raw), sha256(raw))
    for layer in catalog.data["layers"]:
        catalog.layers[layer["id"]] = {**layer, "content": load_yaml_file(CATALOG_DIR / layer["file"]) or {}}
    for fragment in catalog.data["appConfig"]:
        catalog.fragments[fragment["id"]] = {**fragment, "content": load_yaml_file(CATALOG_DIR / fragment["source"]) or {}}
    return catalog


def check_catalog(catalog: Catalog) -> list[str]:
    """Referential and boundary rules the JSON schema cannot express."""
    errors: list[str] = []
    data = catalog.data
    choices = data["choices"]
    component_ids = {c["id"] for c in data["components"]}
    declared = set(data["placeholders"])

    def check_condition(where: str, condition: dict | None) -> None:
        for key, allowed in (condition or {}).items():
            if key not in choices:
                errors.append(f"{where}: unknown choice {key}")
            for option in allowed:
                if str(option) not in [str(v) for v in choices.get(key, [])]:
                    errors.append(f"{where}: unknown option {key}={option}")

    for layer_id, layer in catalog.layers.items():
        content = layer["content"]
        if not isinstance(content, dict):
            errors.append(f"layer {layer_id}: not a mapping")
            continue
        for path, key, child, _ in walk(content):
            if key == "extraConfiguration":
                errors.append(f"layer {layer_id}: {path}: application configuration belongs in an appConfig fragment")
            if (key == "image" and path.split(".")[0] in COMPONENT_ROOTS
                    and not (INIT_CONTAINER_IMAGE.match(path) and child == ORCHESTRATION_IMAGE_TEMPLATE)):
                errors.append(f"layer {layer_id}: {path}: images are pinned by the catalog `images`")
        for root in COMPONENT_ROOTS:
            if isinstance(content.get(root), dict) and "enabled" in content[root]:
                errors.append(f"layer {layer_id}: {root}.enabled: component enablement comes from the `components` rules")
        if get_path(content, "global.topology") is not None:
            errors.append(f"layer {layer_id}: global.topology: split topologies are not generated")
        errors += [f"layer {layer_id}: {p}: credential in clear, use an existingSecret reference" for p in literal_secrets(content)]
        errors += [f"layer {layer_id}: bare `$` in {t!r}, use ${{NAME}}" for t in bare_dollars(content)]
        errors += [f"layer {layer_id}: placeholder {n} is not declared" for n in sorted(placeholders_in(content) - declared)]
        for source in layer.get("derivedFrom", []):
            if not (REPO_ROOT / source).exists():
                errors.append(f"layer {layer_id}: derivedFrom {source} does not exist")

    for fragment_id, fragment in catalog.fragments.items():
        content = fragment["content"]
        if not isinstance(content, dict):
            errors.append(f"fragment {fragment_id}: not a mapping")
            continue
        if fragment["component"] not in component_ids:
            errors.append(f"fragment {fragment_id}: unknown component {fragment['component']}")
        if not fragment["valuesPath"].endswith(".extraConfiguration"):
            errors.append(f"fragment {fragment_id}: valuesPath must end with .extraConfiguration")
        errors += [f"fragment {fragment_id}: {p}: credential in clear" for p in literal_secrets(content)]
        errors += [f"fragment {fragment_id}: bare `$` in {t!r}" for t in bare_dollars(content)]
        errors += [f"fragment {fragment_id}: placeholder {n} is not declared" for n in sorted(placeholders_in(content) - declared)]
        for source in fragment.get("derivedFrom", []):
            if not (REPO_ROOT / source).exists():
                errors.append(f"fragment {fragment_id}: derivedFrom {source} does not exist")

    for component in data["components"]:
        check_condition(f"component {component['id']}", component.get("when"))
    for constraint in data["constraints"]:
        check_condition(f"constraint {constraint['id']}", constraint.get("when"))
        check_condition(f"constraint {constraint['id']}", constraint.get("require"))
    for image in data["images"]:
        if image["component"] not in component_ids:
            errors.append(f"image {image['valuesPath']}: unknown component {image['component']}")
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", image["digest"]):
            errors.append(f"image {image['valuesPath']}: digest is not a sha256 digest")

    for target in data["targets"]:
        tid = target["id"]
        check_condition(f"target {tid} match", target["match"])
        for key, options in target["options"].items():
            check_condition(f"target {tid} options", {key: list(options)})
            for option, status in options.items():
                if status not in data["statuses"]:
                    errors.append(f"target {tid}: {key}={option}: unknown status {status}")
        for constraint in target.get("constraints", []):
            check_condition(f"target {tid} constraint {constraint['id']}", constraint.get("when"))
            check_condition(f"target {tid} constraint {constraint['id']}", constraint.get("require"))
        for release in target["releases"]:
            for entry in release["layers"]:
                if entry["layer"] not in catalog.layers:
                    errors.append(f"target {tid}: unknown layer {entry['layer']}")
                check_condition(f"target {tid} layer {entry['layer']}", entry.get("when"))
            for entry in release.get("appConfig", []):
                if entry["fragment"] not in catalog.fragments:
                    errors.append(f"target {tid}: unknown fragment {entry['fragment']}")
                check_condition(f"target {tid} fragment {entry['fragment']}", entry.get("when"))
        for name in target["placeholders"]:
            if name not in declared:
                errors.append(f"target {tid}: placeholder {name} is not declared")
        for secret in target["secrets"]:
            check_condition(f"target {tid} secret {secret['name']}", secret.get("when"))
        for note in [*target.get("notes", []), *target.get("securityNotes", [])]:
            if isinstance(note, dict):
                check_condition(f"target {tid} note", note.get("when"))
        for path in [*target["bundle"]["terraform"], *target["bundle"]["files"], target["reference"]]:
            if not (REPO_ROOT / path).exists():
                errors.append(f"target {tid}: {path} does not exist")
    for entry in data.get("notGenerated", []):
        check_condition(f"notGenerated {entry['graphReference']}", entry.get("match"))

    # With the built-in exporter off, the unified retention settings reach no exporter at all.
    for target in data["targets"]:
        for release in target["releases"]:
            contents = [catalog.fragments[e["fragment"]]["content"] for e in release.get("appConfig", []) if e["fragment"] in catalog.fragments]
            storage = [get_path(c, "camunda.data") or {} for c in contents]
            storage = [d.get("secondary-storage") or {} for d in storage if isinstance(d, dict)]
            if any(s.get("autoconfigure-camunda-exporter") is False for s in storage) and any("retention" in s for s in storage):
                errors.append(
                    f"target {target['id']} release {release['id']}: camunda.data.secondary-storage.retention is ignored "
                    "when autoconfigure-camunda-exporter is false; set history.retention on the declared exporters"
                )

    topology_ids = {t["id"] for t in data["topologies"]}
    for target in data["targets"]:
        if target["topology"] not in topology_ids:
            errors.append(f"target {target['id']}: unknown topology {target['topology']}")
        if target["topology"] == "combined" and len(target["releases"]) != 1:
            errors.append(f"target {target['id']}: a combined topology has exactly one release")

    return errors


def chart_pin(script_text: str) -> str | None:
    found = CHART_REF.search(script_text)
    return found.group(1) if found else None


def chart_pin_warnings(catalog: Catalog) -> list[str]:
    """The working tree's chart pin moving ahead of the catalog is expected (Renovate bumps
    build-camunda-chart.sh on its own); `bundle` refuses a reference commit that disagrees."""
    script = REPO_ROOT / CHART_BUILD_SCRIPT
    pinned = chart_pin(script.read_text(encoding="utf-8")) if script.is_file() else None
    commit = catalog.data["chart"]["source"]["commit"]
    if pinned is None:
        return [f"{CHART_BUILD_SCRIPT}: no _chart_default_git_ref pin found"]
    if pinned != commit:
        return [(
            f"chart.source.commit {commit} differs from {CHART_BUILD_SCRIPT} ({pinned}): bundles can only be "
            "generated from a reference commit with the catalog's pin until `tools/bundle.py pin-chart "
            "--chart-repo <camunda-platform-helm checkout>` is run and the examples regenerated"
        )]
    return []


def check(path: Path = CATALOG_PATH) -> tuple[list[str], list[str]]:
    """(errors, warnings). Schema first: loading layers and the referential rules assume its shape."""
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    errors = schema_errors(yaml.safe_load(path.read_bytes()), schema, schema)
    if errors:
        return errors, []
    catalog = load_catalog(path)
    return check_catalog(catalog), chart_pin_warnings(catalog)


# --------------------------------------------------------------------------- resolve


@dataclass
class Plan:
    target: dict
    choices: dict
    topology: str
    support: dict
    components: dict[str, bool]
    releases: list[dict]
    placeholders: list[dict]
    secrets: list[dict]
    images: list[dict]


def select_target(catalog: Catalog, choices: dict) -> dict:
    found = [t for t in catalog.data["targets"] if matches(t["match"], choices)]
    if len(found) == 1:
        return found[0]
    if len(found) > 1:
        raise BundleError(f"choices match several targets: {', '.join(t['id'] for t in found)}")
    for entry in catalog.data.get("notGenerated", []):
        if entry.get("match") and matches(entry["match"], choices):
            raise BundleError(f"{entry['graphReference']}: {entry['reason']}")
    raise BundleError(
        "no reference architecture matches platform={platform}, regions={regions}, storage={storage}".format(
            **{k: choices.get(k) for k in ("platform", "regions", "storage")}
        )
    )


def resolve(catalog: Catalog, choices: dict, topology: str | None = None) -> Plan:
    """`topology` defaults to the target's own; any other value is refused."""
    data = catalog.data
    choices = {key: str(value) for key, value in choices.items()}
    for key, value in choices.items():
        if key not in data["choices"]:
            raise BundleError(f"unknown choice {key}")
        if value not in [str(v) for v in data["choices"][key]]:
            raise BundleError(f"unknown option {key}={value}")

    known = {entry["id"]: entry for entry in data["topologies"]}
    if topology is not None and topology not in known:
        raise BundleError(f"unknown topology {topology}")
    if topology is not None and known[topology]["status"] == "unsupported":
        raise BundleError(f"topology {topology}: {known[topology]['reason']}")
    target = select_target(catalog, choices)
    if topology is not None and topology != target["topology"]:
        raise BundleError(f"topology {topology} is not available for {target['id']}, which is {target['topology']}")

    missing = [key for key in target["options"] if key not in choices]
    if missing:
        raise BundleError(f"missing choices: {', '.join(missing)}")
    for constraint in data["constraints"]:
        if matches(constraint["when"], choices) and not matches(constraint["require"], choices):
            raise BundleError(f"{constraint['id']}: {constraint['reason']}")

    option_status = {}
    for key, options in target["options"].items():
        status = options.get(choices[key])
        if status is None:
            reason = target.get("refusals", {}).get(key, f"{target['id']} does not support it")
            raise BundleError(f"{key}={choices[key]} on {target['id']}: {reason}")
        option_status[key] = {"option": choices[key], "status": status}
    # Options a target accepts one by one but not together (its values cover only some combinations).
    for constraint in target.get("constraints", []):
        if matches(constraint["when"], choices) and not matches(constraint["require"], choices):
            raise BundleError(f"{constraint['id']} on {target['id']}: {constraint['reason']}")
    # The target's own status caps the result: an option CI deploys in the reference does not make
    # the generated values deployed by CI.
    weakest = max([target["status"], *(s["status"] for s in option_status.values())], key=STATUS_ORDER.index)

    components = {c["id"]: matches(c.get("when"), choices) for c in data["components"]}
    component_values = {c["id"]: c["values"] for c in data["components"]}

    releases = []
    used_placeholders: set[str] = set()
    used_secrets: set[tuple[str, str]] = set()
    for release in target["releases"]:
        values: dict = {}
        overrides: list[dict] = []
        applied = []
        for entry in release["layers"]:
            if matches(entry.get("when"), choices):
                values = merge(values, catalog.layers[entry["layer"]]["content"], "", entry["layer"], overrides)
                applied.append(entry["layer"])

        # Component enablement: written for every component, with nothing else for a disabled one.
        for component_id, enabled in components.items():
            root = component_values[component_id]
            rest = {k: v for k, v in values.get(root, {}).items() if k != "enabled"} if enabled else {}
            values[root] = {"enabled": enabled, **rest}

        images = []
        for image in data["images"]:
            if components[image["component"]]:
                set_path(values, image["valuesPath"], {"repository": image["repository"], "tag": image["tag"], "digest": image["digest"]})
                images.append(image)

        files: dict[tuple[str, str], dict] = {}
        fragments_applied = []
        for entry in release.get("appConfig", []):
            fragment = catalog.fragments[entry["fragment"]]
            if not matches(entry.get("when"), choices) or not components[fragment["component"]]:
                continue
            key = (fragment["valuesPath"], fragment["file"])
            files[key] = merge_fragment(files.get(key, {}), fragment["content"], fragment["file"], fragment["id"])
            fragments_applied.append({"fragment": fragment["id"], "valuesPath": fragment["valuesPath"], "file": fragment["file"]})
        for values_path in dict.fromkeys(path for path, _ in files):
            if get_path(values, values_path) is not None:
                raise BundleError(f"{values_path}: set by a layer")
            entries = [{"file": file, "content": dump_yaml(content, explicit_start=False)} for (path, file), content in files.items() if path == values_path]
            set_path(values, values_path, entries)

        order = ["global", *component_values.values()]
        values = {key: values[key] for key in sorted(values, key=lambda k: order.index(k) if k in order else len(order))}

        problems = literal_secrets(values) + [f"bare `$` in {t!r}" for t in bare_dollars(values)]
        if problems:
            raise BundleError(f"release {release['id']}: " + "; ".join(problems))
        used = placeholders_in(values)
        undeclared = used - set(target["placeholders"])
        if undeclared:
            raise BundleError(f"release {release['id']}: placeholders without a source on {target['id']}: {', '.join(sorted(undeclared))}")
        used_placeholders |= used
        used_secrets |= secret_refs(values)
        releases.append({
            "id": release["id"], "release": release["release"], "namespace": release["namespace"],
            **({"kubeContext": release["kubeContext"]} if "kubeContext" in release else {}),
            "valuesFile": f"helm/{release['id']}.values.yml", "layers": applied,
            "appConfig": fragments_applied, "overrides": overrides, "values": values,
        })

    secrets = []
    for name in sorted({name for name, _ in used_secrets}):
        referenced = {key for n, key in used_secrets if n == name}
        keys = sorted(referenced - {WHOLE_SECRET})
        declared = [s for s in target["secrets"] if s["name"] == name and matches(s.get("when"), choices)]
        declared_keys = {k for s in declared for k in s["keys"]}
        if not declared or not set(keys) <= declared_keys:
            raise BundleError(f"Secret {name} (keys {', '.join(keys) or 'all'}) is not declared on {target['id']}")
        if WHOLE_SECRET in referenced:
            keys = sorted(declared_keys)
        # One Secret can be filled by several procedures (sign-in clients, Hub pusher keys): name each.
        sources = [s for s in declared if set(s["keys"]) & set(keys)]
        by_creator: dict[str, list[str]] = {}
        for s in sources:
            by_creator.setdefault(s["createdBy"], []).extend(k for k in s["keys"] if k in keys)
        created_by = "; ".join(
            f"{creator} ({', '.join(creator_keys)})" if len(by_creator) > 1 else creator
            for creator, creator_keys in by_creator.items()
        )
        notes = " ".join(s["note"] for s in sources if "note" in s)
        secrets.append({"name": name, "keys": keys, "createdBy": created_by, **({"note": notes} if notes else {})})

    placeholders = []
    for name in sorted(used_placeholders):
        placeholders.append({"name": name, **data["placeholders"][name], "source": target["placeholders"][name]})

    images = [i for i in data["images"] if components[i["component"]]]
    def applicable(notes: list) -> list[str]:
        return [n if isinstance(n, str) else n["text"] for n in notes if isinstance(n, str) or matches(n.get("when"), choices)]

    support = {
        "status": weakest, "targetStatus": target["status"], "options": option_status,
        "notes": applicable(target.get("notes", [])), "securityNotes": applicable(target.get("securityNotes", [])),
    }
    return Plan(target, choices, target["topology"], support, components, releases, placeholders, secrets, images)


# --------------------------------------------------------------------------- reference files (git)


def git(*args: str) -> bytes:
    try:
        return subprocess.run(["git", "-C", str(REPO_ROOT), *args], check=True, capture_output=True).stdout
    except subprocess.CalledProcessError as error:
        raise BundleError(f"git {' '.join(args)}: {error.stderr.decode().strip()}") from error


def git_tree(ref: str, path: str) -> list[tuple[str, str, str]]:
    """(mode, blob, path) of every file under `path` at `ref`."""
    out = git("ls-tree", "-r", "-z", ref, "--", path).decode()
    entries = []
    for record in filter(None, out.split("\0")):
        meta, file_path = record.split("\t", 1)
        mode, _, blob = meta.split()
        entries.append((mode, blob, file_path))
    if not entries:
        raise BundleError(f"{path} does not exist at {ref}")
    return entries


def read_reference_file(ref: str, path: str, depth: int = 0) -> tuple[bytes, bool, str | None]:
    """Content and executable bit of a file at `ref`; symlinks are dereferenced."""
    entries = [e for e in git_tree(ref, path) if e[2] == path]
    if not entries:
        raise BundleError(f"{path} does not exist at {ref}")
    mode, blob, _ = entries[0]
    if mode == "120000":
        if depth > 8:
            raise BundleError(f"{path}: symlink loop")
        target = posixpath.normpath(posixpath.join(posixpath.dirname(path), git("cat-file", "blob", blob).decode()))
        content, executable, _ = read_reference_file(ref, target, depth + 1)
        return content, executable, target
    return git("cat-file", "blob", blob), mode == "100755", None


class GitSource:
    """The reference repository at one commit, read from git, never from the working tree.

    `build_bundle` reads every reference file through a source. The reference snapshot
    (scripts/reference-snapshot) passes its own, which serves the same commit with the third-party
    Terraform modules vendored and provider locks added; `vendored` tells which directory holds
    which module."""

    def __init__(self, ref: str):
        self.commit = git("rev-parse", f"{ref}^{{commit}}").decode().strip()

    def ls(self, path: str) -> list[tuple[str, str, str]]:
        return git_tree(self.commit, path)

    def read(self, path: str) -> tuple[bytes, bool, str | None]:
        return read_reference_file(self.commit, path)

    def vendored(self, directory: str) -> dict | None:
        return None


MODULE_SOURCE = re.compile(r'^\s*source\s*=\s*"([^"]+)"', re.MULTILINE)
MODULE_VERSION = re.compile(r'^\s*version\s*=\s*"([^"]+)"', re.MULTILINE)


def terraform_closure(source: GitSource, roots: list[str]) -> tuple[list[str], list[dict]]:
    """Files of each Terraform root (its *.tf, not subdirectories) and of every local module it calls.

    A directory the source vendors a third-party module in brings every file of that module, and
    the call that reaches it is recorded as third party with the directory it is vendored at."""
    files: list[str] = []
    third_party: list[dict] = []
    pending = list(roots)
    seen: set[str] = set()
    while pending:
        directory = pending.pop()
        if directory in seen:
            continue
        seen.add(directory)
        vendored = source.vendored(directory)
        if vendored:
            # The module's own files, and the calls that leave it (to another vendored module).
            if vendored["path"] in seen and vendored["path"] != directory:
                continue
            seen.add(vendored["path"])
            files.extend(vendored["files"])
            tf_paths = [p for p in vendored["files"] if p.endswith(".tf")]
        else:
            tf_paths = [p for _, _, p in source.ls(directory) if posixpath.dirname(p) == directory and p.endswith(".tf")]
            files.extend(tf_paths)
        for path in tf_paths:
            text = source.read(path)[0].decode()
            for block in re.split(r'^\s*module\s+"', text, flags=re.MULTILINE)[1:]:
                source_match = MODULE_SOURCE.search(block)
                if not source_match:
                    continue
                module_source = source_match.group(1)
                if module_source.startswith(("./", "../")):
                    target = posixpath.normpath(posixpath.join(posixpath.dirname(path), module_source))
                    called = source.vendored(target)
                    if called and not (vendored and called["path"] == vendored["path"]):
                        third_party.append({"source": called["source"], "version": called["version"], "calledFrom": path,
                                            "vendoredAt": called["path"]})
                    pending.append(target)
                else:
                    version = MODULE_VERSION.search(block.split("\n}", 1)[0])
                    third_party.append({"source": module_source, "version": version.group(1) if version else None, "calledFrom": path})
        if not vendored:
            # A root's provider lock goes with it when the source has one (git has none: the
            # Kubernetes references do not commit theirs; the snapshot adds pinned ones).
            for _, _, path in source.ls(directory):
                if posixpath.dirname(path) == directory and posixpath.basename(path) in ("README.md", ".terraform.lock.hcl"):
                    files.append(path)
    unique = {(t["source"], t["version"], t["calledFrom"]): t for t in third_party}
    return sorted(set(files)), sorted(unique.values(), key=lambda t: (t["source"], t["calledFrom"]))


# --------------------------------------------------------------------------- outputs


def render_readme(plan: Plan, lock: dict, with_reference: bool) -> str:
    target = plan.target
    status = plan.support["status"]
    lines = [
        f"# Camunda {lock['camunda']['minor']} on {target['title']}",
        "",
        f"Generated by `{GENERATOR}` (catalog {lock['generator']['catalogVersion']}) from the choices below.",
        "Every file is listed with its sha256 in `camunda-bundle.lock.json`.",
        "",
        "> **Pre-release.** Camunda 8.11 is not released: the chart is built from a pinned",
        "> camunda-platform-helm commit and the images are pinned by digest to pre-release builds.",
        "> The reference architectures are blueprints to adapt, not production-ready as is.",
        "",
        "> **Render-validated, not deployment-validated.** These values pass `helm lint` and `helm template`",
        "> with the chart's schema and strict values, but have not been installed as generated.",
        "",
        f"Support status: **{status}** (`validated` = deployed by the reference CI with the reference's own",
        "values, `reference` = in the reference but not deployed by CI, `product` = from the product",
        "documentation, rendered only).",
        "",
        "| Choice | Option | Status |",
        "|---|---|---|",
    ]
    lines += [f"| {key} | {value['option']} | {value['status']} |" for key, value in plan.support["options"].items()]
    if plan.support["securityNotes"]:
        lines += ["", "> **Security: change these before production.**", ">"]
        lines += [f"> - {note}" for note in plan.support["securityNotes"]]
    lines += ["", "Components:", ""]
    lines += [f"- {cid}: {'deployed' if on else 'not deployed'}" for cid, on in plan.components.items()]
    if any("kubeContext" in r for r in plan.releases):
        lines += [
            "",
            "Each release is installed with a fixed namespace and kube context (the defaults of the reference",
            "procedures). If you use other names, change them in `deploy-helm.sh` and in the placeholders.",
        ]
    if plan.support["notes"]:
        lines += ["", "Notes:", ""] + [f"- {note}" for note in plan.support["notes"]]
    lines += [
        "",
        "## Contents",
        "",
        "- `helm/<release>.values.yml`: the final Helm values of each release, merged from the catalog",
        "  layers. Use them as they are: do not layer other values files under them, Helm replaces lists.",
        "  Application settings are in each component's `extraConfiguration`.",
        "- `deploy-helm.sh`: checks the placeholders and the chart, substitutes the placeholders and installs",
        "  each release.",
    ]
    if with_reference:
        lines += [
            f"- `reference/`: the Terraform and procedures of `{target['reference']}` and what they use,",
            f"  copied from camunda-deployment-references at `{lock['reference']['commit']}`.",
        ]
    lines += ["", "## 1. Fill in the placeholders", "", "Export each one before running `deploy-helm.sh`:", ""]
    lines += ["| Placeholder | What | From |", "|---|---|---|"]
    for item in plan.placeholders:
        source = item["source"]
        origin = {"input": "you"}.get(source["kind"], f"`{source.get('script', '')}`" + (f" (output `{source['output']}`)" if source.get("output") else ""))
        lines.append(f"| `{item['name']}` | {item['description']} | {origin} |")
    lines += ["", "## 2. Create the Secrets", "", "The values reference these Kubernetes Secrets and contain no credential:", ""]
    lines += ["| Secret | Keys | Created by |", "|---|---|---|"]
    for secret in plan.secrets:
        note = f" {secret['note']}" if secret.get("note") else ""
        lines.append(f"| `{secret['name']}` | {', '.join(f'`{k}`' for k in secret['keys'])} | {secret['createdBy']}.{note} |")
    reference_dir = "reference/" if with_reference else ""
    lines += [
        "",
        "## 3. Deploy",
        "",
        f"1. Create the infrastructure: `terraform init` and `terraform apply` in {', '.join(f'`{reference_dir}{t}`' for t in target['bundle']['terraform'])}.",
        "   Set the region, names and backend in the `.tf` files first, as the reference guide describes.",
        f"2. Install the cluster prerequisites and operators with the scripts under `{reference_dir}`, in the order of the",
        f"   reference guide for `{target['reference']}`.",
        "3. Create the Secrets above, in the namespace of each release.",
        "4. Build the chart at the pinned commit and install the releases:",
        "",
        "   ```bash",
        f"   CHART_DIR=\"$({reference_dir}generic/kubernetes/single-region/procedure/build-camunda-chart.sh)\"",
        "   ./deploy-helm.sh \"$CHART_DIR\"",
        "   ```",
        "",
        "   `deploy-helm.sh` refuses a chart checkout whose git tree is not `chart.source.tree` of the lock, or",
        "   that has local changes, unless `CAMUNDA_BUNDLE_ALLOW_OTHER_CHART=true` is set. A chart directory",
        "   outside git is checked by version only.",
        "",
        "## Update",
        "",
        "Regenerate the bundle with the same choices (`choices` in the lock) against the newer catalog,",
        "compare the two locks, then run `deploy-helm.sh` again. Keep your Terraform state and Secrets.",
        "",
        "## Destroy",
        "",
        "Uninstall each release (`helm uninstall <release> --namespace <namespace>`), then remove what",
        "step 2 installed, in reverse order: the instances the operators run (Keycloak, Elasticsearch,",
        "PostgreSQL), the operators, and the ingress controller, cert-manager and external-dns. Delete the Secrets, then",
        "run `terraform destroy` in the Terraform directories, in reverse order.",
        "",
    ]
    return "\n".join(lines)


def render_deploy_script(plan: Plan, chart: dict) -> str:
    names = [p["name"] for p in plan.placeholders]
    chart_version, source = chart["version"], chart["source"]
    # envsubst's SHELL-FORMAT: one single-quoted word, so bash passes the names, not their values.
    shell_format = shlex.quote(" ".join(f"${{{n}}}" for n in names))
    lines = [
        "#!/bin/bash",
        "set -euo pipefail",
        "",
        "# Substitute the placeholders of each release's values and install it with the chart",
        "# built at the pinned commit. Generated; see camunda-bundle.lock.json.",
        "#   ./deploy-helm.sh <chart-dir>",
        "",
        'chart_dir="${1:?usage: deploy-helm.sh <chart-dir>}"',
        'here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"',
        "",
        f"required=({' '.join(names)})" if names else "required=()",
        "missing=()",
        'for name in "${required[@]}"; do',
        '    [[ -n "${!name:-}" ]] || missing+=("$name")',
        "done",
        'if (( ${#missing[@]} > 0 )); then',
        '    echo "ERROR: export these placeholders first: ${missing[*]}" >&2',
        "    exit 1",
        "fi",
        "",
        'chart_version="$(sed -n "s/^version: //p" "$chart_dir/Chart.yaml")"',
        f'if [[ "$chart_version" != "{chart_version}" ]]; then',
        f'    echo "ERROR: $chart_dir is chart $chart_version, this bundle was generated for {chart_version}" >&2',
        "    exit 1",
        "fi",
        "",
        "# The values were validated against one chart: the git tree of",
        f"# {source['path']} at {source['commit']}.",
        "# build-camunda-chart.sh leaves a git checkout, so its tree is compared; a chart directory outside",
        "# git (an archive, a published chart) can only be checked by version.",
        f'chart_tree="{source["tree"]}"',
        'if actual_tree="$(git -C "$chart_dir" rev-parse HEAD:./ 2>/dev/null)"; then',
        '    if [[ "$actual_tree" != "$chart_tree" ]] || ! git -C "$chart_dir" diff --quiet HEAD -- .; then',
        '        if [[ "${CAMUNDA_BUNDLE_ALLOW_OTHER_CHART:-}" != "true" ]]; then',
        f'            echo "ERROR: $chart_dir is not the chart of commit {source["commit"]} (git tree $chart_tree), or has local changes." >&2',
        '            echo "       Build it with build-camunda-chart.sh and no CAMUNDA_HELM_CHART_GIT_REF, or set CAMUNDA_BUNDLE_ALLOW_OTHER_CHART=true to install it anyway." >&2',
        "            exit 1",
        "        fi",
        '        echo "WARN: $chart_dir is not the chart this bundle was validated against; installing it because CAMUNDA_BUNDLE_ALLOW_OTHER_CHART=true." >&2',
        "    fi",
        "else",
        f'    echo "WARN: $chart_dir is not a git checkout: only its version was checked, not that it is the chart of commit {source["commit"]}." >&2',
        "fi",
        "",
        'mkdir -p "$here/generated"',
    ]
    for release in plan.releases:
        rid = release["id"]
        context = f' --kube-context "{release["kubeContext"]}"' if "kubeContext" in release else ""
        source, generated = f"\"$here/{release['valuesFile']}\"", f"\"$here/generated/{rid}.values.yml\""
        substitute = [
            "# shellcheck disable=SC2016 # the names are passed to envsubst, not expanded",
            f"envsubst {shell_format} <{source} >{generated}",
        ] if names else [f"cp {source} {generated}"]
        lines += [
            "",
            f"# release {rid}",
            *substitute,
            "# shellcheck disable=SC2016 # a literal ${ is what is searched for",
            f"if grep -n '${{' \"$here/generated/{rid}.values.yml\"; then",
            f'    echo "ERROR: unsubstituted placeholder in generated/{rid}.values.yml" >&2',
            "    exit 1",
            "fi",
            f"helm upgrade --install {release['release']} \"$chart_dir\"{context} \\",
            f"    --namespace {release['namespace']} \\",
            f"    -f \"$here/generated/{rid}.values.yml\"",
        ]
    return "\n".join(lines) + "\n"


def check_graph_version(catalog: Catalog, graph_version: Any) -> None:
    """Option ids only mean what the catalog maps for the graph version it was written against."""
    expected = catalog.data["graph"]["version"]
    if graph_version is None:
        raise BundleError(f"the choices carry no graphVersion; this catalog maps graph version {expected}")
    if type(graph_version) is not int:
        raise BundleError(f"graphVersion must be an integer, not {type(graph_version).__name__} ({graph_version!r})")
    if graph_version != expected:
        raise BundleError(
            f"the choices are for graph version {graph_version}, this catalog maps graph version {expected}: "
            "the catalog has not been mapped to that graph yet"
        )


def build_bundle(
    catalog: Catalog, choices: dict, reference_ref: str | None, topology: str | None = None, *, graph_version: Any,
    source: GitSource | None = None,
) -> tuple[str, dict[str, tuple[bytes, bool]]]:
    """Return the bundle name and its files (path -> (content, executable)).

    The reference files come from `source`, by default git at `reference_ref`."""
    check_graph_version(catalog, graph_version)
    plan = resolve(catalog, choices, topology)
    files: dict[str, tuple[bytes, bool]] = {}
    for release in plan.releases:
        header = (
            f"# Camunda {catalog.data['camunda']['minor']} - {plan.target['id']} - release {release['id']}\n"
            f"# Generated by {GENERATOR}; final merged values, do not layer other files under them.\n"
        )
        files[release["valuesFile"]] = ((header + dump_yaml(release["values"])).encode(), False)
    files["deploy-helm.sh"] = (render_deploy_script(plan, catalog.data["chart"]).encode(), True)

    reference = None
    third_party: list[dict] = []
    if reference_ref or source:
        source = source or GitSource(reference_ref)
        commit = source.commit
        # The bundle tells the user to build the chart with this script, from this commit: it must
        # build the chart the values, the image digests and the validation were made for.
        pinned = chart_pin(source.read(CHART_BUILD_SCRIPT)[0].decode())
        if pinned != catalog.data["chart"]["source"]["commit"]:
            raise BundleError(
                f"{CHART_BUILD_SCRIPT} at {commit[:12]} builds chart commit {pinned}, the catalog is pinned to "
                f"{catalog.data['chart']['source']['commit']}: choose a reference commit with the catalog's pin, "
                "or run `tools/bundle.py pin-chart` and revalidate"
            )
        tf_files, third_party = terraform_closure(source, plan.target["bundle"]["terraform"])
        paths = set(tf_files) | {".camunda-version", CHART_BUILD_SCRIPT}
        for entry in plan.target["bundle"]["files"]:
            paths |= {p for _, _, p in source.ls(entry) if "/test/" not in f"/{p}/" and "/tests/" not in f"/{p}/"}
        symlinks = {}
        for path in sorted(paths):
            content, executable, target = source.read(path)
            files[f"reference/{path}"] = (content, executable)
            if target:
                symlinks[path] = target
        reference = {
            "repository": REFERENCE_REPOSITORY, "commit": commit, "path": plan.target["reference"],
            "terraform": plan.target["bundle"]["terraform"], "dereferencedSymlinks": symlinks,
        }

    choice_digest = sha256(json.dumps(plan.choices, sort_keys=True).encode())[:8]
    name = f"camunda-{catalog.data['camunda']['minor']}-{plan.target['id']}-{choice_digest}"
    lock = {
        "apiVersion": API_VERSION,
        "kind": "BundleLock",
        "name": name,
        "generator": {"name": GENERATOR, "catalogVersion": catalog.version, "catalogSha256": catalog.sha256},
        "graph": {"version": graph_version, "docs": catalog.data["graph"]["docs"]},
        "camunda": catalog.data["camunda"],
        "chart": catalog.data["chart"],
        "images": plan.images,
        "target": {k: plan.target[k] for k in ("id", "title", "graphReference", "reference", "provider")} | {"topology": plan.topology},
        "support": plan.support,
        "choices": plan.choices,
        "components": plan.components,
        "releases": [{k: v for k, v in r.items() if k != "values"} for r in plan.releases],
        "placeholders": plan.placeholders,
        "secrets": plan.secrets,
        "reference": reference,
        "thirdParty": third_party,
    }
    readme = render_readme(plan, lock, reference is not None)
    files["README.md"] = (readme.encode(), False)
    lock["files"] = {path: sha256(content) for path, (content, _) in sorted(files.items())}
    files["camunda-bundle.lock.json"] = ((json.dumps(lock, indent=2) + "\n").encode(), False)
    return name, files


def write_dir(out: Path, files: dict[str, tuple[bytes, bool]]) -> None:
    for path, (content, executable) in files.items():
        target = out / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        target.chmod(0o755 if executable else 0o644)


def write_zip(path: Path, name: str, files: dict[str, tuple[bytes, bool]]) -> None:
    """Store-only, sorted, fixed timestamps: the same input gives the same bytes."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
        for file_path in sorted(files):
            content, executable = files[file_path]
            info = zipfile.ZipInfo(f"{name}/{file_path}", date_time=(1980, 1, 1, 0, 0, 0))
            info.external_attr = (0o100755 if executable else 0o100644) << 16
            info.create_system = 3
            archive.writestr(info, content)
    path.write_bytes(buffer.getvalue())


def contract(catalog: Catalog) -> dict:
    data = copy.deepcopy(catalog.data)
    for layer in data["layers"]:
        raw = (CATALOG_DIR / layer["file"]).read_bytes()
        layer["sha256"] = sha256(raw)
        layer["content"] = catalog.layers[layer["id"]]["content"]
    for fragment in data["appConfig"]:
        raw = (CATALOG_DIR / fragment["source"]).read_bytes()
        fragment["sha256"] = sha256(raw)
        fragment["content"] = catalog.fragments[fragment["id"]]["content"]
    data["catalogSha256"] = catalog.sha256
    return data


# --------------------------------------------------------------------------- render verification


def verify_render(catalog: Catalog, lock: dict, release_id: str, rendered: list[dict], values: dict) -> list[str]:
    """Check what `helm template` produced against what the lock says was chosen."""
    errors: list[str] = []
    release = next(r for r in lock["releases"] if r["id"] == release_id)
    name = release["release"]
    objects = [d for d in rendered if isinstance(d, dict) and "kind" in d]
    by_kind_name = {(d["kind"], d["metadata"]["name"]) for d in objects}
    for component in catalog.data["components"]:
        enabled = lock["components"][component["id"]]
        for workload in component["workloads"]:
            # The zone-aware partitioning scheme renders the brokers of the release's zone as <name>-<zone>.
            prefix = f"{name}{workload['suffix']}"
            zone = get_path(values, "orchestration.partitioning.zone") if workload["kind"] == "StatefulSet" else None
            present = any(kind == workload["kind"] and n in {prefix, f"{prefix}-{zone}" if zone else prefix}
                          for kind, n in by_kind_name)
            if present != enabled:
                errors.append(f"{component['id']}: {workload['kind']} {name}{workload['suffix']} {'missing' if enabled else 'rendered although disabled'}")

    workloads = [d for d in objects if d["kind"] in ("Deployment", "StatefulSet")]
    configmaps = {d["metadata"]["name"]: d.get("data", {}) for d in objects if d["kind"] == "ConfigMap"}
    for entry in release["appConfig"]:
        expected = None
        for item in get_path(values, entry["valuesPath"]) or []:
            if item["file"] == entry["file"]:
                expected = yaml.safe_load(item["content"])
        holders = [cm for cm, data in configmaps.items() if entry["file"] in data]
        if not holders:
            errors.append(f"{entry['fragment']}: no ConfigMap carries {entry['file']}")
            continue
        if not any(yaml.safe_load(configmaps[cm][entry["file"]]) == expected for cm in holders):
            errors.append(f"{entry['fragment']}: rendered {entry['file']} differs from the values")
        mounted = [
            w for w in workloads
            for c in w["spec"]["template"]["spec"]["containers"]
            for m in c.get("volumeMounts", []) if m.get("subPath") == entry["file"]
        ]
        if not mounted:
            errors.append(f"{entry['fragment']}: {entry['file']} is not mounted in any container")

    for workload in workloads:
        pod = workload["spec"]["template"]["spec"]
        for container in [*pod.get("initContainers", []), *pod["containers"]]:
            paths = [m["mountPath"] for m in container.get("volumeMounts", [])]
            duplicates = sorted({p for p in paths if paths.count(p) > 1})
            if duplicates:
                errors.append(f"{workload['metadata']['name']}/{container['name']}: duplicate mountPath {duplicates}")
            if container["image"].startswith("camunda/") and "@sha256:" not in container["image"]:
                errors.append(f"{workload['metadata']['name']}/{container['name']}: image {container['image']} is not pinned by digest")
    return errors


# --------------------------------------------------------------------------- matrix


def matrix(catalog: Catalog) -> dict:
    """Every choice set each target accepts, and the refusals in between.

    The space is the product of the target's `match` and `options`: the choices
    the catalog reads for that target. Choices it does not read stay out."""
    result: dict = {"catalogVersion": catalog.version, "catalogSha256": catalog.sha256, "targets": []}
    for target in catalog.data["targets"]:
        # Every option of the catalog, not only the target's: the refusals are part of the answer.
        axes = {**target["match"], **{key: [str(o) for o in catalog.data["choices"][key]] for key in target["options"]}}
        accepted, refused = [], []
        for combination in itertools.product(*(axes[key] for key in axes)):
            current = {key: str(option) for key, option in zip(axes, combination)}
            try:
                plan = resolve(catalog, current)
                accepted.append({"choices": current, "status": plan.support["status"]})
            except BundleError as error:
                refused.append({"choices": current, "reason": str(error)})
        reasons: dict[str, int] = {}
        for item in refused:
            reasons[item["reason"]] = reasons.get(item["reason"], 0) + 1
        result["targets"].append({
            "id": target["id"], "topology": target["topology"], "accepted": accepted,
            "refusals": [{"reason": r, "count": n} for r, n in sorted(reasons.items())],
        })
    return result


# --------------------------------------------------------------------------- chart pin


def pin_chart(chart_repo: Path, path: Path = CATALOG_PATH) -> str:
    """Rewrite chart.source and the image digests of the catalog, in place, comments kept."""
    found = CHART_REF.search((REPO_ROOT / CHART_BUILD_SCRIPT).read_text(encoding="utf-8"))
    if not found:
        raise BundleError(f"{CHART_BUILD_SCRIPT}: no _chart_default_git_ref pin found")
    commit = found.group(1)
    text = path.read_text(encoding="utf-8")
    chart_path = yaml.safe_load(text)["chart"]["source"]["path"]

    def helm_git(*args: str) -> str:
        try:
            return subprocess.run(["git", "-C", str(chart_repo), *args], check=True, capture_output=True, text=True).stdout
        except subprocess.CalledProcessError as error:
            raise BundleError(f"{chart_repo}: git {' '.join(args)}: {error.stderr.strip()}") from error

    chart = yaml.safe_load(helm_git("show", f"{commit}:{chart_path}/Chart.yaml"))
    tree = helm_git("rev-parse", f"{commit}:{chart_path}").strip()
    digest_blob = helm_git("rev-parse", f"{commit}:{chart_path}/values-digest.yaml").strip()
    by_repository = {}
    for _, key, child, _ in walk(yaml.safe_load(helm_git("show", f"{commit}:{chart_path}/values-digest.yaml"))):
        if key == "image" and isinstance(child, dict) and "repository" in child:
            by_repository[child["repository"]] = child

    def sub(pattern: str, replacement: str) -> None:
        nonlocal text
        text, count = re.subn(pattern, replacement, text, count=1, flags=re.MULTILINE)
        if count != 1:
            raise BundleError(f"catalog.yml: cannot find {pattern!r}")

    sub(r"^(    version: )\S+(\n    appVersion: )\S+", rf"\g<1>{chart['version']}\g<2>{chart['appVersion']}")
    sub(r"^(        commit: )[0-9a-f]{40}$", rf"\g<1>{commit}")
    sub(r"^(        tree: )[0-9a-f]{40}$", rf"\g<1>{tree}")
    sub(r"(values-digest\.yaml at chart\.source\.commit\n# \(blob )[0-9a-f]{40}", rf"\g<1>{digest_blob}")
    for image in yaml.safe_load(text)["images"]:
        pinned = by_repository.get(image["repository"])
        if not pinned:
            raise BundleError(f"{image['repository']}: not in {chart_path}/values-digest.yaml at {commit}")
        sub(
            rf"^(      repository: {re.escape(image['repository'])}\n      tag: )\S+(\n      digest: )\S+",
            rf"\g<1>{pinned['tag']}\g<2>{pinned['digest']}",
        )
    path.write_text(text, encoding="utf-8")
    return commit


# --------------------------------------------------------------------------- CLI


def read_choices(path: Path) -> tuple[dict, str | None, Any]:
    """(choices, topology, graphVersion) of a choices file."""
    data = load_yaml_file(path)
    if not isinstance(data, dict) or not isinstance(data.get("choices"), dict):
        raise BundleError(f"{path}: expected a mapping with `graphVersion` and `choices`")
    return data["choices"], data.get("topology"), data.get("graphVersion")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check")
    for command in ("values", "bundle"):
        p = sub.add_parser(command)
        p.add_argument("--choices", type=Path, required=True)
        p.add_argument("--out", type=Path, required=True)
        if command == "bundle":
            p.add_argument("--reference-ref", required=True, help="commit of camunda-deployment-references to copy files from")
            p.add_argument("--zip", type=Path)
    p = sub.add_parser("contract")
    p.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("verify-render")
    p.add_argument("--lock", type=Path, required=True)
    p.add_argument("--release", required=True)
    p.add_argument("--rendered", type=Path, required=True)
    p.add_argument("--values", type=Path, required=True, help="the values file passed to helm template")
    p = sub.add_parser("example-env")
    p.add_argument("--lock", type=Path, required=True)
    p = sub.add_parser("matrix")
    p.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("pin-chart")
    p.add_argument("--chart-repo", type=Path, required=True, help="camunda-platform-helm clone holding the pinned commit")
    args = parser.parse_args(argv)

    try:
        if args.command == "check":
            errors, warnings = check()
            for warning in warnings:
                print(f"WARNING: {warning}", file=sys.stderr)
            for error in errors:
                print(f"ERROR: {error}", file=sys.stderr)
            return 1 if errors else 0
        if args.command == "pin-chart":
            print(pin_chart(args.chart_repo))
            return 0
        catalog = load_catalog()
        if args.command in ("values", "bundle"):
            choices, topology, graph_version = read_choices(args.choices)
            name, files = build_bundle(catalog, choices, getattr(args, "reference_ref", None), topology, graph_version=graph_version)
            write_dir(args.out, files)
            if getattr(args, "zip", None):
                write_zip(args.zip, name, files)
            print(name)
            return 0
        if args.command == "contract":
            args.out.write_text(json.dumps(contract(catalog), indent=2) + "\n", encoding="utf-8")
            return 0
        if args.command == "verify-render":
            lock = json.loads(args.lock.read_text(encoding="utf-8"))
            with args.rendered.open(encoding="utf-8") as handle:
                rendered = list(yaml.safe_load_all(handle))
            errors = verify_render(catalog, lock, args.release, rendered, load_yaml_file(args.values))
            for error in errors:
                print(f"ERROR: {error}", file=sys.stderr)
            return 1 if errors else 0
        if args.command == "example-env":
            lock = json.loads(args.lock.read_text(encoding="utf-8"))
            for item in lock["placeholders"]:
                print(f"export {item['name']}={shlex.quote(str(item['example']))}")
            return 0
        if args.command == "matrix":
            args.out.write_text(json.dumps(matrix(catalog), indent=2) + "\n", encoding="utf-8")
            return 0
    except BundleError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    return 1


if __name__ == "__main__":
    sys.exit(main())
