# Kubernetes production bundles

Generate the final Helm values of a Kubernetes reference architecture from the answers to
Find Your Architecture, and package them with the reference Terraform, procedures and
instructions into one bundle.

> **Status: `v1alpha1`, Camunda 8.11 (`next`, unreleased).** The chart is built from a pinned
> camunda-platform-helm commit and the images are pinned by digest to pre-release builds. No CI
> job deploys the generated values yet: every bundle carries the support status `reference` or
> weaker. The bundles are **render-validated, not deployment-validated**: for every accepted choice
> set, `helm lint` and `helm template` pass with the chart's schema and `global.strictValues`, and
> the render checks of `verify-render` pass, but no generated bundle has been installed on a cluster.
> An option's `validated` status describes what the reference's own CI deploys, not the generated
> values. The reference architectures are blueprints to adapt, not production-ready as is.

| Path | What |
|---|---|
| [`catalog.yml`](catalog.yml) | The contract: choices, targets, support status, layers, fragments, placeholders, Secrets, pins |
| [`schema/catalog.schema.json`](schema/catalog.schema.json) | JSON Schema of `catalog.yml` |
| [`layers/`](layers) | Helm values layers: deployment, infrastructure and connectivity settings |
| [`app-config/`](app-config) | Application configuration fragments, delivered as component `extraConfiguration` |
| [`tools/bundle.py`](tools/bundle.py) | Reference implementation: check, resolve, merge, bundle, verify |
| [`tools/validate-bundle.sh`](tools/validate-bundle.sh) | `helm lint`, `helm template` and render checks of a generated bundle |
| [`tools/test_bundle.py`](tools/test_bundle.py) | Unit and regression tests (no Helm needed) |
| [`tools/regenerate-examples.sh`](tools/regenerate-examples.sh) | Regenerate every example bundle and its zip from one reference commit |
| [`examples/`](examples) | One example per provider: choices and the bundle generated from them |

## Quick start

```bash
cd generic/kubernetes/production-bundles
python3 tools/bundle.py check                      # schema, references, layer boundaries (warns on chart pin drift)
python3 -m unittest discover -s tools -p 'test_*.py'

# A bundle from a choice set; --reference-ref is the commit the Terraform and procedures are copied from
python3 tools/bundle.py bundle --choices examples/eks-single-region/choices.yml \
    --reference-ref "$(git rev-parse HEAD)" --out ../../../debug/bundle --zip ../../../debug/bundle.zip

# Render it with the pinned chart
CHART_DIR="$(../single-region/procedure/build-camunda-chart.sh)"
tools/validate-bundle.sh ../../../debug/bundle "$CHART_DIR" ../../../debug/bundle-validation
```

Requires Python 3.10+ with PyYAML; `validate-bundle.sh` also needs `helm`, `jq` and `envsubst`.

## What the existing values look like (inventory)

The catalog is curated from these files. Source paths are relative to the repository root.

