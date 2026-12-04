# gke

Regional, VPC-native Google Kubernetes Engine cluster with private nodes, Workload Identity, Dataplane V2, Cloud KMS encryption of Kubernetes Secrets and a dedicated node service account. One managed node pool of `pd-ssd` boot disks spans the zones of the region.

<!-- BEGIN_TF_DOCS -->
## Modules

No modules.
## Resources

| Name | Type |
| ---- | ---- |
| [google_container_cluster.this](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/container_cluster) | resource |
| [google_container_node_pool.camunda](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/container_node_pool) | resource |
| [google_project_iam_member.nodes](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/project_iam_member) | resource |
| [google_service_account.nodes](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/service_account) | resource |
## Inputs

| Name | Description | Type | Default | Required |
| ---- | ----------- | ---- | ------- | :------: |
| <a name="input_cluster_name"></a> [cluster\_name](#input\_cluster\_name) | Name of the GKE cluster | `string` | n/a | yes |
| <a name="input_deletion_protection"></a> [deletion\_protection](#input\_deletion\_protection) | Refuse to destroy the cluster from Terraform | `bool` | `true` | no |
| <a name="input_disk_size_gb"></a> [disk\_size\_gb](#input\_disk\_size\_gb) | Boot disk size of the nodes, in GiB | `number` | `100` | no |
| <a name="input_kms_key_id"></a> [kms\_key\_id](#input\_kms\_key\_id) | Cloud KMS key that encrypts Kubernetes Secrets | `string` | n/a | yes |
| <a name="input_labels"></a> [labels](#input\_labels) | Labels added to the cluster and its nodes | `map(string)` | n/a | yes |
| <a name="input_machine_type"></a> [machine\_type](#input\_machine\_type) | Machine type of the nodes | `string` | `"n2-standard-4"` | no |
| <a name="input_master_authorized_networks"></a> [master\_authorized\_networks](#input\_master\_authorized\_networks) | CIDR blocks allowed to reach the public control plane endpoint. Empty: no client outside Google Cloud | <pre>list(object({<br/>    cidr_block   = string<br/>    display_name = string<br/>  }))</pre> | `[]` | no |
| <a name="input_network_id"></a> [network\_id](#input\_network\_id) | ID of the VPC | `string` | n/a | yes |
| <a name="input_node_count_per_zone"></a> [node\_count\_per\_zone](#input\_node\_count\_per\_zone) | Nodes in each zone of the node pool | `number` | `2` | no |
| <a name="input_pods_range_name"></a> [pods\_range\_name](#input\_pods\_range\_name) | Secondary range of the subnet for Pods | `string` | n/a | yes |
| <a name="input_private_endpoint"></a> [private\_endpoint](#input\_private\_endpoint) | Reach the control plane only through its private endpoint, from the VPC | `bool` | `false` | no |
| <a name="input_project_id"></a> [project\_id](#input\_project\_id) | Google Cloud project of the cluster | `string` | n/a | yes |
| <a name="input_region"></a> [region](#input\_region) | Region of the regional cluster | `string` | n/a | yes |
| <a name="input_release_channel"></a> [release\_channel](#input\_release\_channel) | GKE release channel: RAPID, REGULAR or STABLE | `string` | `"REGULAR"` | no |
| <a name="input_services_range_name"></a> [services\_range\_name](#input\_services\_range\_name) | Secondary range of the subnet for Services | `string` | n/a | yes |
| <a name="input_subnet_id"></a> [subnet\_id](#input\_subnet\_id) | ID of the node subnet | `string` | n/a | yes |
| <a name="input_zones"></a> [zones](#input\_zones) | Zones of the cluster and its node pool; three zones for zone redundancy | `list(string)` | n/a | yes |
## Outputs

| Name | Description |
| ---- | ----------- |
| <a name="output_cluster_endpoint"></a> [cluster\_endpoint](#output\_cluster\_endpoint) | Public endpoint of the control plane |
| <a name="output_cluster_location"></a> [cluster\_location](#output\_cluster\_location) | Location (region) of the GKE cluster |
| <a name="output_cluster_name"></a> [cluster\_name](#output\_cluster\_name) | Name of the GKE cluster |
| <a name="output_node_service_account"></a> [node\_service\_account](#output\_node\_service\_account) | E-mail of the node service account |
| <a name="output_workload_pool"></a> [workload\_pool](#output\_workload\_pool) | Workload Identity pool of the cluster |
<!-- END_TF_DOCS -->
