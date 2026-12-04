#!/bin/bash

# Export the Cloud DNS settings of the reference. They come from the Terraform outputs:
# apply Terraform with `dns_zone_name` set to your Cloud DNS managed zone first.
# Source this file from the root of the reference architecture. It sets no `set -e`,
# which would close the calling shell on the first error.
TF_DIR="${TF_DIR:-./terraform/cluster}"

outputs_json=$(terraform -chdir="$TF_DIR" output -json)

# The Google Cloud project that holds the cluster and the Cloud DNS managed zone
GCP_PROJECT_ID=$(echo "$outputs_json" | jq -r .project_id.value)
export GCP_PROJECT_ID

# The name of the Cloud DNS managed zone (e.g. camunda-example-com)
GCP_DNS_ZONE_NAME=$(echo "$outputs_json" | jq -r .dns_zone_name.value)
export GCP_DNS_ZONE_NAME

# The domain of that zone (e.g. example.com); CAMUNDA_DOMAIN must be a name inside it
GCP_DNS_DOMAIN=$(echo "$outputs_json" | jq -r .dns_zone_domain.value)
export GCP_DNS_DOMAIN

# Google service accounts that external-dns and cert-manager impersonate through Workload Identity
EXTERNAL_DNS_GCP_SERVICE_ACCOUNT=$(echo "$outputs_json" | jq -r .external_dns_service_account_email.value)
export EXTERNAL_DNS_GCP_SERVICE_ACCOUNT
CERT_MANAGER_GCP_SERVICE_ACCOUNT=$(echo "$outputs_json" | jq -r .cert_manager_service_account_email.value)
export CERT_MANAGER_GCP_SERVICE_ACCOUNT

if [ -z "$GCP_DNS_ZONE_NAME" ]; then
  echo "Error: the Terraform output dns_zone_name is empty; set dns_zone_name and apply Terraform first" >&2
fi
