#!/bin/bash
set -euo pipefail

# Write the kubeconfig entry of the GKE cluster created by Terraform.
# Run from the root of the reference architecture; requires gcloud and the
# gke-gcloud-auth-plugin component.
TF_DIR="${TF_DIR:-./terraform/cluster}"

outputs_json=$(terraform -chdir="$TF_DIR" output -json)

GKE_CLUSTER_NAME=$(echo "$outputs_json" | jq -r .gke_cluster_name.value)
GKE_CLUSTER_LOCATION=$(echo "$outputs_json" | jq -r .gke_cluster_location.value)
GCP_PROJECT_ID=$(echo "$outputs_json" | jq -r .project_id.value)

gcloud container clusters get-credentials "$GKE_CLUSTER_NAME" \
  --location "$GKE_CLUSTER_LOCATION" \
  --project "$GCP_PROJECT_ID"

kubectl get nodes
