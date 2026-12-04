# Guided ECS reference architecture (proof of concept)

> **Status: preview.** A reference architecture, not production-ready. The stages are validated
> offline (see [Validation](#validation)); no stage set has been applied in AWS by CI yet.

Camunda 8 on ECS Fargate, built from stages. Each stage is its own Terraform root: it takes
variables, produces outputs, and can be used on its own. A stage's outputs are the next
stage's variables, so bringing something you already have means passing its IDs and
skipping the code that would have created it.

| # | Stage | Root | Takes from | Produces |
|---|-------|------|------------|----------|
| 1 | Network | [`network`](terraform/network) | nothing, or your VPC IDs | `vpc_id`, `vpc_cidr`, `private_subnet_ids`, `public_subnet_ids`, `private_route_table_ids` |
| 2 | Compute | [`compute`](terraform/compute) | network | ECS cluster, task execution role, security groups, secrets key, registry credentials |
| 3 | Object storage | [`object-storage`](terraform/object-storage) | nothing | backup bucket, one node ID lease bucket per zone, access policies |
| 4 | Secondary storage | [`storage`](terraform/storage) | network, compute | `secondary_storage` connection settings, IAM connect policies |
| 5 | Exposure | [`exposure`](terraform/exposure) | network, compute | listeners, `public_base_url` |
| 6 | Identity | [`identity`](terraform/identity) | compute, exposure | `oidc` object or `null` (basic authentication) |
| 7 | Camunda | [`camunda`](terraform/camunda) | all of the above | Orchestration Cluster and Connectors |

[`procedure/compose.sh`](procedure/compose.sh) applies them in order and wires the outputs of
one stage into the variables of the next. It is the only place that knows the wiring; run a
stage by hand with `terraform apply -var-file=...` if you prefer.

```bash
export TF_STATE_BUCKET=my-state-bucket TF_STATE_REGION=eu-west-1
./procedure/compose.sh apply examples/greenfield      # new VPC
./procedure/compose.sh apply examples/byo-vpc         # existing VPC
```

## The management plane

The management plane is Camunda Hub and Management Identity. It is deployed once for the whole
estate and serves several Orchestration Clusters: one Camunda Hub connects to all of them.
Management Identity and the clusters sign in against an OIDC provider, which this directory can also
deploy. The management plane is deployed with `PLAN=management`, with the same network, compute,
storage, and exposure stages as a cluster, and three more:

| Stage | Root | Takes from | Produces |
|-------|------|------------|----------|
| OIDC provider | [`oidc-provider`](terraform/oidc-provider) | network, compute, exposure, storage | `clusters` (one `external_oidc` object per Orchestration Cluster), `management` |
| Management Identity | [`management-identity`](terraform/management-identity) | the stages above, OIDC provider | `internal_url`, `hub_authorization_enabled` |
| Camunda Hub | [`hub`](terraform/hub) | the stages above, Management Identity, `cluster_registration` of each cluster | `public_url`, `clusters` |

Each Orchestration Cluster then runs its identity stage with `authentication_mode = "oidc"` and the
`clusters` entry of the OIDC provider as `external_oidc` (`examples/management-plane/cluster`), and
its Camunda stage publishes `cluster_registration`, which goes into the `clusters` of the Camunda
Hub stage. The next section shows how `compose.sh` hands both over. The databases of the three components are declared in the storage stage (`databases`):
the storage stage creates the roles and the passwords, and the components read them from its output.

The management plane keeps its state under `management/` and its work files in
`./debug/management` unless you set `STATE_KEY_PREFIX` and `WORK_DIR`, so it never shares them
with a cluster.

### Connecting a cluster to the management plane

`compose.sh` hands the outputs over; nothing is copied by hand. The order matters: Camunda Hub
needs at least one cluster, and each cluster needs its clients from the OIDC provider.

```bash
export TF_STATE_BUCKET=my-state-bucket TF_STATE_REGION=eu-west-1
export CLUSTER_REGISTRATIONS_DIR=./debug/registrations
MGMT=./debug/management/stages

# 1. The management plane without Camunda Hub.
PLAN=management SKIP_STAGES=hub ./procedure/compose.sh apply examples/management-plane

# 2. Each cluster, in the VPC of the management plane, signed in against its OIDC provider.
CLUSTER_ID=emea STATE_KEY_PREFIX=emea/ WORK_DIR=./debug/emea SKIP_STAGES=network \
  NETWORK_OUTPUTS_FILE=$MGMT/network.outputs.json \
  OIDC_PROVIDER_OUTPUTS_FILE=$MGMT/oidc-provider.outputs.json \
  ./procedure/compose.sh apply examples/management-plane/cluster

# 3. Camunda Hub, connected to every registered cluster.
PLAN=management ONLY_STAGES=hub ./procedure/compose.sh apply examples/management-plane
```

| Variable | What it hands over |
|----------|--------------------|
| `CLUSTER_ID` | The name of the cluster in the `clusters` of the OIDC provider stage. Declare it there before the provider first starts: the realm is imported once. |
| `OIDC_PROVIDER_OUTPUTS_FILE` | The identity stage of the cluster gets `authentication_mode = "oidc"`, `external_oidc = clusters[CLUSTER_ID]`, and the administrator of the realm as `admin_claim_value`. |
| `NETWORK_OUTPUTS_FILE` | The cluster runs in the VPC of the management plane: Camunda Hub reaches it through service discovery names that only resolve inside that VPC. Like every `<STAGE>_OUTPUTS_FILE`, it skips the stage it replaces, so no second VPC is created. |
| `CLUSTER_REGISTRATIONS_DIR` | The apply of a cluster writes its `cluster_registration` to `<CLUSTER_ID>.json`, and its destroy removes it. The Camunda Hub stage connects to every cluster in the directory. Apply the hub stage again after adding or removing a cluster. |

`compose.sh` refuses a handoff that cannot work, and says why: an OIDC provider without
`CLUSTER_ID`, a `CLUSTER_ID` that the provider does not know, a registration directory without
`CLUSTER_ID`, and a Camunda Hub stage with no registered cluster. Serve each cluster with TLS on
the hostname declared as its `base_url` in `oidc-provider.tfvars`: the provider redirects there
after the sign-in. To destroy, reverse the order: the hub stage (`ONLY_STAGES=hub ... destroy`),
then each cluster, then the rest of the management plane, from the directory that holds the
`./debug` of the applies: the outputs and registrations there are the inputs of the destroy.

What this covers, and what it does not:

- **Covered:** one management plane and one or more single-region Orchestration Clusters in the
  same VPC and region, each with its own ECS cluster, database, and load balancer.
- **Not covered:** an Orchestration Cluster in another VPC or region. Camunda Hub would need a
  route and DNS resolution to it, which nothing here sets up. In particular, this reference does
  not support a dual-region Orchestration Cluster (`EVOLVE-DUAL.md`) connected to Camunda Hub.
- **Versions:** Management Identity has no 8.11 image yet: the stage runs `camunda/identity:8.10.7`
  next to Camunda Hub `8.11.0-alpha2`. The databases of the management plane live on the Aurora
  PostgreSQL 18 cluster of the storage stage, while the supported environments list Aurora
  PostgreSQL 13 to 17 for Management Identity. Check both against the supported environments of
  your version before you rely on them.
- **Validation:** offline tests of the handoff (`test/test_compose.py`) and mocked
  `terraform test`. No deployment has run it yet.

## Growing to a second region

[`EVOLVE-DUAL.md`](EVOLVE-DUAL.md) is the runbook: the delta only, with each step marked verified
or not verified. It adds two optional roots, [`interconnect`](terraform/interconnect) and
[`global-database`](terraform/global-database), runs the same stages again in the new region, and
adds a zone to the running cluster with [`procedure/add-zone.sh`](procedure/add-zone.sh). The
variables are in [`examples/dual`](examples/dual).

## Design points

- **Zone-aware brokers from day one.** The Orchestration Cluster runs with one zone and three
  brokers (`<zone>_0` to `<zone>_2`), replication factor 3. Growing to a second region later
  adds a zone through the management API; it does not rename or renumber the existing brokers.
  Increasing the number of brokers is fine; reducing it is not possible without losing data.
- **An internal load balancer for the brokers from day one.** The examples set `enable_raft_nlb` and
  `enable_raft_listener`. Nothing uses it in a single region, but it is what lets the second region's
  brokers join later without Terraform replacing the Orchestration Cluster ECS service.
- **One node ID lease bucket per zone.** On ECS a broker leases its node index from S3, with
  conditional writes scoped to the bucket. A lease bucket is never shared between zones or
  clusters.
- **Secondary storage starts as a standalone Aurora cluster.** It converts in place to an
  Aurora Global Database, but not from `db.t3`/`db.t4g`: start from an r-class or an Aurora
  Serverless v2 instance if you plan to grow.
- **No remote state between stages.** The roots only read variables.

## Choices of a single-region cluster

| Choice | Variable | Default |
|--------|----------|---------|
| Backups | `create_backup_bucket` in `object-storage`. `false` creates no bucket, and the Camunda stage then receives `backup_bucket_name = null` and configures no backup store: no backup can be taken and nothing can be restored. | `true` |
| Database capacity | `db_instance_class` in `storage`: a provisioned class, or `db.serverless` for Aurora Serverless v2, sized by `db_serverless_capacity` (ACUs, 0.5 to 256 in steps of 0.5, minimum 0.5: no auto-pause). `global-database` has the same pair for the secondary. | `db.t3.medium` |
| Images | `orchestration_cluster_image` and `connectors_image` in `camunda`, `restapi_image` and `websockets_image` in `hub`, `image` in `management-identity` and `oidc-provider`. The version that Camunda Hub is told a cluster runs is derived from the tag of `orchestration_cluster_image`; set `camunda_version` when you pin by digest only. | see below |
| Access | `limit_access_to_cidrs` in `exposure`. Required: `["0.0.0.0/0"]` opens the load balancers to the internet and has to be written down. | none |

The defaults follow `.camunda-version` (8.11) on the `next` channel: `camunda/camunda` and
`camunda/connectors-bundle` `8.11.0-alpha2`, Camunda Hub `8.11.0-alpha2`. These are pre-releases;
no 8.11 release exists yet. Pin released images for anything but a trial. Management Identity has
no 8.11 image: it stays on `camunda/identity:8.10.7`.

## Deploy, update, destroy

`compose.sh apply` runs the stages in order, `compose.sh destroy` in reverse. Each stage has its own
state, `<STATE_KEY_PREFIX><stage>/terraform.tfstate` in `TF_STATE_BUCKET`; the state key is part of
the contract of a stage, so keep the prefix of a deployment once it exists. `plan` only works once
the stages before it have been applied.

To update, apply again with the new reference version or variables. What a change touches stays in
its stage:

| Stage | Owns | A change there |
|-------|------|----------------|
| `network` | VPC, subnets, NAT gateways (nothing with `byo_vpc`) | Changing `cidr` or the zones replaces the VPC and everything in it: treat it as a new deployment. |
| `compute` | ECS cluster, roles, security groups, KMS key of the secrets | In place. A destroy deletes the KMS key after its waiting period: the secrets of the later stages become unreadable. |
| `object-storage` | Backup bucket, one lease bucket per zone | `create_backup_bucket = false` on a running deployment deletes the backup bucket, which fails while it holds backups unless `force_destroy = true`. Turning it back on creates an empty bucket. |
| `storage` | Aurora cluster, its secrets and IAM policies | Changing `db_instance_class` (also to and from `db.serverless`) modifies the instances in place, with a restart. Changing the engine version is an upgrade. |
| `exposure` | Load balancers and listeners | In place, except `enable_raft_nlb`, which adds a load balancer. |
| `identity` | IAM policy that reads the client secrets | In place. |
| `camunda` | Orchestration Cluster and Connectors ECS services, their secrets | A new image or a backup switch rolls the tasks. Never lower the number of brokers. |
| management plane | OIDC provider, Management Identity, Camunda Hub | State under `management/` by default. Destroy the hub stage, then the clusters, then the rest. |

`compose.sh` reads the inputs of each stage from the outputs that earlier runs saved in `WORK_DIR` (`./debug/**/stages/*.outputs.json`, and `CLUSTER_REGISTRATIONS_DIR` for the management plane), not from the S3 state: keep that directory with your configuration, or run `apply` once to recreate it before a `plan` or a `destroy`. It holds resource IDs and ARNs only: `compose.sh` leaves sensitive outputs such as passwords out of it (read them with `terraform output -raw` or from Secrets Manager) and writes the files with mode 0600. A destroy does not remove the state bucket, and the buckets of the object storage stage are only
deleted while empty unless `force_destroy = true` (examples only).

### Changes for an existing deployment

For a deployment made from an earlier commit of this directory:

| Change | Effect on the next apply | Reversible |
|--------|--------------------------|------------|
| Optional backup bucket | A `moved` block maps `module.backup` to `module.backup[0]`: nothing is replaced. | Yes |
| Aurora Serverless v2 | Nothing until you set `db.serverless`; the provisioned cluster plans no change. | Yes, in place |
| Image variables, 8.11 defaults | The Orchestration Cluster, Connectors and Camunda Hub roll to the 8.11 pre-release images. Pin the previous images in the variables before the apply to stay where you are. | No: Camunda does not support going back a minor, and there is no upgrade path from a pre-release. Recovery is a restore of a backup taken before the apply, and with `create_backup_bucket = false` there is none. |
| `limit_access_to_cidrs` required | The apply asks for it. Set `["0.0.0.0/0"]` to keep the previous behaviour; no resource changes. | Yes |
| `drop_invalid_header_fields` | The load balancer is updated in place. | Yes |
| Management plane state prefix | `PLAN=management` now uses `management/` and `./debug/management`. Set `STATE_KEY_PREFIX=` and `WORK_DIR=./debug` to keep a management plane deployed with the old keys. | Yes |

## Security defaults and known findings

No secret is written into a variable file: passwords are generated during the apply into Secrets
Manager (encrypted with the KMS key of the compute stage), and OIDC client secrets are referenced by
ARN. The Terraform state holds the generated values: keep the state bucket private and encrypted.

`trivy config` with the repository's ignore file reports nothing. Without it, these findings remain,
each a deliberate trade-off of a reference that has to run without extra infrastructure:

| Finding | Where | Why it stays |
|---------|-------|--------------|
| AVD-AWS-0053 public load balancers | `exposure` | Camunda is reached from browsers and clients; access is limited by `limit_access_to_cidrs`, which is now required. |
| AVD-AWS-0054 plain HTTP | `exposure` | Only without `alb_certificate_arn`; with a certificate, HTTP redirects to HTTPS. Generated bundles refuse the management plane without TLS; with `compose.sh` directly, set a certificate, as `examples/management-plane` does. |
| AVD-AWS-0104 unrestricted egress | `compute`, `exposure` | The tasks pull images and call AWS APIs without VPC endpoints. Restrict egress with endpoints and a proxy in production. |
| AVD-AWS-0077 short backup retention, AVD-AWS-0343 no deletion protection | `storage`, `global-database` | Demo defaults of the shared Aurora modules, so that a destroy is complete. Raise both in production. |
| AVD-AWS-0178 no VPC flow logs, AVD-AWS-0017 log groups without a CMK, AVD-AWS-0133 no Performance Insights | `network`, `compute`, `storage` | Cost and noise for a reference; enable them in production. |

## Bundles

[`bundle/contract.json`](bundle/contract.json) is what a generated Terraform bundle of this
directory may contain: the choices it supports, the combinations it refuses and why (with the gap
they wait for), the warnings, and the stage variables each choice sets. Images come from the stage
defaults, so the contract never repeats a version. A bundle generator, such as the one of the
documentation, reads the contract instead of repeating its rules.

[`bundle/bundle.py`](bundle/bundle.py) is the executable form of the contract:

```bash
python3 bundle/bundle.py check --wiring        # the contract against the stages and compose.sh
python3 bundle/bundle.py render management-plane ./debug/bundles --zip
python3 bundle/bundle.py render two-regions ./debug/bundles    # refused: exit 2 and the reasons
python3 bundle/bundle.py verify <unpacked bundle>              # every file against its lock
```

A bundle holds the stages it needs and their local modules from this repository, with their
provider locks, `config/<plan>/<stage>.tfvars` generated from the choices, a `deploy.sh` that runs
`compose.sh` in the right order and refuses to start while a `REPLACE_ME_` placeholder is left,
a README, and `camunda-bundle.lock.json` with the choices, images, provider versions, warnings,
placeholders and the sha256 of every file. The zip is store-only, sorted, with fixed dates: the
same contract, reference tree and choices give the same bytes. Rendered from git, the VPC module
of the network stage still comes from the Terraform registry at `init`. The documentation does not
render bundles itself: it serves them from the
[reference snapshot](../../../scripts/reference-snapshot/README.md), which renders every supported
choice set with `bundle.py` at a pinned commit. In the snapshot the VPC module is vendored, and the
lock records it and the patch that points the network module at it.

## Validation

All of it is offline: providers are mocked, nothing is planned or applied in AWS.

```bash
just ecs-guided-validate          # or aws/containers/ecs-guided/test/validate.sh [--all]
```

It runs `terraform fmt`, then for every stage `init -backend=false -lockfile=readonly`, `validate`,
`terraform test` and `tflint`, and checks that no provider lock changed. It runs the unit tests of
`compose.sh` (`test/test_compose.py`) and of the contract (`bundle/test_bundle.py`), checks every
supported choice set against the stage variables and the wiring of `compose.sh`, checks that the
refused examples are refused, and builds each golden bundle twice (different umask, time zone and
working directory) to compare the zips. Each golden bundle is then unpacked, verified against its
lock, and type-checked: every stage is initialized from its lock and planned with mocked providers,
the generated tfvars and the wiring that `compose.sh` would pass, with the placeholders replaced by
the examples of the contract. `--all` does the same for every supported choice set. CI runs it in
the `Internal - Global - Lint Terraform Test` workflow, and pre-commit runs the contract check and
the unit tests.

## Not part of this reference yet

- An apply in AWS of any stage set: nothing here has been deployed by CI.
- Two or more regions as a bundle (`EVOLVE-DUAL.md` is a runbook), transit gateways and three regions.
- Camunda Hub connected to clusters outside the management plane's VPC, and a management plane with
  your own OIDC provider.
- Adding an Orchestration Cluster to a running OIDC provider: the realm is imported when the provider
  starts for the first time, so a cluster that you add later is registered in the provider's
  administration console with the values of the `clusters` output.
- Load tests and generated golden plans.
