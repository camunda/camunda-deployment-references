# Camunda Reference Architecture Release Notes

## 8.11 (unreleased)

Changes will appear here during the development cycle.

### AWS ECS Fargate

- Added a guided, composable reference architecture for Amazon ECS under `aws/containers/ecs-guided`: separate Terraform roots for the network, compute, secondary storage, object storage, exposure, identity, and Camunda stages, each taking the outputs of the stages before it as variables. The network stage accepts an existing VPC.
- Added the management plane as stages: Management Identity and one Camunda Hub that connects to several Orchestration Clusters, plus the OIDC provider that they and the clusters sign in against.
- Added a runbook and Terraform roots (`interconnect`, `global-database`) to grow a single-region deployment into two regions by adding a zone to the running cluster.
- Added the `network` and `s3-bucket` modules. The `orchestration-cluster` module takes optional `zone`, `zones`, `lease_bucket_name`, and `lease_access_policy_arn` inputs, and the `aurora` module an optional `global_cluster_identifier`. The existing references keep their behavior.
- The guided ECS stages can run without a backup bucket (`create_backup_bucket = false`) and on Aurora Serverless v2 (`db_instance_class = "db.serverless"` with `db_serverless_capacity`). The `aurora` and `aurora-global-member` modules take an optional `serverlessv2_scaling_configuration`; without it the existing references keep their behavior.
- `compose.sh` connects a guided ECS cluster to the management plane: it wires the cluster's OIDC clients and registers the cluster with Camunda Hub (`CLUSTER_ID`, `OIDC_PROVIDER_OUTPUTS_FILE`, `CLUSTER_REGISTRATIONS_DIR`). Only clusters in the management plane's VPC are covered.
- The guided ECS stages expose their images, default to the 8.11.0-alpha2 pre-release images, and commit their provider locks. `limit_access_to_cidrs` of the exposure stage is required.
- Added `bundle/contract.json`, the supported and refused choices of a Terraform bundle of the guided ECS reference, with `bundle.py` and an offline validation (`just ecs-guided-validate`) that CI runs in the Terraform test workflow.

### AWS ECS Fargate and AWS EKS

