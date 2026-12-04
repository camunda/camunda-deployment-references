# network

VPC with one regional node subnet and its secondary ranges for Pods and Services, Cloud Router and Cloud NAT for the egress of private nodes, and Private Service Access for the Cloud SQL private IP.

<!-- BEGIN_TF_DOCS -->
## Modules

No modules.
## Resources

| Name | Type |
| ---- | ---- |
| [google_compute_global_address.private_service_access](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/compute_global_address) | resource |
| [google_compute_network.vpc](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/compute_network) | resource |
| [google_compute_router.router](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/compute_router) | resource |
| [google_compute_router_nat.nat](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/compute_router_nat) | resource |
| [google_compute_subnetwork.nodes](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/compute_subnetwork) | resource |
| [google_service_networking_connection.private_service_access](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/service_networking_connection) | resource |
## Inputs

| Name | Description | Type | Default | Required |
| ---- | ----------- | ---- | ------- | :------: |
| <a name="input_name_prefix"></a> [name\_prefix](#input\_name\_prefix) | Prefix of every resource name | `string` | n/a | yes |
| <a name="input_nodes_cidr"></a> [nodes\_cidr](#input\_nodes\_cidr) | Primary range of the node subnet | `string` | `"10.10.0.0/20"` | no |
| <a name="input_pods_cidr"></a> [pods\_cidr](#input\_pods\_cidr) | Secondary range of the node subnet used for Pod IP addresses | `string` | `"10.20.0.0/14"` | no |
| <a name="input_private_service_access_prefix_length"></a> [private\_service\_access\_prefix\_length](#input\_private\_service\_access\_prefix\_length) | Prefix length of the range reserved for Private Service Access (Cloud SQL private IP) | `number` | `20` | no |
| <a name="input_project_id"></a> [project\_id](#input\_project\_id) | Google Cloud project that holds the network | `string` | n/a | yes |
| <a name="input_region"></a> [region](#input\_region) | Region of the subnet, the router and Cloud NAT | `string` | n/a | yes |
| <a name="input_services_cidr"></a> [services\_cidr](#input\_services\_cidr) | Secondary range of the node subnet used for Service IP addresses | `string` | `"10.24.0.0/20"` | no |
## Outputs

| Name | Description |
| ---- | ----------- |
| <a name="output_network_id"></a> [network\_id](#output\_network\_id) | ID of the VPC |
| <a name="output_network_name"></a> [network\_name](#output\_network\_name) | Name of the VPC |
| <a name="output_pods_range_name"></a> [pods\_range\_name](#output\_pods\_range\_name) | Name of the secondary range for Pods |
| <a name="output_private_service_access_connection"></a> [private\_service\_access\_connection](#output\_private\_service\_access\_connection) | Private Service Access connection; Cloud SQL private IP depends on it |
| <a name="output_services_range_name"></a> [services\_range\_name](#output\_services\_range\_name) | Name of the secondary range for Services |
| <a name="output_subnet_id"></a> [subnet\_id](#output\_subnet\_id) | ID of the node subnet |
| <a name="output_subnet_name"></a> [subnet\_name](#output\_subnet\_name) | Name of the node subnet |
<!-- END_TF_DOCS -->
