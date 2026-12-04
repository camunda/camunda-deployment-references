# GKE Single Region

Reference architecture of Camunda 8 Self-Managed on [Google Kubernetes Engine (GKE)](https://cloud.google.com/kubernetes-engine), in a single Google Cloud region.

> [!WARNING]
> This is a reference implementation, not a production-ready setup. Use it to understand
> the components Camunda 8 needs on Google Cloud, or as a starting point to copy and extend.
> Review sizing, security, backups and operations against your own requirements first.

> [!IMPORTANT]
> **No CI deploys this reference yet.** It is validated offline only: `terraform validate`,
> `tflint`, `trivy` and `checkov` on the Terraform, `shellcheck` on the procedure scripts and
> `yamllint` on the manifests and Helm values. It has not been applied to a Google Cloud project
> by this repository's test suites, unlike the AWS and Azure references.

## What it deploys

Terraform, in [`terraform/cluster`](./terraform/cluster/):

| Component | Details |
|-----------|---------|
| Network | VPC with one regional subnet, secondary ranges for Pods and Services (VPC-native), Cloud Router and Cloud NAT for egress, subnet flow logs |
| GKE | Regional cluster over three zones, private nodes, Dataplane V2 (enforces `NetworkPolicy`), Workload Identity, Shielded Nodes, Kubernetes Secrets encrypted with Cloud KMS, `REGULAR` release channel |
| Nodes | One node pool, `n2-standard-4`, two nodes per zone (six in total), `pd-ssd` boot disks, dedicated node service account with `roles/container.defaultNodeServiceAccount` only |
| Cloud KMS | Key ring and key, rotated every 90 days, usable by the GKE service agent only |
| Cloud SQL | PostgreSQL, regional (standby in another zone), private IP only through Private Service Access, encrypted connections only, point-in-time recovery, audit logging flags |
| Cloud DNS (optional) | Google service accounts for external-dns and the cert-manager DNS01 solver, bound through Workload Identity, with write access to one existing managed zone |

Kubernetes, with the procedure scripts and manifests:

- StorageClass `ssd-sc` (`pd-ssd`, `WaitForFirstConsumer`, `Retain`), the cluster default.
- Databases and users for Management Identity and Web Modeler, created on Cloud SQL by a one-time Job.
- With a domain: [Contour](https://projectcontour.io/) as Ingress controller behind a Google Cloud
  external passthrough Network Load Balancer, [cert-manager](https://cert-manager.io/) with Let's Encrypt
  (DNS01 on Cloud DNS) and [external-dns](https://github.com/kubernetes-sigs/external-dns) (Cloud DNS).
  The GKE Ingress (`ingress-gce`) is not used.
- Camunda 8 through its Helm chart, Elasticsearch in the cluster through the ECK operator.

The [RDBMS variant](../gke-single-region-rdbms/) replaces Elasticsearch with Cloud SQL as the secondary storage of the Orchestration Cluster.

### Requirements of the product

The [Kubernetes reference architecture](https://docs.camunda.io/docs/self-managed/reference-architecture/kubernetes/) sets the minimum for GKE:
`n1-standard-4` or `n2-standard-4` nodes, four nodes or more, and SSD persistent disks (`pd-ssd`).
HDD-backed `pd-standard` disks are not supported. On `pd-ssd`, IOPS scale with the disk size: size the Zeebe volumes for the IOPS you need.

## Prerequisites

- A Google Cloud project and permission to create the resources above (for example `roles/owner`, or the
  Compute Network, Kubernetes Engine, Cloud KMS, Cloud SQL, Service Account and Project IAM admin roles).
- A Cloud Storage bucket for the Terraform state.
- `gcloud` with the `gke-gcloud-auth-plugin` component, `terraform`, `kubectl`, `helm`, `jq` and `envsubst`.
  The versions this repository pins are in [`.tool-versions`](../../../.tool-versions).
- With a domain: an existing Cloud DNS **public** managed zone in the same project, delegated from your registrar.

## Steps

All commands run from this directory unless stated otherwise.

1. Get a copy of the reference: [`procedure/get-your-copy.sh`](./procedure/get-your-copy.sh).
2. Adjust `resource_prefix`, `region` and `zones` in [`terraform/cluster/main.tf`](./terraform/cluster/main.tf).
   Keep the prefix short: it is part of service account IDs, limited to 30 characters.
3. Write `terraform/cluster/terraform.tfvars`:

   ```hcl
   project_id = "my-project"

   # The control plane keeps a public endpoint, closed to any client outside Google Cloud
   # unless listed here. Add the address you run kubectl and helm from.
   master_authorized_networks = [
     { cidr_block = "203.0.113.10/32", display_name = "workstation" },
   ]

   # With a domain only: name of the existing Cloud DNS managed zone.
   dns_zone_name = "example-com"

   # To try the reference out and destroy it afterwards.
   deletion_protection = false
   ```

4. Create the infrastructure:

   ```bash
   gcloud auth application-default login
   terraform -chdir=terraform/cluster init \
     -backend-config="bucket=<your-state-bucket>" -backend-config="prefix=camunda/gke-single-region"
   terraform -chdir=terraform/cluster apply
   ```

5. Connect to the cluster: [`procedure/get-cluster-credentials.sh`](./procedure/get-cluster-credentials.sh),
   then `export CAMUNDA_NAMESPACE=camunda && kubectl create namespace "$CAMUNDA_NAMESPACE"`.
6. Make `ssd-sc` the default StorageClass: [`procedure/storageclass-configure.sh`](./procedure/storageclass-configure.sh),
   then check it with [`procedure/storageclass-verify.sh`](./procedure/storageclass-verify.sh).
7. Create the databases:

   ```bash
   source procedure/vars-create-db.sh
   ./procedure/check-env-variables.sh
   ./procedure/create-setup-db-secret.sh
   kubectl apply -f manifests/setup-postgres-create-db.yml --namespace "$CAMUNDA_NAMESPACE"
   kubectl wait --for=condition=complete job/create-setup-user-db --timeout=300s --namespace "$CAMUNDA_NAMESPACE"
   ```

8. With a domain, install the exposure stack. Export `CAMUNDA_DOMAIN`, `MAIL` and the chart versions with
   [`generic/kubernetes/single-region/procedure/export-ingress-setup-vars.sh`](../../../generic/kubernetes/single-region/procedure/export-ingress-setup-vars.sh)
   (`CAMUNDA_DOMAIN` must be a name inside the managed zone), then:

   ```bash
   source procedure/export-domain-setup-vars.sh
   ./procedure/install-contour.sh
   ./procedure/install-external-dns.sh
   ../../../generic/kubernetes/single-region/procedure/install-cert-manager-crds.sh
   ./procedure/install-cert-manager.sh
   ./procedure/install-cert-manager-issuer.sh
   ```

   If another external-dns instance writes to the same zone, set a unique `EXTERNAL_DNS_OWNER_ID` first.
9. Create the component secrets: [`procedure/create-external-db-secrets.sh`](./procedure/create-external-db-secrets.sh) and
   [`procedure/create-webmodeler-secret.sh`](./procedure/create-webmodeler-secret.sh) (set `SMTP_PASSWORD` when Web Modeler sends mail).
10. Deploy Elasticsearch with the ECK operator ([`generic/kubernetes/operator-based/elasticsearch`](../../../generic/kubernetes/operator-based/elasticsearch/)),
    an identity provider ([Keycloak operator](../../../generic/kubernetes/operator-based/keycloak/) or your OIDC provider), then Camunda 8 with
    [`helm-values/values-domain.yml`](./helm-values/values-domain.yml) or [`helm-values/values-no-domain.yml`](./helm-values/values-no-domain.yml),
    rendered with `envsubst` and combined with the overlays named in their header. The flow is the one of the
    [AKS guide](https://docs.camunda.io/docs/self-managed/deployment/helm/cloud-providers/azure/microsoft-aks/aks-helm/), with the scripts of this folder.

Without a domain, skip step 8 and reach the components with `kubectl port-forward`.

## Destroy

1. Uninstall the Helm releases, then delete the Contour namespace so that its load balancer is released:
   `helm uninstall camunda -n camunda`, `kubectl delete namespace projectcontour`. external-dns removes the records it owns while it still runs.
2. The StorageClass keeps volumes (`reclaimPolicy: Retain`): delete the PersistentVolumes and the Compute Engine disks you no longer need.
3. Make sure `deletion_protection = false` is applied, then `terraform -chdir=terraform/cluster destroy`.

Some resources outlive the destroy:

- **Cloud KMS key rings cannot be deleted**: the key versions are scheduled for destruction, the key ring stays.
  Re-creating the reference in the same project needs another `resource_prefix`, or another key ring name in `kms.tf`.
- **Cloud SQL instance names** cannot be reused for about a week after deletion.
- The Private Service Access connection is abandoned rather than deleted (Cloud SQL keeps it in use for a while after the instance is gone); it goes with the VPC.
- The project APIs stay enabled.

## Security notes

- Nodes have no public IP. The control plane endpoint is public but only reachable from `master_authorized_networks`;
  set `private_endpoint = true` to reach it from the VPC only (through a VPN or a bastion).
- Cloud SQL has no public IP, only accepts encrypted connections, and is reachable from the VPC only.
  The JDBC URLs use `sslmode=require` (encryption without server certificate verification).
- Kubernetes Secrets are encrypted at the application layer with a Cloud KMS key; persistent disks with Google-managed keys.
- Anonymous requests to the API server are limited to health endpoints, and RoleBindings to `system:anonymous`,
  `system:unauthenticated` and `system:authenticated` are refused.
- external-dns and cert-manager get Google credentials through Workload Identity only, without keys. Their write access
  (`roles/dns.admin`) is granted on the managed zone, not the project; external-dns also reads the project's zones (`roles/dns.reader`).
- The Envoy load balancer is public: it is the entry point of the web applications. Do not expose the Zeebe gRPC Ingress
  publicly unless you need it; restrict it or keep it internal.
- Not covered and worth considering for production: Binary Authorization, Google Groups for RBAC, `NetworkPolicy` objects
  for the Camunda namespace (Dataplane V2 enforces them), customer-managed keys for disks and Cloud SQL, pgAudit,
  and Cloud Armor in front of the load balancer.
