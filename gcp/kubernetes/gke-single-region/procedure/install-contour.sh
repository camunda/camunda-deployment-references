#!/bin/bash
set -euo pipefail

# Envoy is exposed through a Service of type LoadBalancer, which GKE implements with an
# external passthrough Network Load Balancer. envoy.service.externalTrafficPolicy=Local
# is already the chart default, but we keep it explicit: the load balancer health check
# then targets the Kubernetes healthCheckNodePort, and the client source IP is preserved.
helm upgrade --install \
  contour contour \
  --repo https://projectcontour.github.io/helm-charts/ \
  --version "$CONTOUR_HELM_CHART_VERSION" \
  --set 'contour.ingressClass.default=false' \
  --set 'contour.replicaCount=2' \
  --set 'envoy.service.externalTrafficPolicy=Local' \
  --namespace projectcontour \
  --create-namespace
