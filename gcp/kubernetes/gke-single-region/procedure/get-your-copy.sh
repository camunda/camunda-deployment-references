#!/bin/bash
set -euo pipefail

# Download a copy of the reference architecture
# Release duty: before publishing the stable 8.11 reference, change main to the release tag.
BRANCH="main"

git clone --depth 1 --branch "$BRANCH" https://github.com/camunda/camunda-deployment-references.git

# Navigate to the desired directory
cd "camunda-deployment-references/gcp/kubernetes/gke-single-region/" || exit 1
echo "You are now in the reference architecture directory $(pwd)."
