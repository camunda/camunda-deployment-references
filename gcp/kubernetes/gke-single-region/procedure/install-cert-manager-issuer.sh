#!/bin/bash
set -euo pipefail

# No credentials are referenced: cert-manager uses the Google service account bound to
# its ServiceAccount through Workload Identity (see install-cert-manager.sh).
cat <<YAML | kubectl apply -f -
---
apiVersion: cert-manager.io/v1
kind: ClusterIssuer
metadata:
  name: letsencrypt
spec:
  acme:
    server: https://acme-v02.api.letsencrypt.org/directory
    email: "$MAIL"
    privateKeySecretRef:
      name: letsencrypt-issuer-account-key
    solvers:
      - dns01:
          cloudDNS:
            project: "$GCP_PROJECT_ID"
            hostedZoneName: "$GCP_DNS_ZONE_NAME"
YAML
