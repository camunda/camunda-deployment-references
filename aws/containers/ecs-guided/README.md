# Guided ECS reference architecture (proof of concept)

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
| `NETWORK_OUTPUTS_FILE` | The cluster runs in the VPC of the management plane: Camunda Hub reaches it through service discovery names that only resolve inside that VPC. |
| `CLUSTER_REGISTRATIONS_DIR` | The apply of a cluster writes its `cluster_registration` to `<CLUSTER_ID>.json`, and its destroy removes it. The Camunda Hub stage connects to every cluster in the directory. Apply the hub stage again after adding or removing a cluster. |

`compose.sh` refuses a handoff that cannot work, and says why: an OIDC provider without
`CLUSTER_ID`, a `CLUSTER_ID` that the provider does not know, a registration directory without
`CLUSTER_ID`, and a Camunda Hub stage with no registered cluster. Serve each cluster with TLS on
the hostname declared as its `base_url` in `oidc-provider.tfvars`: the provider redirects there
after the sign-in. To destroy, reverse the order: the hub stage (`ONLY_STAGES=hub ... destroy`),
then each cluster, then the rest of the management plane.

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
  Aurora Global Database, but not from `db.t3`/`db.t4g`: start from an r-class instance if you
  plan to grow.
- **No remote state between stages.** The roots only read variables.

## Not part of this proof of concept

Load tests, and generated golden plans. Adding an Orchestration Cluster to a running OIDC provider:
the realm is imported when the provider starts for the first time, so a cluster that you add later is
registered in the provider's administration console with the values of the `clusters` output, the same
way as for an OIDC provider that you run yourself.

## Validation

Each stage has `terraform test` files that run with mocked providers: `terraform init
-backend=false && terraform test` in the root.