| Reference | Values files | Secondary storage | Sign-in | Exposure | Management databases | Notes |
|---|---|---|---|---|---|---|
| EKS single region | `aws/kubernetes/eks-single-region/helm-values/values-{domain,no-domain}.yml` | Amazon OpenSearch (anonymous from the VPC, 443) | Keycloak operator (`generic/kubernetes/operator-based/keycloak/camunda-keycloak-{domain,no-domain}-values.yml`) or external OIDC (`generic/kubernetes/single-region/helm-values/values-oidc*.yml`) | Contour + cert-manager + external-dns, or port-forward | Aurora PostgreSQL, Hub through the AWS JDBC wrapper | Hub disabled in the published values, enabled by CI |
| EKS single region, IRSA | `aws/kubernetes/eks-single-region-irsa/helm-values/values-{domain,no-domain}.yml` | OpenSearch with IRSA (`aws.enabled: true`) | Keycloak / OIDC | Contour | Aurora with IAM auth, service accounts annotated | Not a target: no graph question tells it from `eks-single-region` (same platform, regions and storage). The `eks-single-region` bundles name it as the way to close the anonymous OpenSearch access |
| EKS single region, RDBMS | `aws/kubernetes/eks-single-region-rdbms/helm-values/values-{domain,no-domain}.yml` | Aurora PostgreSQL (RDBMS exporter, Camunda exporter off) | Keycloak / OIDC | Contour or port-forward | Aurora | No Optimize |
| EKS dual-region | `aws/kubernetes/eks-dual-region/helm-values/camunda-values.yml`, `region{0,1}/camunda-values.yml` | ECK Elasticsearch per region (`generic/kubernetes/operator-based/elasticsearch/camunda-elastic-values.yml`) | Basic only | Port-forward | None | One release per region; exporters in `env`; Optimize, Identity, Hub off |
| EKS multi-region RDBMS | `aws/kubernetes/eks-multi-region-rdbms/helm-values/camunda-values.yml` | Aurora Global Database | Basic only | Port-forward | None | Experimental. Target `eks-multi-region-rdbms`: three releases, zone-aware partitioning with the reference's default zones (`london`, `paris`, `zurich`), replicas 2-2-1 |
| AKS single region | `azure/kubernetes/aks-single-region/helm-values/values-{domain,no-domain}.yml` | ECK Elasticsearch in the cluster | Keycloak / OIDC | Contour | Azure PostgreSQL Flexible Server (`sslmode=require`) | |
| AKS single region, RDBMS | `azure/kubernetes/aks-single-region-rdbms/helm-values/values-{domain,no-domain}.yml` | Azure PostgreSQL | Keycloak / OIDC | Contour | Azure PostgreSQL | Optimize off. Target `aks-single-region-rdbms` |
| ROSA HCP single region | `generic/openshift/single-region/helm-values/{base,domain,no-domain,scc,no-scc,orchestration-route,connectors-route}.yml`; RDBMS through `generic/kubernetes/operator-based/postgresql/camunda-*-values.yml` (CloudNativePG) | ECK Elasticsearch, or CNPG PostgreSQL | Keycloak / OIDC | OpenShift Routes (`openshift-default` ingress class), service CA | CNPG | Targets `rosa-single-region` and `rosa-single-region-rdbms` (the CI's `no-domain-rdbms` declination). SCC: always `force`, as CI deploys it (`no-scc.yml` is the chart default and not deployed by CI). Routes when `tls: https`, port-forward otherwise |
| ROSA HCP dual-region | `generic/openshift/dual-region/helm-values/values-{base,region-0,region-1}.yml` | ECK per region | Basic | Submariner, no ingress | None | Target `rosa-dual-region`: exporters in `env` as on EKS, `adaptSecurityContext: force`, brokers advertise their clusterset names, a DNS gate init container |
| GKE single region | `gcp/kubernetes/gke-single-region/helm-values/values-{domain,no-domain}.yml` (new) | ECK Elasticsearch in the cluster | Keycloak / OIDC | Contour | Cloud SQL for PostgreSQL, private IP (`sslmode=require`) | New reference, validated offline only (no CI deploys it). Target `gke-single-region` |
| GKE single region, RDBMS | `gcp/kubernetes/gke-single-region-rdbms/helm-values/values-{domain,no-domain}.yml` (new) | Cloud SQL for PostgreSQL | Keycloak / OIDC | Contour | Cloud SQL | Optimize off. Target `gke-single-region-rdbms` |
| Kind (local) | `local/kubernetes/kind-single-region/helm-values/values-{domain,no-domain,mkcert}.yml` | ECK or CNPG | Keycloak | mkcert TLS | CNPG | Development only, not a production target |

Differences that shaped the layers:

- **Where application settings live differs.** EKS dual-region sets exporters through `orchestration.env`,
  ROSA dual-region through `orchestration.extraConfiguration`; EKS/AKS put the Hub mail sender in
  `camundaHub.restapi.extraConfiguration` next to infrastructure values. The catalog moves every
  application setting into an `app-config/` fragment. The dual-region exporters stay in `env` because
  they carry a `secretKeyRef`, which `extraConfiguration` (a ConfigMap) cannot; ROSA dual-region is
  generated the same way.
- **Overlays are combined three different ways today.** The procedures use `yq '. *+ load(...)'`
  (lists appended), CI uses `helm -f a -f b` (lists replaced), deploy-camunda appends unique items. The
  same pair of files gives three results. Bundles therefore ship merged values only.
- **Secrets are referenced the same way everywhere** (`existingSecret` / `existingSecretKey`), but the
  Keycloak `identity-secret-for-components` is only created by a CI script
  (`generic/kubernetes/single-region/tests/procedure/create-keycloak-identity-secret.sh`). The bundle
  README says so and asks the user to create it.
- **Gaps:** no RDBMS variant on dual-region (by design); no multi-region reference outside AWS; IRSA and
  OpenShift SCC have no graph question (SCC is always `force`, as CI deploys it; IRSA is not generated);
  the published EKS/AKS values disable Hub while CI enables it.

## The contract (`catalog.yml`)

`apiVersion: production-bundles.camunda.io/v1alpha1`, `kind: Catalog`, versioned by `catalogVersion`
(semver). `schema/catalog.schema.json` gives its shape; `tools/bundle.py check` adds the rules a schema
cannot express.

| Section | Meaning |
|---|---|
| `camunda`, `graph` | Camunda minor and channel; the Find Your Architecture graph version and docs version the catalog maps (`graph.js` `version`) |
| `chart`, `images` | Chart version, source commit and git tree id (content checksum of the chart directory); image tags and digests from the chart's `values-digest.yaml` at that commit |
| `choices` | Graph question ids and option ids the catalog reads. Other answers do not change Helm values |
| `components` | Graph components the chart deploys, the values root that enables each, the condition, and the workloads that prove it rendered |
| `constraints` | Graph rules that refuse a choice set on every target, with the reason shown to the user |
| `topologies` | `combined` and `multi-cluster` are generated; `split` is refused with its reason |
| `layers` | Values layer files, each with the reference files it was derived from |
| `appConfig` | Application configuration fragments: component, `extraConfiguration` values path, file name, source |
| `placeholders` | `${NAME}` placeholders with a description and an example used only for validation |
| `targets` | One per reference architecture: graph match, options with support status, refusal reasons, notes and `securityNotes` (shown in the bundle README; a `{when, text}` note only when its condition holds), releases (ordered layers and fragments, each with an optional `when`), where each placeholder comes from, which Secrets the values reference and who creates them, which reference paths go into the bundle |
| `notGenerated` | Choice sets no reference architecture covers (a platform, region count and storage the graph allows), with the product or reference constraint that refuses them |

### Rules `check` enforces

- Layers set deployment and connectivity only: **no** `extraConfiguration`, **no** component `enabled`,
  **no** `image` of a component (the catalog pins them), **no** `global.topology`, **no** credential in
  clear (a key or env name ending in password, secret, token, credentials or private key must be an
  `existingSecret`/`secretKeyRef`).
  - One image is allowed: an `orchestration.initContainers[*].image` that is exactly the chart's
    `camundaPlatform.imageByParams` template for the Orchestration Cluster. The chart renders init
    containers through `tpl`, so the container runs the image the catalog pins, digest included (the
    cross-region DNS gate of the multi-region targets).
  - Not a credential: an env value that is the `mountPath` of a volume in the same values (a key file
    mounted from a Secret, as the OpenShift gRPC TLS key), and the Route annotation
    `route.openshift.io/destination-ca-certificate-secret`, which names a Secret.
- Fragments are mappings targeting a `*.extraConfiguration` values path of a known component.
- Placeholders are `${NAME}` and declared; any other `$` is refused because `envsubst` would expand it,
  except the forms `envsubst` with an explicit variable list leaves alone and the container needs at
  runtime: `$(` (a Kubernetes dependent variable such as `$(K8S_NAME)`, or a shell command substitution)
  and `$name` in lower case (a shell variable of an init container script). `${name:-default}` is refused.
- Every id a target names exists; every `when` uses known choices and options; every `derivedFrom`,
  reference and bundle path exists; a `combined` target has exactly one release.
- A release that turns off the built-in Camunda exporter (`autoconfigure-camunda-exporter: false`)
  does not use `camunda.data.secondary-storage.retention`, which only reaches that exporter; dual-region
  sets `history.retention` on each region's exporter instead.
- `check` warns, without failing, when `chart.source.commit` differs from the pin of
  `generic/kubernetes/single-region/procedure/build-camunda-chart.sh` in the working tree. `bundle`
  refuses a `--reference-ref` whose copy of that script builds another chart commit, and always ships
  the script: the chart the user builds is the chart the values were validated against.
- The generated `deploy-helm.sh` checks the chart it installs: its `Chart.yaml` version, and, when the
  chart directory is in a git checkout (as `build-camunda-chart.sh` leaves it), that the git tree of
  the directory is `chart.source.tree` and its tracked files have no local changes. A chart from
  another commit or a `CAMUNDA_HELM_CHART_GIT_REF` override is refused unless
  `CAMUNDA_BUNDLE_ALLOW_OTHER_CHART=true` is set. A chart directory outside git (an archive, a
  published chart) is checked by version only, with a warning.

### Support status

| Status | Meaning |
|---|---|
| `validated` | The reference's CI deploys this option (`.github/workflows-config/*/test_matrix.yml`) |
| `reference` | The reference's published values or docs cover it; CI does not deploy it |
| `product` | From the product documentation only; rendered by `helm template`, never deployed |

A bundle's status is the weakest of its target's status and of each chosen option. All targets are
`reference` today, because CI deploys the reference's own values files, not the generated ones, and
every retention answer is `product` (no reference configures retention), so every bundle is currently
`product`. An option a target does not list is refused with the target's `refusals` reason. A target's own
`constraints` (same shape as the catalog's) refuse options it accepts one by one but not together: the
single-region targets accept the built-in sign-in and no management plane only with each other, and only
behind port-forward.

## Resolution and merge semantics

`tools/bundle.py resolve` is the reference algorithm:

1. Refuse unknown choices or options, an unsupported or mismatching topology, then select the one
   target whose `match` holds (or refuse with the `notGenerated` reason).
2. Refuse when a `constraints` rule fails, when a chosen option is not listed for the target, or when one
   of the target's own `constraints` fails.
3. For each release, merge the layers whose `when` holds, in catalog order:
   - maps merge key by key, a later scalar wins (recorded in the lock as an override);
   - lists whose items all have a `name` (env, volumes) merge by name, in place, new names appended;
   - **any other list set by two layers to different values is an error**, and a type change is an error.
4. Write `<values>.enabled` for every component from the `components` rules. A disabled component
   keeps nothing but `enabled: false`.
5. Set the pinned images of enabled components.
6. Build `extraConfiguration` from the fragments whose `when` holds and whose component is enabled:
   fragments for the same values path and file are deep-merged (a disagreeing value is an error), and
   each file becomes one `{file, content}` item. A layer may not have set that path.
7. Refuse the result if it holds a credential in clear or a placeholder the target gives no source for.

### Why not Helm's or deploy-camunda's merge

Helm replaces lists: `-f oidc.yml -f retention.yml`, each with one `orchestration.extraConfiguration`
item, keeps only the retention item. The regression test
`ExtraConfigurationRegressionTest` shows the loss with Helm semantics and checks that the generator
keeps all three `orchestration` files of the RDBMS + HTTPS case.

### Reuse from `deploy-camunda` (camunda-platform-helm)

| Reused (semantics, re-implemented here) | Source |
|---|---|
| Deep map merge, later scalar wins | `scripts/deploy-camunda/deploy/merge.go`, `deepMergeMaps` |
| Name-keyed list merge, in place, new names appended | `merge.go`, `isNameKeyedArray`, `mergeByName` |
| Ordered layers (base → identity → persistence → platform → feature) resolved to one merged file | `scripts/camunda-core/pkg/scenarios/scenarios.go`, `(*DeploymentConfig).ResolvePaths` (`LayeredConfig` is a deprecated alias); `cmd/prepare_values.go` |
| Offline render as the validation step | `prepare-values` + `helm template` |

| Deliberately different | Why |
|---|---|
| Other lists: error instead of `appendUnique` | Appending two different items for one `extraConfiguration` file mounts the file twice; failing makes the conflict visible |
| Type change: error instead of later-wins | A map replaced by a scalar silently drops a subtree |
| Missing layer: error instead of skipped (`(*DeploymentConfig).ResolvePaths` only adds optional layers that exist) | A typo in the catalog must not produce a valid-looking bundle |
| Placeholders kept as `${NAME}`, substituted at deploy time | Environment substitution at generation time bakes values (and possibly secrets) into the bundle |

| Excluded (CI-only) | |
|---|---|
| The scenario catalog under `charts/camunda-platform-8.*/test/integration/scenarios` | Test clients and their secrets, `venom` clients, development sizing, test ingress hosts |
| `imports:`, interactive prompts, `.env` files, registry credentials, cluster/kube access, Auth0/Entra helpers, matrix runners | Not part of a customer bundle |

deploy-camunda is Go in another repository; the generator does not call it at runtime. If both should
share one implementation later, the semantics above are what it has to keep.

## Combined versus multi-release

| Topology | Generated | Releases |
|---|---|---|
| `combined` | yes | One release (`camunda`) holding every enabled component |
| `multi-cluster` | yes (EKS and ROSA dual-region, EKS multi-region RDBMS) | One combined release per region, each with its namespace and kube context, all forming one Orchestration Cluster; per-region layers add the zone (index on dual-region, name on the zone-aware multi-region) and the advertised host |
| `split` (separate Hub, Orchestration, Optimize releases, `global.topology`) | **no** | Refused: documented for the product, but no reference architecture here deploys or tests it |

A choices file may set `topology:`; it must equal the target's, otherwise the generation fails.

The namespaces, kube contexts, zone names and cluster IDs of the multi-cluster targets are the defaults
of the reference procedures, written into the values (advertised hosts) and into `deploy-helm.sh`. A
bundle README says so; with other names, the user edits both.

| Target | Releases (namespace, kube context) | Cross-cluster |
|---|---|---|
| `eks-dual-region` | `camunda-london` on `cluster-london`, `camunda-paris` on `cluster-paris` | CoreDNS forwarding between the VPCs |
| `rosa-dual-region` | `camunda-cluster-region-0` on `cluster-region-0`, `camunda-cluster-region-1` on `cluster-region-1` | Submariner (`*.svc.clusterset.local`) |
| `eks-multi-region-rdbms` | `camunda` on `cluster-london`, `cluster-paris`, `cluster-zurich` | Submariner, Transit Gateway; one Aurora Global Database |

## Bundle layout

```text
camunda-<minor>-<target>-<choices digest>/
├── README.md                    # status, choices, components, placeholders, Secrets, deploy/update/destroy
├── camunda-bundle.lock.json     # every input pin and every file's sha256
├── deploy-helm.sh               # checks placeholders, envsubst, chart version and tree check, helm upgrade --install
├── helm/<release>.values.yml    # final merged values, one per release
└── reference/...                # Terraform roots + local modules + procedures, at reference.commit
```

`camunda-bundle.lock.json` records: generator and catalog version and sha256, chart version, commit and
tree, images with digests, target, support status per option, choices, enabled components, per release
the applied layers, fragments and overrides, placeholders with their source, Secrets with their
creator, the reference commit, third-party Terraform modules with their versions, and the sha256 of
every file. The zip is store-only with sorted entries and fixed timestamps: the same inputs give the
same bytes.

The `reference/` files are read from git at `--reference-ref` (`git ls-tree`/`cat-file`), never from the
working tree, so local edits cannot leak in. `test/` and `tests/` directories are left out.

## What the docs generator consumes

| Input | Command / file | Use |
|---|---|---|
| Contract | `tools/bundle.py contract --out catalog.json` (catalog with layers and fragments inlined, each with sha256, plus `catalogSha256`) | Options, refusals, support status and notes to show per target, without reading YAML layers |
| Accepted choice sets | `tools/bundle.py matrix --out matrix.json` | Every choice set each target accepts with its status, and the refusal reasons with counts. Lets the UI grey out refused answers without re-implementing resolution |
| Bundle | `tools/bundle.py bundle --choices <answers> --reference-ref <tag or commit>` | The downloadable artifact |

Input of a generation: a choices file (`graphVersion`, `choices` keyed by graph question id, optional
`topology`). `graphVersion` is required and must equal the catalog's `graph.version`: option ids only
mean what this catalog maps for that graph. The lock records it under `graph`. Output: the bundle
directory and optional zip; exit code 2 with one `ERROR:` line naming the refused choice and its reason.

The docs generator should pin a catalog by `catalogVersion` and `catalogSha256` and check that its graph
version equals `graph.version`; a mismatch means the catalog has not been mapped to the new graph yet.

The docs read all of this from the [reference snapshot](../../../scripts/reference-snapshot/README.md):
every accepted choice set already bundled by `tools/bundle.py` at a pinned commit, and every refusal
with its reason. The contract above is in it as data. The snapshot adds a provider lock to each
Terraform root and vendors the EKS, IAM, KMS and VPC modules, and the bundle locks record them
(`thirdParty[].vendoredAt`).

## Versioning and upgrades

- `catalogVersion` is semver: patch for pins and fixes that do not change any rendered value, minor for
  new targets, options or layers, major for a contract change (field meaning, merge semantics). The
  `apiVersion` changes with the major once the contract leaves `v1alpha1`.
- `stable/8.x` branches carry their own catalog; the docs for one Camunda minor read that branch.
- When Renovate bumps the chart pin in `build-camunda-chart.sh`, `check` warns and the pull request
  stays green; bundles keep being generated from a reference commit with the catalog's pin. Moving the
  catalog forward is a separate change: `tools/bundle.py pin-chart --chart-repo <camunda-platform-helm
  clone>` rewrites the chart commit, tree and image digests, then revalidate (`validate-bundle.sh`) and
  regenerate the example with a reference commit that carries the new pin.
- A user upgrades by regenerating the bundle with the same choices (they are in the lock) against the
  newer catalog, comparing the two locks, and running `deploy-helm.sh` again.

## Unsupported combinations

Refused with a reason, never generated: `split` topology; built-in sign-in with Management Identity or
Hub, or with HTTPS (the chart's initial users stay behind port-forward); Keycloak or external OIDC without
Management Identity; external OIDC without HTTPS; Optimize without Management Identity or with RDBMS
storage; browser design without Hub; dual- and multi-region with any sign-in but basic, TLS ingress,
Optimize, Identity or Hub; backups where the reference creates no backup bucket; RDBMS on two regions
(dual-region supports Elasticsearch only); Elasticsearch or OpenSearch on three regions; more than one
region on AKS, GKE, and three on ROSA (no reference); ECS and EC2 (not Kubernetes). Run `matrix` for the
full list of each target.

## Follow-ups

- A CI job that deploys a generated bundle, so a target can become `validated` (today: `reference`).
- Retention: the fragments set the minimum age or TTL, but `weeks` and `years` render the same values;
  the user picks the duration. Long retention with Optimize needs sizing guidance.
- Graph questions for IRSA and OpenShift SCC; until then SCC is always `force` and IRSA is not generated.
- The basic-authentication bundles (dual- and multi-region, and single region with the built-in sign-in)
  keep the chart's initial users, whose passwords the chart writes into ConfigMaps: the bundle README says
  to replace them. A chart option to read them from a Secret would close it, and would let the built-in
  sign-in be exposed over HTTPS.
- Without the management plane, the single-region Terraform still creates the management database
  (Aurora, Azure Database for PostgreSQL, Cloud SQL) or the procedures its PostgreSQL clusters: the bundle
  README says which to skip. Generating the Terraform from the answers would drop them.
- Create `identity-secret-for-components` for Keycloak outside CI (today only a CI script does).
- Terraform inputs (region, names, backend) are copied as the reference has them; generating them from
  the graph is the later Terraform-generation task.
- Deploy the new GKE reference in CI (`gcp/kubernetes/gke-single-region`): it is validated offline only.
- The Find Your Architecture graph lists `gcp-gke` as guidance without Terraform, and ROSA with
  Elasticsearch only; its references can name the GKE reference and the ROSA RDBMS declination. That does
  not change option ids or the graph version this catalog maps.
