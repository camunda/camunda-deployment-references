# GKE Single Region — RDBMS Variant

This is the RDBMS variant of the [GKE single-region reference architecture](../gke-single-region/README.md).
It uses **Cloud SQL for PostgreSQL** as both the component database and the **secondary storage** of the Orchestration Cluster, replacing Elasticsearch.

> [!WARNING]
> This is a reference implementation, not a production-ready setup.

> [!IMPORTANT]
> **No CI deploys this reference yet.** It is validated offline only (`terraform validate`, `tflint`,
> `trivy`, `checkov`, `shellcheck`, `yamllint`); it has not been applied to a Google Cloud project.

## Differences from the Elasticsearch Variant

| Aspect | Elasticsearch (`gke-single-region`) | RDBMS (`gke-single-region-rdbms`) |
|--------|-------------------------------------|-----------------------------------|
| Secondary storage | Elasticsearch (ECK operator) | Cloud SQL for PostgreSQL |
| Optimize | Enabled | Disabled (requires Elasticsearch) |
| Orchestration DB | N/A | `camunda_orchestration` database |
| Infrastructure | ES cluster + Cloud SQL instance | Cloud SQL instance only (lighter) |

The Orchestration Cluster writes its secondary storage to the same Cloud SQL instance as Management Identity and Web Modeler.
Size the instance (`postgres_tier`, `postgres_disk_size_gb`) for that load.

## Shared Files

Most Terraform and procedure files are **symlinked** from `gke-single-region/` to avoid duplication.
Only files that differ for RDBMS are maintained as separate copies:

- `terraform/cluster/db.tf` — Adds the orchestration database credentials and outputs
- `helm-values/` — RDBMS-specific Helm values (no ES, RDBMS secondary storage)
- `manifests/setup-postgres-create-db.yml` — Creates the additional orchestration database
- `procedure/get-your-copy.sh` — Points at this directory
- `procedure/vars-create-db.sh` — Exports orchestration DB variables
- `procedure/create-setup-db-secret.sh` — Creates secret with orchestration DB credentials
- `procedure/create-external-db-secrets.sh` — Creates `orchestration-postgres-secret`
- `procedure/check-env-variables.sh` — Validates orchestration DB env vars

## Quick Start

Follow the same procedure as [`gke-single-region`](../gke-single-region/README.md), but use this directory instead,
and skip the Elasticsearch deployment: the RDBMS Helm values do not use the ECK overlay.
The Terraform state needs its own prefix, for example `-backend-config="prefix=camunda/gke-single-region-rdbms"`.
Both variants share `main.tf` (a symlink), so they also share `resource_prefix = "camunda"`: to run both
in one Google Cloud project, change `resource_prefix` here (replace the symlink with a copy), otherwise
every resource name collides.
