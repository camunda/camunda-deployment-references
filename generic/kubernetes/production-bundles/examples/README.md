# Example bundles

One example per cloud provider, each a `choices.yml` (Find Your Architecture answers) and the `bundle/`
that `tools/bundle.py bundle` generates from it, without the `reference/` directory: those files are this
repository at the commit in `bundle/camunda-bundle.lock.json` (`reference.commit`), and the lock lists
each of them with its sha256.

| Example | Provider | Target | Answers |
|---|---|---|---|
| [`eks-single-region`](eks-single-region) | AWS | `eks-single-region` | Amazon OpenSearch Service, Keycloak, TLS ingress, Connectors, Optimize, Camunda Hub |
| [`rosa-single-region`](rosa-single-region) | AWS (OpenShift) | `rosa-single-region` | Elasticsearch, Keycloak, OpenShift Routes, Connectors, Optimize, Camunda Hub |
| [`aks-single-region-rdbms`](aks-single-region-rdbms) | Azure | `aks-single-region-rdbms` | Azure Database for PostgreSQL, Keycloak, TLS ingress, Connectors, Camunda Hub |
| [`gke-single-region`](gke-single-region) | Google Cloud | `gke-single-region` | Elasticsearch, Keycloak, TLS ingress, Connectors, Optimize, Camunda Hub |

The bundles are render-validated, not deployment-validated: `tools/validate-bundle.sh` passes on each of
them, no generated bundle has been installed on a cluster, and the GKE reference has not been deployed
at all.

`tools/test_bundle.py` fails when a `bundle/` is stale. Regenerate all of them from the repository root,
with the zip a user downloads (`reference/` included) and its sha256 written to `debug/examples/`:

```bash
P=generic/kubernetes/production-bundles
"$P/tools/regenerate-examples.sh" "$(jq -r .reference.commit "$P/examples/eks-single-region/bundle/camunda-bundle.lock.json")" debug/examples
```

The same reference commit and catalog give the same bytes. The files under `reference/` are read from git
at that commit, never from the working tree, and the lock names it: it must be a commit users can fetch.
The script refuses a commit that is on no remote branch (`CAMUNDA_BUNDLE_ALLOW_LOCAL_REFERENCE=true`
overrides it for a local try), and the test skips, rather than fails, when the commit is not in the clone.

Publishing a change that touches the references or the examples takes two steps, because pushing re-signs
local commits and so changes their ids:

1. Push the branch, then regenerate the examples against the pushed commit that holds the reference
   changes (the last commit before the examples), commit the result and push again.
2. After the pull request is merged, move the pin to the merge commit on `main` in a follow-up: a merged
   branch can be deleted, `main` stays. Do the same when the reference Terraform or procedures change.