- ECS and EKS `aurora_settled_global()` waits until a global cluster member reports `IsWriter` before the failover reads the topology. Before, it could read a topology with no writer right after a global cluster membership change. Tune it with `AURORA_WRITER_TRIES` (default 12) and `AURORA_WRITER_POLL_SECONDS` (default 15) ([#3971](https://github.com/camunda/camunda-deployment-references/pull/3971)).

### Reference snapshot

- Added `scripts/reference-snapshot`: one deterministic snapshot per reference commit, the pinned input of the Find Your Architecture bundle generator in the docs. Its `manifest.json` lists every choice set of the guided ECS bundles and the Kubernetes production bundles, either resolved by their own generators into files by sha256 with the zip's sha256, or refused with the reasons. The reference tree vendors the third-party Terraform modules (VPC, EKS, KMS, IAM) at pinned upstream commits and adds provider locks to the Kubernetes roots, so a bundle needs no GitHub or registry module download. `SHA256SUMS` covers the artifacts, for checksum checks and a build attestation. `bundle.mjs` is the reference implementation for the docs. CI builds the snapshot twice, compares the bytes and validates every root offline. `release.py` prepares the release assets of a tag: a zip per bundle, which the docs link to directly, `docs-manifest.json` mapping every choice set to its asset or its refusal, and the full snapshot, all covered by `SHA256SUMS`; it creates a draft release only when asked, never marked latest, and a pre-release unless the tag is `X.Y.Z`. The workflow `internal_global_reference_snapshot_release.yml`, dispatched by a maintainer on a tag and approved in the `reference-release` environment, builds the assets, attests them with one build provenance, verifies it, and uploads the draft; a maintainer publishes it. A Renovate bump of a vendored module (VPC, EKS, IAM, KMS) fails that CI step until the new version is pinned in `scripts/reference-snapshot/config.json` (`snapshot.py pin-vendor`).

### AWS ROSA HCP

- The `rhcs` provider constraint skips version 1.7.11, which was published without its provider binary. `terraform init` failed with `provider binary not found` ([#3818](https://github.com/camunda/camunda-deployment-references/pull/3818)).
- OpenShift installs with gRPC TLS now trust the service CA through `global.tls.caBundle`. `procedure/install-chart.sh` runs `procedure/create-service-ca-secret.sh` before Helm, and the overlay mounts the `camunda-platform-service-ca` Secret as required. Run that script before `helm install` if you do not use `install-chart.sh` ([#3972](https://github.com/camunda/camunda-deployment-references/pull/3972)).
- The dual-region `install-subctl.sh` installs the `subctl` version of the Submariner that ACM installed. It reads the version from the installed CSV of the `submariner` Subscription in `CLUSTER_0` and `CLUSTER_1`, and stops with an error if the two versions differ. Before, it installed a fixed `subctl` version, which could differ from the Submariner of the clusters: `subctl export service` 0.25 against Submariner 0.24 fails with `the server could not find the requested resource` ([#4219](https://github.com/camunda/camunda-deployment-references/pull/4219)).

### Generic Kubernetes and local Kind

- Added `generic/kubernetes/production-bundles` (`v1alpha1`): a catalog that maps Find Your Architecture answers to final merged Helm values for the EKS single-region, EKS single-region RDBMS, EKS dual-region and AKS single-region references, and a generator that bundles them with the reference Terraform, procedures, pinned chart and image digests, checksums and instructions. Application settings go into component `extraConfiguration`, and the generator refuses list merges that Helm would silently drop. The values are rendered by `helm template`, not deployed by CI yet. Example: `examples/eks-single-region`.
- The production bundles cover every supported provider path: AKS RDBMS, ROSA single region (Elasticsearch and the CloudNativePG RDBMS declination, OpenShift Routes, SCC and service CA), ROSA dual-region (Submariner), EKS multi-region RDBMS (three releases, zone-aware partitioning, experimental) and the new GKE references. Choice sets no reference covers are refused with the product or reference constraint. One example per provider under `examples/`, regenerated with `tools/regenerate-examples.sh`. Still render-validated only.
- The production bundles accept the default answers of Find Your Architecture: the single-region targets (EKS, AKS, GKE and ROSA, search and RDBMS) take the built-in sign-in without a management plane (basic authentication, no Management Identity, Keycloak or Camunda Hub, behind port-forward), and the EKS and ROSA dual-region and EKS multi-region targets take `connect: no` (no Connectors). Catalog 0.3.0. Every default path of Find Your Architecture now has a bundle except EC2 single region and ECS dual-region, which stay without one until a later bundle family packages those references; the docs link to their guides.
- Added `keycloak-grant-identity-admin-api.sh` to the operator-based Keycloak, run after the Camunda Helm install by the Kind deploy procedures and the AKS, EKS, ROSA and operator-based test workflows. It assigns the `kc-admin-api` client scope to Identity's `camunda-identity` client. Keycloak 26.8.2 requires it on the Admin REST API (CVE-2026-19688), and without it Management Identity stops at startup with HTTP 401 ([camunda/camunda#69230](https://github.com/camunda/camunda/issues/69230)).

### Google Cloud

- Added the Google GKE reference architectures `gcp/kubernetes/gke-single-region` (Elasticsearch in the cluster) and `gcp/kubernetes/gke-single-region-rdbms` (Cloud SQL for PostgreSQL as secondary storage), with the modules `gcp/modules/{network,gke,kms,postgres-db}`: a regional GKE cluster with private nodes, Workload Identity, Kubernetes Secrets encrypted with Cloud KMS and a control plane restricted to authorized networks, Cloud SQL with a private IP only, and Contour, cert-manager and external-dns on Cloud DNS. They are validated offline (`terraform validate`, tflint, trivy, checkov); no CI job deploys them yet.

### CI

- A scheduled workflow sends each new failure of a non-PR CI run to OpenSRE for an AI diagnosis, and posts the result in the thread of the Slack failure alert. The diagnosis is marked as unverified. OpenSRE runs in a job with no permissions and receives only the OpenRouter key ([#4421](https://github.com/camunda/camunda-deployment-references/pull/4421)).
- The lint hooks and the tool installer no longer use third-party pre-commit hook repositories or asdf plugins. `.pre-commit-config.yaml` takes the hooks from camunda/infraex-common-config, `.tool-versions` lists the tools that the hooks run, and `just install-tooling` and the `asdf-install-tooling` action install them from the vendors' release pages. Before, the hooks came from ten third-party repositories and the tools from asdf plugins ([#4367](https://github.com/camunda/camunda-deployment-references/pull/4367)).
- The EKS golden plans use node group `release_version` `1.37.3`, up from `1.37.1`. The SSM AMI lookup now returns the newer release, and the `compare` jobs of the five EKS modules failed against the old golden files ([#4395](https://github.com/camunda/camunda-deployment-references/pull/4395)).
- The capacity slot retries a failed AWS quota or usage lookup up to 4 times with a linear backoff before it fails the run. Before, one transient AWS error, such as HTTP 408, failed the run. Tune it with `LOOKUP_ATTEMPTS` (default 4) and `LOOKUP_BACKOFF` (default 5 seconds) ([#4123](https://github.com/camunda/camunda-deployment-references/pull/4123)).
- The operator-based `tests/check-keycloak-h2c.sh` waits up to 600 seconds for the Keycloak pods to be ready before it opens the port-forward, and retries the HTTP/1.1 check for up to 60 attempts. Before, it waited only for the Keycloak custom resource, which can stay `Ready` while its pod restarts after a node loss, and the probe failed. The CI step timeout is now 20 minutes ([#4189](https://github.com/camunda/camunda-deployment-references/pull/4189)).
- The EKS jobs of the operator-based test suite run on `ON_DEMAND` nodes, the reference `cluster.tf` default, instead of SPOT. SPOT reclaims drained nodes during the tests, and the PostgreSQL and Elasticsearch pods could not reschedule because their EBS volumes are pinned to one AZ ([#4198](https://github.com/camunda/camunda-deployment-references/pull/4198)).

### AWS EKS, AWS ROSA HCP and Azure AKS

- The procedure scripts that read Terraform outputs or the cloud CLI assign each variable before they export it: `export-helm-values.sh`, `vars-create-db.sh`, `vars-create-os.sh`, `gather-cluster-login-id.sh`, `tfvars-domain.sh`, `tfvars-no-domain.sh` and `storage-account-tf-init.sh`. A shell with `set -e` now stops when such a command fails. Before, `export` hid the failure and the variable stayed empty ([#4050](https://github.com/camunda/camunda-deployment-references/pull/4050)).

## 8.10

Changes since the 8.9 branch point (`206cf69c`), through `a824f23b`, plus the fixes backported to `stable/8.10` since.

### AWS ECS Fargate

- Added the dual-region reference with Aurora Global Database, Transit Gateway networking, and failover/failback procedures ([#2277](https://github.com/camunda/camunda-deployment-references/pull/2277)).
- Added Aurora MySQL as an alternative secondary storage engine for dual-region deployments ([#2914](https://github.com/camunda/camunda-deployment-references/pull/2914)).
- Changed dual-region failover/failback to use the zone management API ([#3482](https://github.com/camunda/camunda-deployment-references/pull/3482)).
- Added OIDC authentication, Management Identity, Keycloak, and Camunda Hub to the single-region reference ([#2917](https://github.com/camunda/camunda-deployment-references/pull/2917)).
- Added optional Prometheus monitoring, benchmark load generation, and AWS FIS chaos procedures ([#3457](https://github.com/camunda/camunda-deployment-references/pull/3457)).
- Added OpenSearch authentication to the dual-region Orchestration Cluster ([#3659](https://github.com/camunda/camunda-deployment-references/pull/3659)).
- Changed dual-region backups to use one shared S3 bucket ([#2832](https://github.com/camunda/camunda-deployment-references/pull/2832)).
- Dual-region failover now runs the Aurora planned switchover when the writer is in the failed region, and failover/failback wait until the switchover completes ([#3578](https://github.com/camunda/camunda-deployment-references/pull/3578)).
- The ECS and EKS Aurora switchover helpers fail at once when a second switchover cancels the pending one, instead of waiting 900 seconds. They return `2` and ask for a rerun when a switchover is still running at the timeout ([#3681](https://github.com/camunda/camunda-deployment-references/pull/3681), backport [#3682](https://github.com/camunda/camunda-deployment-references/pull/3682)).
- ECS and EKS `failback.sh` report the AWS error when `describe-global-clusters` fails. Before, it read the error as an empty topology ([#3681](https://github.com/camunda/camunda-deployment-references/pull/3681), backport [#3682](https://github.com/camunda/camunda-deployment-references/pull/3682)).
- ECS `failback.sh` empties the recovered zone's EFS primary storage before it scales the brokers back up, so they do not rejoin with stale Raft state. It refuses to run while the service is not scaled to 0 ([#3767](https://github.com/camunda/camunda-deployment-references/pull/3767), backport [#3874](https://github.com/camunda/camunda-deployment-references/pull/3874)).
- ECS `failback.sh` requires `--failed-region 0|1`. Before, it defaulted to region 0, the region whose EFS primary storage it wipes ([#3894](https://github.com/camunda/camunda-deployment-references/pull/3894), backport [#3895](https://github.com/camunda/camunda-deployment-references/pull/3895)).

### AWS EKS

- Added the single-region Aurora PostgreSQL secondary storage variant ([#2724](https://github.com/camunda/camunda-deployment-references/pull/2724)).
- Added the experimental multi-region RDBMS reference with Aurora Global Database and Submariner service discovery ([#2940](https://github.com/camunda/camunda-deployment-references/pull/2940)).
- Multi-region bootstrap now declares only running zones. New regions join through the zone management API ([#3547](https://github.com/camunda/camunda-deployment-references/pull/3547)).
- Multi-region service exports now address the chart's per-zone Zeebe Services ([#3658](https://github.com/camunda/camunda-deployment-references/pull/3658), [#3662](https://github.com/camunda/camunda-deployment-references/pull/3662)).
- Replaced ingress-nginx with Project Contour in the single-region reference ([#2623](https://github.com/camunda/camunda-deployment-references/pull/2623)).
- Multi-region failover drains brokers and removes the lost zone ([#3546](https://github.com/camunda/camunda-deployment-references/pull/3546)). Failback validates the partition distribution before re-adding a zone ([#3483](https://github.com/camunda/camunda-deployment-references/pull/3483)).
- Multi-region failover and failback wait until the Aurora global switchover completes, and the procedures wait for the requested zone change ([#3578](https://github.com/camunda/camunda-deployment-references/pull/3578), [#3661](https://github.com/camunda/camunda-deployment-references/pull/3661)).
- Dual-region failback excludes Elasticsearch security feature state from snapshot restores to preserve credentials ([#3335](https://github.com/camunda/camunda-deployment-references/pull/3335)).

### AWS ROSA HCP and generic OpenShift

- Added a CloudNativePG secondary storage variant to the single-region ROSA reference ([#2724](https://github.com/camunda/camunda-deployment-references/pull/2724)).
- Added router TLS secret and HTTP/2 configuration procedures for gRPC access ([#2400](https://github.com/camunda/camunda-deployment-references/pull/2400)).
- Dual-region broker startup now waits for cross-region service DNS ([#2627](https://github.com/camunda/camunda-deployment-references/pull/2627)).

### Azure AKS

- Replaced ingress-nginx with Project Contour ([#2689](https://github.com/camunda/camunda-deployment-references/pull/2689)).
- Changed default node pools to Dsv6 and PostgreSQL Flexible Server compute to Dsv5 ([#2843](https://github.com/camunda/camunda-deployment-references/pull/2843), [#2848](https://github.com/camunda/camunda-deployment-references/pull/2848)).
- Added retries for transient PostgreSQL provisioning failures ([#3561](https://github.com/camunda/camunda-deployment-references/pull/3561)).

### AWS EC2 and Debian

- Installs Camunda 8.10 GA ([#3637](https://github.com/camunda/camunda-deployment-references/pull/3637)).
- Removed hardcoded demo credentials from service configuration templates ([#2423](https://github.com/camunda/camunda-deployment-references/pull/2423)).
- Added authenticated artifact downloads and fixed installation error handling ([#2397](https://github.com/camunda/camunda-deployment-references/pull/2397)).
- Migrated service configuration to unified `CAMUNDA_*` properties ([#3501](https://github.com/camunda/camunda-deployment-references/pull/3501)).

### Generic Kubernetes and local Kind

- Configured operator-managed PostgreSQL with two instances, required pod anti-affinity, and dedicated WAL volumes ([#3463](https://github.com/camunda/camunda-deployment-references/pull/3463)).
- Added a Keycloak readiness procedure to recover from transient OIDC discovery failures ([#2718](https://github.com/camunda/camunda-deployment-references/pull/2718)).

### Changed configuration and removed references

- Replaced standalone Console with Camunda Hub ([#2842](https://github.com/camunda/camunda-deployment-references/pull/2842)).
- Migrated Helm values to chart 15, including `global.host` and zone-aware `orchestration.partitioning` ([#2418](https://github.com/camunda/camunda-deployment-references/pull/2418), [#2424](https://github.com/camunda/camunda-deployment-references/pull/2424), [#3441](https://github.com/camunda/camunda-deployment-references/pull/3441)).
- Removed the Bitnami migration reference and its workflows. The 8.9 branch retains the migration tooling ([#2587](https://github.com/camunda/camunda-deployment-references/pull/2587)).
- Removed remaining ingress-nginx procedures and manifests after the Contour migration ([#3410](https://github.com/camunda/camunda-deployment-references/pull/3410)).
