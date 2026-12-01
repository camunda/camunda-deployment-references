#!/bin/bash
set -euo pipefail

# Instructions from https://submariner.io/operations/deployment/subctl/
curl -Ls https://get.submariner.io -o submariner-install.sh

# Review the downloaded script
cat submariner-install.sh

# Read the installed Submariner CSV on one cluster. Polling with "oc get" works with any oc version.
get_subctl_version() {
    local cluster="$1" csv="" version
    local deadline=$((SECONDS + 300))
    while [ "$SECONDS" -lt "$deadline" ]; do
        csv=$(oc --request-timeout=10s --context "$cluster" -n submariner-operator get subscriptions.operators.coreos.com/submariner \
            -o jsonpath='{.status.installedCSV}' 2>/dev/null || true)
        [ -n "$csv" ] && break
        sleep 5
    done
    version=$(sed -nE 's/^[^0-9]*([0-9]+\.[0-9]+\.[0-9]+).*$/v\1/p' <<< "$csv")
    if [ -z "$version" ]; then
        echo "No Submariner version found in the installed CSV '$csv' of the submariner Subscription in $cluster." >&2
        return 1
    fi
    echo "$version"
}

# Support both the 0-indexed (CLUSTER_0/CLUSTER_1) and 1-indexed (CLUSTER_1_NAME/CLUSTER_2_NAME) naming conventions.
C0="${CLUSTER_0:-${CLUSTER_1_NAME:-}}"
C1="${CLUSTER_1:-${CLUSTER_2_NAME:-}}"
SUBCTL_VERSION=$(get_subctl_version "$C0")
SUBCTL_VERSION_1=$(get_subctl_version "$C1")
if [ "$SUBCTL_VERSION" != "$SUBCTL_VERSION_1" ]; then
    echo "Submariner versions differ: $SUBCTL_VERSION in $C0, $SUBCTL_VERSION_1 in $C1. Wait for the ACM upgrade to finish and retry." >&2
    exit 1
fi

VERSION="$SUBCTL_VERSION" bash submariner-install.sh
export PATH=$PATH:~/.local/bin
echo export PATH=\$PATH:~/.local/bin >> ~/.profile
