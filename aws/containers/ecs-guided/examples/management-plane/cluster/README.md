# An Orchestration Cluster connected to the management plane

The stages of the `emea` cluster declared in `../oidc-provider.tfvars`. The cluster has no
network stage: it runs in the VPC of the management plane, so that Camunda Hub reaches it
through service discovery. The handoff is done by `compose.sh`, see
[the README](../../../README.md#connecting-a-cluster-to-the-management-plane).
