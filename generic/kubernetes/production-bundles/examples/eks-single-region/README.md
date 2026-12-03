# Example: Amazon EKS, single region

[`choices.yml`](choices.yml) answers Find Your Architecture for Amazon EKS in one region with Amazon
OpenSearch Service, Keycloak behind a TLS ingress, Connectors, Optimize and Camunda Hub.

[`bundle/`](bundle) is what `tools/bundle.py bundle` generates from it, without the `reference/`
directory: those files are this repository at the commit in `bundle/camunda-bundle.lock.json`
(`reference.commit`), and the lock lists each of them with its sha256. `tools/test_bundle.py` fails when
`bundle/` is stale. Regenerate it from the repository root with:

```bash
P=generic/kubernetes/production-bundles
python3 "$P/tools/bundle.py" bundle --choices "$P/examples/eks-single-region/choices.yml" \
    --reference-ref "$(jq -r .reference.commit "$P/examples/eks-single-region/bundle/camunda-bundle.lock.json")" \
    --out debug/eks-bundle --zip debug/eks-bundle.zip
rm -rf "$P/examples/eks-single-region/bundle"
mkdir "$P/examples/eks-single-region/bundle"
(cd debug/eks-bundle && tar -c --exclude=./reference .) | tar -x -C "$P/examples/eks-single-region/bundle"
```

Move `--reference-ref` to a newer commit of `main` when the reference Terraform or procedures change.
The zip, `reference/` included, is the artifact a user downloads.
