# Example: Google GKE, single region

[`choices.yml`](choices.yml) answers Find Your Architecture for Google Kubernetes Engine in one region with
Elasticsearch, Keycloak behind a TLS ingress, Connectors, Optimize and Camunda Hub.

[`bundle/`](bundle) is what `tools/bundle.py bundle` generates from it, `reference/` aside. See
[`../README.md`](../README.md) to regenerate it. The GKE reference it copies,
`gcp/kubernetes/gke-single-region`, is new and has not been deployed: its Terraform is validated offline
only.
