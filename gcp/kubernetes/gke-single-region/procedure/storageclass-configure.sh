#!/bin/bash
set -euo pipefail

# GKE marks standard-rwo (pd-balanced) as the default StorageClass. Camunda requires
# SSD persistent disks: unset that default, then create ssd-sc (pd-ssd) as the default.
kubectl patch storageclass standard-rwo \
  -p '{"metadata":{"annotations":{"storageclass.kubernetes.io/is-default-class":"false"}}}'
kubectl apply -f ./manifests/storage-class.yml
