#!/usr/bin/env bash
# Check, with direct AWS queries, that nothing of a connectivity-test session is left.
# The tagging API is listed too, for information only: its index lags behind deletions.
#
#   verify-teardown.sh RESOURCE_IDS_JSON
#
# RESOURCE_IDS_JSON is the `resource_ids` output of the root, saved before `terraform destroy`.
# Exit 0 when everything is gone, 1 when something is left (listed on stdout).
set -euo pipefail

ids_file=${1:?usage: verify-teardown.sh RESOURCE_IDS_JSON}
get() { jq -r "$1 // empty" "$ids_file"; }

region=$(get .region)
session=$(get .session)
[[ -n "$region" && -n "$session" ]] || { echo "verify-teardown: region or session missing in $ids_file" >&2; exit 2; }
export AWS_REGION="$region" AWS_DEFAULT_REGION="$region" AWS_PAGER=""

left=0
report() { echo "LEFT: $*"; left=1; }
gone() { echo "gone: $*"; }

# Prints the AWS error code of a failed call, or "ok" when the call succeeded.
probe() {
    local out
    if out=$("$@" 2>&1 >/dev/null); then
        echo ok
    else
        grep -oE '\(([A-Za-z.]+)\)' <<<"$out" | head -1 | tr -d '()' || echo unknown
    fi
}

endpoint=$(get .client_vpn_endpoint)
if [[ -n "$endpoint" ]]; then
    code=$(probe aws ec2 describe-client-vpn-endpoints --client-vpn-endpoint-ids "$endpoint")
    state=deleted
    if [[ "$code" == ok ]]; then
        state=$(aws ec2 describe-client-vpn-endpoints --client-vpn-endpoint-ids "$endpoint" \
            --query 'ClientVpnEndpoints[0].Status.Code' --output text)
    fi
    case $code/$state in
        ok/deleted | *NotFound*) gone "client vpn endpoint $endpoint ($code/$state)" ;;
        ok/*) report "client vpn endpoint $endpoint ($state)" ;;
        *) report "client vpn endpoint $endpoint (could not check: $code)" ;;
    esac
fi

instance=$(get .instance_id)
if [[ -n "$instance" ]]; then
    code=$(probe aws ec2 describe-instances --instance-ids "$instance")
    state=terminated
    if [[ "$code" == ok ]]; then
        state=$(aws ec2 describe-instances --instance-ids "$instance" \
            --query 'Reservations[0].Instances[0].State.Name' --output text)
    fi
    case $code/$state in
        ok/terminated | *NotFound*) gone "instance $instance ($code/$state)" ;;
        ok/*) report "instance $instance ($state)" ;;
        *) report "instance $instance (could not check: $code)" ;;
    esac
fi

check_ec2() { # kind id describe-command id-flag
    local kind=$1 id=$2 cmd=$3 flag=$4 code
    [[ -n "$id" ]] || return 0
    code=$(probe aws ec2 "$cmd" "$flag" "$id")
    case $code in
        ok) report "$kind $id" ;;
        *NotFound*) gone "$kind $id ($code)" ;;
        *) report "$kind $id (could not check: $code)" ;;
    esac
}
check_ec2 "security group" "$(get .instance_sg_id)" describe-security-groups --group-ids
check_ec2 "security group" "$(get .vpn_sg_id)" describe-security-groups --group-ids
check_ec2 subnet "$(get .subnet_id)" describe-subnets --subnet-ids
check_ec2 vpc "$(get .vpc_id)" describe-vpcs --vpc-ids

for arn in $(jq -r '.acm_certificates // {} | .[]' "$ids_file"); do
    code=$(probe aws acm describe-certificate --certificate-arn "$arn")
    case $code in
        ok) report "acm certificate $arn" ;;
        ResourceNotFoundException) gone "acm certificate $arn" ;;
        *) report "acm certificate $arn (could not check: $code)" ;;
    esac
done

log_group=$(get .log_group)
if [[ -n "$log_group" ]]; then
    n=$(aws logs describe-log-groups --log-group-name-prefix "$log_group" \
        --query "length(logGroups[?logGroupName=='${log_group}'])" --output text)
    if [[ "$n" == 0 ]]; then gone "log group $log_group"; else report "log group $log_group"; fi
fi

# Sweep by session tag and by the deterministic names, whatever the ids file holds: after a failed
# apply the `resource_ids` output is missing and only these lookups find what was created.
tag_filter=("Name=tag:session,Values=${session}" "Name=tag:managed-by,Values=vpn-connectivity-test")
sweep() { # label, then the command printing the ids left
    local label=$1 out
    shift
    out=$("$@") || {
        report "$label (could not check)"
        return 0
    }
    out=$(tr -s '\t\n' ' ' <<<"$out" | sed 's/^ *//; s/ *$//')
    [[ -z "$out" || "$out" == None ]] || report "$label of the session (tag or name): $out"
}
sweep instances aws ec2 describe-instances --filters "${tag_filter[@]}" \
    Name=instance-state-name,Values=pending,running,stopping,stopped,shutting-down \
    --query 'Reservations[].Instances[].InstanceId' --output text
sweep volumes aws ec2 describe-volumes --filters "${tag_filter[@]}" --query 'Volumes[].VolumeId' --output text
sweep vpcs aws ec2 describe-vpcs --filters "${tag_filter[@]}" --query 'Vpcs[].VpcId' --output text
sweep subnets aws ec2 describe-subnets --filters "${tag_filter[@]}" --query 'Subnets[].SubnetId' --output text
sweep "security groups" aws ec2 describe-security-groups --filters "${tag_filter[@]}" --query 'SecurityGroups[].GroupId' --output text
# Client VPN endpoints take no tag filter: select on their tags.
sweep "client vpn endpoints" aws ec2 describe-client-vpn-endpoints \
    --query "ClientVpnEndpoints[?Status.Code!='deleted' && Tags[?Key=='session' && Value=='${session}']].ClientVpnEndpointId" \
    --output text
# Imported certificates are listed by their common name: vpn-test-<session>.local (CA) and server.vpn-test-<session>.local.
sweep "acm certificates" aws acm list-certificates \
    --query "CertificateSummaryList[?DomainName=='vpn-test-${session}.local' || DomainName=='server.vpn-test-${session}.local'].CertificateArn" \
    --output text
sweep "log groups" aws logs describe-log-groups --log-group-name-prefix "/aws/vpn/vpn-test-${session}" \
    --query "logGroups[?logGroupName=='/aws/vpn/vpn-test-${session}'].logGroupName" --output text

echo "tagging API (informational, may lag):"
aws resourcegroupstaggingapi get-resources \
    --tag-filters Key=session,Values="$session" Key=managed-by,Values=vpn-connectivity-test \
    --query 'ResourceTagMappingList[].ResourceARN' --output text | tr '\t' '\n' | sed 's/^/  /'

if ((left)); then
    echo "verify-teardown: resources are left in $region for session $session" >&2
    exit 1
fi
echo "verify-teardown: nothing left in $region for session $session"
