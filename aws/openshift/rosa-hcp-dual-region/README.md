# Camunda on AWS ROSA dual-region

This folder describes the IaC of Camunda on AWS ROSA in a dual-region setup.
Instructions can be found on the official documentation: https://docs.camunda.io/docs/self-managed/setup/deploy/amazon/openshift/terraform-setup-dual-region/

## Helm values

The Camunda Helm values come from [`generic/openshift/dual-region/helm-values`](../../../generic/openshift/dual-region/helm-values), shared by every OpenShift platform.
On ROSA, also merge [`helm-values/raft-segment-preallocation.yml`](./helm-values/raft-segment-preallocation.yml) into your base values file, before the `values-region-0.yml` and `values-region-1.yml` overlays, so both regions get it. It sets the Raft segment preallocation strategy to `FILL`: on AWS EBS (gp3, ext4) the `posix-or-fill` default of 8.9+ raises commit and processing latency about 5x ([camunda/camunda#67137](https://github.com/camunda/camunda/issues/67137)).

```bash
yq '. *+ load("aws/openshift/rosa-hcp-dual-region/helm-values/raft-segment-preallocation.yml")' values.yml > values-result.yml && mv values-result.yml values.yml
```
