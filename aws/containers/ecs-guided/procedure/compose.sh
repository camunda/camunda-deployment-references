#!/bin/bash
# Applies the stages in order and passes the outputs of each stage to the next one as
# variables. This script is the only place that knows the wiring: every stage is a plain
# Terraform root that takes variables, so you can run one on its own, skip one, or
# replace one with something you already have (see examples/byo-vpc).
#
# Usage: [PLAN=cluster|management] compose.sh <apply|plan|destroy|wiring> <config-dir>
#
#   wiring            writes the variables each stage would receive from the stages before it
#                     to $WORK_DIR/stages/<stage>.wiring.tfvars.json, without running
#                     Terraform. For checks; no state bucket needed.
#
#   PLAN=cluster      (default) network, compute, object storage, storage, exposure, identity and
#                     the Camunda stage: one Orchestration Cluster.
#   PLAN=management   network, compute, storage, exposure, OIDC provider, Management Identity and
#                     Camunda Hub: the management plane, deployed once for all clusters. Its
#                     state keys and work directory default to management/ and
#                     ./debug/management, so that it never shares them with a cluster.
#
# <config-dir> holds one <stage>.tfvars per stage that you configure yourself.
#
# Bring your own VPC without skipping the stage: run the network stage with
# byo_vpc = true. It creates nothing, validates your IDs and exposes them in the same
# outputs, so the stages after it do not know the difference.
#
# SKIP_STAGES="exposure identity"   stages you replace entirely. The stages after them
#                                   then need the values they would have received, in
#                                   their own <stage>.tfvars, following the stage contract,
#                                   or a <STAGE>_OUTPUTS_FILE (below).
# ONLY_STAGES="hub"                 run these stages only; the others are skipped and
#                                   their outputs are read from the previous runs.
#
# plan only works once the stages before it have been applied: their outputs are the
# inputs of the next one.
#
# Environment:
#   TF_STATE_BUCKET, TF_STATE_REGION   S3 backend of the stages (key: <stage>/terraform.tfstate)
#   WORK_DIR                           where generated files go (default ./debug). The saved
#                                      outputs leave out sensitive values, such as passwords.
#   STATE_KEY_PREFIX                   prefix of the state keys, for a second deployment
#                                      (for example "region-b/") that must not share state
#   <STAGE>_OUTPUTS_FILE               JSON of `terraform output -json` to use as the outputs
#                                      of a stage that this run does not create; that stage
#                                      is skipped, as if it were in SKIP_STAGES. For example
#                                      STORAGE_OUTPUTS_FILE (the global-database root in a
#                                      second region), NETWORK_OUTPUTS_FILE (the VPC of the
#                                      management plane) or OIDC_PROVIDER_OUTPUTS_FILE.
#
# Connecting an Orchestration Cluster to the management plane (see the README):
#   CLUSTER_ID                         name of this cluster in the clusters of the OIDC
#                                      provider and of Camunda Hub
#   OIDC_PROVIDER_OUTPUTS_FILE         with PLAN=cluster: the identity stage signs in against
#                                      the management plane's OIDC provider, with the clients
#                                      of clusters[CLUSTER_ID]
#   CLUSTER_REGISTRATIONS_DIR          with PLAN=cluster, apply writes <CLUSTER_ID>.json there
#                                      (the cluster_registration of the Camunda stage) and
#                                      destroy removes it. With PLAN=management, the Camunda
#                                      Hub stage connects to every cluster registered there.
set -euo pipefail
# The work directory holds the outputs of every stage: keep what it writes private.
umask 077

USAGE="usage: compose.sh <apply|plan|destroy|wiring> <config-dir>"
ACTION="${1:?$USAGE}"
CONFIG_DIR="$(cd "${2:?$USAGE}" && pwd)"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../terraform" && pwd)"
SKIP_STAGES="${SKIP_STAGES:-}"
ONLY_STAGES="${ONLY_STAGES:-}"
CLUSTER_ID="${CLUSTER_ID:-}"
CLUSTER_REGISTRATIONS_DIR="${CLUSTER_REGISTRATIONS_DIR:-}"

