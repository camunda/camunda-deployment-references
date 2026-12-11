# Camunda 8 on Google GKE, RDBMS variant

This folder describes the IaC of Camunda 8 on Google Kubernetes Engine (GKE), in a single region, with Cloud SQL for PostgreSQL as the secondary storage of the Orchestration Cluster.
Every file except `db.tf` is a symbolic link to [the Elasticsearch variant](../../../gke-single-region/terraform/cluster/).
The procedure is described in [the README of the reference architecture](../../README.md).

<!-- BEGIN_TF_DOCS -->
## Modules

| Name | Source | Version |
| ---- | ------ | ------- |
| <a name="module_gke"></a> [gke](#module\_gke) | ../../../../modules/gke | n/a |
| <a name="module_kms"></a> [kms](#module\_kms) | ../../../../modules/kms | n/a |
| <a name="module_network"></a> [network](#module\_network) | ../../../../modules/network | n/a |
| <a name="module_postgres_db"></a> [postgres\_db](#module\_postgres\_db) | ../../../../modules/postgres-db | n/a |
## Resources

| Name | Type |
| ---- | ---- |
| [google_dns_managed_zone_iam_member.dns](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/dns_managed_zone_iam_member) | resource |
| [google_project_iam_member.external_dns_reader](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/project_iam_member) | resource |
| [google_project_service.this](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/project_service) | resource |
| [google_service_account.dns](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/service_account) | resource |
| [google_service_account_iam_member.dns_workload_identity](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/service_account_iam_member) | resource |
| [random_password.db_admin](https://registry.terraform.io/providers/hashicorp/random/latest/docs/resources/password) | resource |
| [random_password.identity_db](https://registry.terraform.io/providers/hashicorp/random/latest/docs/resources/password) | resource |
| [random_password.orchestration_db](https://registry.terraform.io/providers/hashicorp/random/latest/docs/resources/password) | resource |
| [random_password.webmodeler_db](https://registry.terraform.io/providers/hashicorp/random/latest/docs/resources/password) | resource |
| [google_dns_managed_zone.this](https://registry.terraform.io/providers/hashicorp/google/latest/docs/data-sources/dns_managed_zone) | data source |
## Inputs

| Name | Description | Type | Default | Required |
| ---- | ----------- | ---- | ------- | :------: |
| <a name="input_deletion_protection"></a> [deletion\_protection](#input\_deletion\_protection) | Refuse to destroy the GKE cluster and the Cloud SQL instance. Set to false, apply, then destroy | `bool` | `true` | no |
| <a name="input_dns_zone_name"></a> [dns\_zone\_name](#input\_dns\_zone\_name) | Name of an existing Cloud DNS managed zone of the project for external-dns and cert-manager. Empty: no DNS service accounts | `string` | `""` | no |
| <a name="input_labels"></a> [labels](#input\_labels) | Labels added to every resource that supports them | `map(string)` | <pre>{<br/>  "environment": "testing",<br/>  "purpose": "reference-implementation"<br/>}</pre> | no |
| <a name="input_machine_type"></a> [machine\_type](#input\_machine\_type) | Machine type of the nodes (docs: n1/n2-standard-4 minimum) | `string` | `"n2-standard-4"` | no |
| <a name="input_master_authorized_networks"></a> [master\_authorized\_networks](#input\_master\_authorized\_networks) | CIDR blocks allowed to reach the GKE control plane, for example your workstation or VPN. Empty: no client outside Google Cloud can reach it | <pre>list(object({<br/>    cidr_block   = string<br/>    display_name = string<br/>  }))</pre> | `[]` | no |
| <a name="input_node_count_per_zone"></a> [node\_count\_per\_zone](#input\_node\_count\_per\_zone) | Nodes in each of the three zones; the documentation asks for four nodes or more in total | `number` | `2` | no |
| <a name="input_nodes_cidr"></a> [nodes\_cidr](#input\_nodes\_cidr) | Primary range of the node subnet | `string` | `"10.10.0.0/20"` | no |
| <a name="input_pods_cidr"></a> [pods\_cidr](#input\_pods\_cidr) | Secondary range for Pod IP addresses | `string` | `"10.20.0.0/14"` | no |
| <a name="input_postgres_disk_size_gb"></a> [postgres\_disk\_size\_gb](#input\_postgres\_disk\_size\_gb) | Initial disk size of the Cloud SQL instance, in GiB | `number` | `32` | no |
| <a name="input_postgres_tier"></a> [postgres\_tier](#input\_postgres\_tier) | Machine tier of the Cloud SQL instance | `string` | `"db-custom-2-7680"` | no |
| <a name="input_postgres_version"></a> [postgres\_version](#input\_postgres\_version) | PostgreSQL major version of Cloud SQL | `string` | `"18"` | no |
| <a name="input_private_endpoint"></a> [private\_endpoint](#input\_private\_endpoint) | Reach the GKE control plane only through its private endpoint, from the VPC | `bool` | `false` | no |
| <a name="input_project_id"></a> [project\_id](#input\_project\_id) | Google Cloud project to deploy into | `string` | n/a | yes |
| <a name="input_release_channel"></a> [release\_channel](#input\_release\_channel) | GKE release channel: RAPID, REGULAR or STABLE | `string` | `"REGULAR"` | no |
| <a name="input_services_cidr"></a> [services\_cidr](#input\_services\_cidr) | Secondary range for Service IP addresses | `string` | `"10.24.0.0/20"` | no |
## Outputs

| Name | Description |
| ---- | ----------- |
| <a name="output_camunda_database_identity"></a> [camunda\_database\_identity](#output\_camunda\_database\_identity) | n/a |
| <a name="output_camunda_database_orchestration"></a> [camunda\_database\_orchestration](#output\_camunda\_database\_orchestration) | n/a |
| <a name="output_camunda_database_webmodeler"></a> [camunda\_database\_webmodeler](#output\_camunda\_database\_webmodeler) | n/a |
| <a name="output_camunda_identity_db_password"></a> [camunda\_identity\_db\_password](#output\_camunda\_identity\_db\_password) | n/a |
| <a name="output_camunda_identity_db_username"></a> [camunda\_identity\_db\_username](#output\_camunda\_identity\_db\_username) | n/a |
| <a name="output_camunda_orchestration_db_password"></a> [camunda\_orchestration\_db\_password](#output\_camunda\_orchestration\_db\_password) | n/a |
| <a name="output_camunda_orchestration_db_username"></a> [camunda\_orchestration\_db\_username](#output\_camunda\_orchestration\_db\_username) | n/a |
| <a name="output_camunda_webmodeler_db_password"></a> [camunda\_webmodeler\_db\_password](#output\_camunda\_webmodeler\_db\_password) | n/a |
| <a name="output_camunda_webmodeler_db_username"></a> [camunda\_webmodeler\_db\_username](#output\_camunda\_webmodeler\_db\_username) | n/a |
| <a name="output_cert_manager_service_account_email"></a> [cert\_manager\_service\_account\_email](#output\_cert\_manager\_service\_account\_email) | Google service account of the cert-manager DNS01 solver, empty when DNS is disabled |
| <a name="output_dns_zone_domain"></a> [dns\_zone\_domain](#output\_dns\_zone\_domain) | Domain of the Cloud DNS managed zone, without the trailing dot, empty when DNS is disabled |
| <a name="output_dns_zone_name"></a> [dns\_zone\_name](#output\_dns\_zone\_name) | Cloud DNS managed zone used by external-dns and cert-manager, empty when disabled |
| <a name="output_external_dns_service_account_email"></a> [external\_dns\_service\_account\_email](#output\_external\_dns\_service\_account\_email) | Google service account of external-dns, empty when DNS is disabled |
| <a name="output_gke_cluster_location"></a> [gke\_cluster\_location](#output\_gke\_cluster\_location) | Region of the GKE cluster |
| <a name="output_gke_cluster_name"></a> [gke\_cluster\_name](#output\_gke\_cluster\_name) | Name of the GKE cluster |
| <a name="output_gke_get_credentials_command"></a> [gke\_get\_credentials\_command](#output\_gke\_get\_credentials\_command) | Command that writes the kubeconfig entry of the cluster |
| <a name="output_postgres_admin_password"></a> [postgres\_admin\_password](#output\_postgres\_admin\_password) | PostgreSQL admin password |
| <a name="output_postgres_admin_username"></a> [postgres\_admin\_username](#output\_postgres\_admin\_username) | PostgreSQL admin user |
| <a name="output_postgres_instance_name"></a> [postgres\_instance\_name](#output\_postgres\_instance\_name) | Name of the Cloud SQL instance |
| <a name="output_postgres_private_ip"></a> [postgres\_private\_ip](#output\_postgres\_private\_ip) | Private IP address of the Cloud SQL instance |
| <a name="output_postgres_version"></a> [postgres\_version](#output\_postgres\_version) | PostgreSQL major version |
| <a name="output_project_id"></a> [project\_id](#output\_project\_id) | Google Cloud project of the reference |
<!-- END_TF_DOCS -->
