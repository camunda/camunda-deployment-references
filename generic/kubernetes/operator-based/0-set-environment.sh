#!/bin/bash

# Source this file to set the required environment variables

# Camunda namespace
export CAMUNDA_NAMESPACE="${CAMUNDA_NAMESPACE:-camunda}"

# Camunda domain
export CAMUNDA_DOMAIN="${CAMUNDA_DOMAIN:-localhost}"

# The Camunda 8 Helm Chart version
# renovate: datasource=helm depName=camunda-platform versioning=regex:^13(\.(?<minor>\d+))?(\.(?<patch>\d+))?$ registryUrl=https://helm.camunda.io
export CAMUNDA_HELM_CHART_VERSION="13.14.10"
export CAMUNDA_RELEASE_NAME="camunda"
