#!/bin/bash
set -euo pipefail

# external-dns authenticates to Cloud DNS through Workload Identity: its Kubernetes
# ServiceAccount (external-dns/external-dns) impersonates the Google service account
# that Terraform created and allowed to write to the managed zone.
helm upgrade --install external-dns external-dns \
  --repo https://kubernetes-sigs.github.io/external-dns/ \
  --version "$EXTERNAL_DNS_HELM_CHART_VERSION" \
  --namespace external-dns --create-namespace \
  --set provider.name=google \
  --set "extraArgs.google-project=$GCP_PROJECT_ID" \
  --set "extraArgs.google-zone-visibility=public" \
  --set "domainFilters[0]=$GCP_DNS_DOMAIN" \
  --set policy=sync \
  --set txtOwnerId="${EXTERNAL_DNS_OWNER_ID:-external-dns}" \
  --set "serviceAccount.annotations.iam\.gke\.io/gcp-service-account=$EXTERNAL_DNS_GCP_SERVICE_ACCOUNT"
