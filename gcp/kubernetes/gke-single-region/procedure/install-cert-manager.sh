#!/bin/bash
set -euo pipefail

# The DNS01 solver authenticates to Cloud DNS through Workload Identity: the
# cert-manager ServiceAccount (cert-manager/cert-manager) impersonates the Google
# service account that Terraform created and allowed to write to the managed zone.
helm upgrade --install \
  cert-manager cert-manager \
  --repo https://charts.jetstack.io \
  --version "$CERT_MANAGER_HELM_CHART_VERSION" \
  --namespace cert-manager \
  --create-namespace \
  --set "serviceAccount.annotations.iam\.gke\.io/gcp-service-account=$CERT_MANAGER_GCP_SERVICE_ACCOUNT" \
  --set securityContext.fsGroup=1001 \
  --set ingressShim.defaultIssuerName=letsencrypt \
  --set ingressShim.defaultIssuerKind=ClusterIssuer \
  --set ingressShim.defaultIssuerGroup=cert-manager.io