fail() {
  echo "compose.sh: $*" >&2
  exit 1
}

PLAN="${PLAN:-cluster}"
case "$PLAN" in
  cluster)
    STAGES=(network compute object-storage storage exposure identity camunda)
    WORK_DIR="${WORK_DIR:-./debug}"
    STATE_KEY_PREFIX="${STATE_KEY_PREFIX:-}"
    ;;
  management)
    STAGES=(network compute storage exposure oidc-provider management-identity hub)
    WORK_DIR="${WORK_DIR:-./debug/management}"
    STATE_KEY_PREFIX="${STATE_KEY_PREFIX-management/}"
    ;;
  *) fail "unknown PLAN: $PLAN" ;;
esac

if [[ "$ACTION" != "wiring" ]]; then
  : "${TF_STATE_BUCKET:?set TF_STATE_BUCKET}"
  : "${TF_STATE_REGION:?set TF_STATE_REGION}"
fi

# Outputs of a stage that this run does not create: <STAGE>_OUTPUTS_FILE, for example
# STORAGE_OUTPUTS_FILE or OIDC_PROVIDER_OUTPUTS_FILE.
outputs_file_var() {
  local name="${1^^}"
  echo "${name//-/_}_OUTPUTS_FILE"
}

for stage in network compute object-storage storage exposure identity oidc-provider management-identity; do
  var="$(outputs_file_var "$stage")"
  if [[ -n "${!var:-}" ]]; then
    [[ -f "${!var}" ]] || fail "$var=${!var} does not exist"
    jq -e 'type == "object"' "${!var}" >/dev/null || fail "$var=${!var} is not the JSON of terraform output -json"
  fi
done

# The handoff between the management plane and a cluster. Every refusal names what is missing,
# because a wrong value here only shows up later as a failed sign-in or an unreachable cluster.
if [[ -n "$CLUSTER_ID" ]] && ! [[ "$CLUSTER_ID" =~ ^[a-z][a-z0-9-]{0,30}$ ]]; then
  fail "CLUSTER_ID=$CLUSTER_ID must be lowercase letters, digits and hyphens, starting with a letter, as the clusters of the OIDC provider"
fi
if [[ "$PLAN" == "cluster" ]]; then
  if [[ -n "${OIDC_PROVIDER_OUTPUTS_FILE:-}" ]]; then
    [[ -n "$CLUSTER_ID" ]] || fail "OIDC_PROVIDER_OUTPUTS_FILE needs CLUSTER_ID: the name of this cluster in the clusters of the OIDC provider"
    jq -e --arg id "$CLUSTER_ID" '.clusters.value // {} | has($id)' "$OIDC_PROVIDER_OUTPUTS_FILE" >/dev/null ||
      fail "CLUSTER_ID=$CLUSTER_ID is not one of the clusters of the OIDC provider ($(jq -r '.clusters.value // {} | keys | join(", ")' "$OIDC_PROVIDER_OUTPUTS_FILE")). Add it to oidc-provider.tfvars before the provider first starts: the realm is imported once."
  fi
  if [[ -n "$CLUSTER_REGISTRATIONS_DIR" && -z "$CLUSTER_ID" ]]; then
    fail "CLUSTER_REGISTRATIONS_DIR needs CLUSTER_ID: the cluster is registered under that name"
  fi
fi

OUT="$WORK_DIR/stages"
mkdir -p "$OUT"
OUT="$(cd "$OUT" && pwd)"

case "$ACTION" in
  apply | plan | wiring) ORDER=("${STAGES[@]}") ;;
  destroy)
    ORDER=()
    for ((i = ${#STAGES[@]} - 1; i >= 0; i--)); do ORDER+=("${STAGES[i]}"); done
    ;;
  *) fail "unknown action: $ACTION" ;;
esac

# A stage is skipped when it is listed in SKIP_STAGES, left out of ONLY_STAGES, or replaced by a
# <STAGE>_OUTPUTS_FILE: running it would create resources that no later stage uses.
skip_reason() {
  local var
  var="$(outputs_file_var "$1")"
  if [[ " $SKIP_STAGES " == *" $1 "* ]]; then
    echo "SKIP_STAGES"
  elif [[ -n "$ONLY_STAGES" && " $ONLY_STAGES " != *" $1 "* ]]; then
    echo "ONLY_STAGES"
  elif [[ -n "${!var:-}" ]]; then
    echo "$var"
  fi
}

skipped() {
  [[ -n "$(skip_reason "$1")" ]]
}

# Output of an already applied stage, as JSON ({} when it was skipped or never applied).
outputs_of() {
  local var
  var="$(outputs_file_var "$1")"
  if [[ -n "${!var:-}" ]]; then
    cat "${!var}"
  elif [[ -f "$OUT/$1.outputs.json" ]]; then cat "$OUT/$1.outputs.json"; else echo '{}'; fi
}

# The clusters Camunda Hub connects to: every <id>.json in CLUSTER_REGISTRATIONS_DIR.
registered_clusters() {
  local f files=()
  if [[ -d "$CLUSTER_REGISTRATIONS_DIR" ]]; then
    for f in "$CLUSTER_REGISTRATIONS_DIR"/*.json; do [[ -f "$f" ]] && files+=("$f"); done
  fi
  if [[ ${#files[@]} -eq 0 ]]; then
    echo '{}'
    return
  fi
  for f in "${files[@]}"; do
    jq --arg id "$(basename "$f" .json)" '{($id): .}' "$f"
  done | jq -s 'add'
}

# Camunda Hub refuses to start without a cluster: a management plan that reaches its stage
# needs one registered first.
if [[ "$PLAN" == "management" && -n "$CLUSTER_REGISTRATIONS_DIR" && "$ACTION" != "destroy" ]] && ! skipped hub &&
  [[ "$(registered_clusters)" == "{}" ]]; then
  fail "no cluster is registered in CLUSTER_REGISTRATIONS_DIR=$CLUSTER_REGISTRATIONS_DIR. Apply the management plane with SKIP_STAGES=hub, then a cluster with CLUSTER_ID and CLUSTER_REGISTRATIONS_DIR, then the hub stage."
fi

# The variables a stage takes from the stages before it. The names on the left are the
# stage's variables, the expressions on the right are the previous stages' outputs.
wiring_for() {
  local stage="$1"
  local network compute objects storage exposure identity oidc_provider mgmt_identity clusters
  network="$(outputs_of network)"
  compute="$(outputs_of compute)"
  objects="$(outputs_of object-storage)"
  storage="$(outputs_of storage)"
  exposure="$(outputs_of exposure)"
  identity="$(outputs_of identity)"
  oidc_provider="$(outputs_of oidc-provider)"
  mgmt_identity="$(outputs_of management-identity)"

  case "$stage" in
    network | object-storage) echo '{}' ;;
    compute)
      jq -n --argjson n "$network" '{vpc_id: $n.vpc_id.value, vpc_cidr: $n.vpc_cidr.value}'
      ;;
    storage)
      jq -n --argjson n "$network" --argjson c "$compute" '{
        vpc_id: $n.vpc_id.value, vpc_cidr: $n.vpc_cidr.value,
        private_subnet_ids: $n.private_subnet_ids.value,
        ecs_cluster_arn: $c.ecs_cluster_arn.value,
        task_execution_role_arn: $c.task_execution_role_arn.value,
        task_execution_role_name: $c.task_execution_role_name.value,
        secrets_kms_key_arn: $c.secrets_kms_key_arn.value,
        seed_security_group_ids: [$c.camunda_ports_security_group_id.value, $c.egress_security_group_id.value]}'
      ;;
    exposure)
      jq -n --argjson n "$network" --argjson c "$compute" '{
        vpc_id: $n.vpc_id.value, public_subnet_ids: $n.public_subnet_ids.value,
        private_subnet_ids: $n.private_subnet_ids.value,
        camunda_ports_security_group_id: $c.camunda_ports_security_group_id.value}'
      ;;
    identity)
      # With the management plane's OIDC provider, the cluster signs in with its own clients.
      jq -n --argjson c "$compute" --argjson e "$exposure" --argjson o "$oidc_provider" --arg id "$CLUSTER_ID" '{
        task_execution_role_name: $c.task_execution_role_name.value,
        secrets_kms_key_arn: $c.secrets_kms_key_arn.value,
        public_base_url: $e.public_base_url.value}
        + (if $id != "" and ($o.clusters.value // {} | has($id)) then {
            authentication_mode: "oidc",
            external_oidc: $o.clusters.value[$id],
            admin_claim_value: $o.management.value.admin_claim
          } else {} end)'
      ;;
    oidc-provider | management-identity | hub)
      # The components of the management plane share one wiring: where they run, how they are
      # exposed, and the database that the storage stage made for them.
      local db_key
      case "$stage" in
        oidc-provider) db_key=oidc_provider ;;
        management-identity) db_key=management_identity ;;
        hub) db_key=camunda_hub ;;
      esac
      clusters='{}'
      if [[ "$stage" == "hub" && -n "$CLUSTER_REGISTRATIONS_DIR" ]]; then clusters="$(registered_clusters)"; fi
      jq -n --arg db_key "$db_key" --arg stage "$stage" \
        --argjson n "$network" --argjson c "$compute" --argjson s "$storage" --argjson e "$exposure" \
        --argjson o "$oidc_provider" --argjson m "$mgmt_identity" --argjson clusters "$clusters" '{
        vpc_id: $n.vpc_id.value, private_subnet_ids: $n.private_subnet_ids.value,
        ecs_cluster_id: $c.ecs_cluster_id.value,
        task_execution_role_arn: $c.task_execution_role_arn.value,
        task_execution_role_name: $c.task_execution_role_name.value,
        secrets_kms_key_arn: $c.secrets_kms_key_arn.value,
        registry_credentials_arn: $c.registry_credentials_arn.value,
        camunda_ports_security_group_id: $c.camunda_ports_security_group_id.value,
        egress_security_group_id: $c.egress_security_group_id.value,
        service_connect_namespace_arn: $c.service_connect_namespace_arn.value,
        log_group_name: $c.components_log_group_name.value,
        alb_listener_http_webapp_arn: $e.alb_listener_http_webapp_arn.value,
        public_base_url: $e.public_base_url.value,
        database: $s.databases.value[$db_key],
        db_seed_done: $s.db_seed_done.value}
        + (if $stage == "oidc-provider" then {} else {oidc: $o.management.value} end)
        + (if $stage == "hub" then {
            management_identity_url: $m.internal_url.value,
            management_identity_hub_authorization_enabled: $m.hub_authorization_enabled.value
          } else {} end)
        + (if $clusters != {} then {clusters: $clusters} else {} end)'
      ;;
    camunda)
      local zone
      zone="$(grep -E '^zone[[:space:]]*=' "$CONFIG_DIR/camunda.tfvars" 2>/dev/null | head -1 | sed -E 's/.*=[[:space:]]*"([^"]*)".*/\1/' || true)"
      zone="${zone:-zone-a}"
      jq -n --arg zone "$zone" --argjson n "$network" --argjson c "$compute" --argjson o "$objects" \
        --argjson s "$storage" --argjson e "$exposure" --argjson i "$identity" '{
        vpc_id: $n.vpc_id.value, private_subnet_ids: $n.private_subnet_ids.value,
        ecs_cluster_id: $c.ecs_cluster_id.value,
        task_execution_role_arn: $c.task_execution_role_arn.value,
        task_execution_role_name: $c.task_execution_role_name.value,
        secrets_kms_key_arn: $c.secrets_kms_key_arn.value,
        registry_credentials_arn: $c.registry_credentials_arn.value,
        camunda_ports_security_group_id: $c.camunda_ports_security_group_id.value,
        egress_security_group_id: $c.egress_security_group_id.value,
        efs_security_group_id: $c.efs_security_group_id.value,
        backup_bucket_name: $o.backup_bucket_name.value,
        backup_access_policy_arn: $o.backup_access_policy_arn.value,
        lease_bucket: $o.lease_buckets.value[$zone],
        secondary_storage: $s.secondary_storage.value,
        rds_db_connect_policy_arn: $s.rds_db_connect_policy_arns.value.camunda,
        db_seed_done: $s.db_seed_done.value,
        alb_listener_http_webapp_arn: $e.alb_listener_http_webapp_arn.value,
        alb_listener_http_management_arn: $e.alb_listener_http_management_arn.value,
        nlb_grpc_arn: $e.nlb_grpc_arn.value,
        raft_nlb_arn: ($e.nlb_raft_arn.value // ""),
        oidc: $i.oidc.value}'
      ;;
  esac
}

for stage in "${ORDER[@]}"; do
  if skipped "$stage"; then
    echo "== $stage: skipped ($(skip_reason "$stage"))"
    continue
  fi

  dir="$ROOT/$stage"
  wiring="$OUT/$stage.wiring.tfvars.json"
  wiring_for "$stage" >"$wiring"

  if [[ "$ACTION" == "wiring" ]]; then
    echo "== $stage: $wiring"
    continue
  fi

  args=(-var-file="$wiring")
  [[ -f "$CONFIG_DIR/$stage.tfvars" ]] && args+=(-var-file="$CONFIG_DIR/$stage.tfvars")

  echo "== $stage: terraform $ACTION"
  terraform -chdir="$dir" init -input=false -reconfigure \
    -backend-config="bucket=$TF_STATE_BUCKET" \
    -backend-config="region=$TF_STATE_REGION" \
    -backend-config="key=${STATE_KEY_PREFIX}$stage/terraform.tfstate" >/dev/null

  case "$ACTION" in
    apply)
      terraform -chdir="$dir" apply -input=false -auto-approve "${args[@]}"
      # Only the outputs that are not sensitive: no stage is wired from a password, and the
      # passwords stay in the state and in Secrets Manager (terraform output -raw <name>).
      terraform -chdir="$dir" output -json | jq 'with_entries(select(.value.sensitive | not))' >"$OUT/$stage.outputs.json"
      # Explicit: a default ACL on the directory can override the umask.
      chmod 600 "$OUT/$stage.outputs.json"
      if [[ "$stage" == "camunda" && -n "$CLUSTER_REGISTRATIONS_DIR" ]]; then
        mkdir -p "$CLUSTER_REGISTRATIONS_DIR"
        jq '.cluster_registration.value' "$OUT/$stage.outputs.json" >"${CLUSTER_REGISTRATIONS_DIR:?}/${CLUSTER_ID:?}.json"
        echo "== $stage: registered as $CLUSTER_ID in $CLUSTER_REGISTRATIONS_DIR; apply the hub stage of the management plane to connect it"
      fi
      ;;
    plan)
      terraform -chdir="$dir" plan -input=false "${args[@]}"
      ;;
    destroy)
      terraform -chdir="$dir" destroy -input=false -auto-approve "${args[@]}"
      if [[ "$stage" == "camunda" && -n "$CLUSTER_REGISTRATIONS_DIR" ]]; then
        rm -f -- "${CLUSTER_REGISTRATIONS_DIR:?}/${CLUSTER_ID:?}.json"
        echo "== $stage: unregistered $CLUSTER_ID; apply the hub stage of the management plane to disconnect it"
      fi
      ;;
  esac
done
