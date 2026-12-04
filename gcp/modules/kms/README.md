# kms

Cloud KMS key ring and key that encrypt Kubernetes Secrets in the GKE control plane (application-layer secrets encryption). Only the GKE service agent of the project may use the key.

<!-- BEGIN_TF_DOCS -->
## Modules

No modules.
## Resources

| Name | Type |
| ---- | ---- |
| [google_kms_crypto_key.gke_secrets](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/kms_crypto_key) | resource |
| [google_kms_crypto_key_iam_member.gke_service_agent](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/kms_crypto_key_iam_member) | resource |
| [google_kms_key_ring.this](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/kms_key_ring) | resource |
| [google_project.this](https://registry.terraform.io/providers/hashicorp/google/latest/docs/data-sources/project) | data source |
## Inputs

| Name | Description | Type | Default | Required |
| ---- | ----------- | ---- | ------- | :------: |
| <a name="input_key_name"></a> [key\_name](#input\_key\_name) | Name of the key that encrypts Kubernetes Secrets | `string` | n/a | yes |
| <a name="input_key_ring_name"></a> [key\_ring\_name](#input\_key\_ring\_name) | Name of the key ring. Key ring names cannot be reused in a project once created | `string` | n/a | yes |
| <a name="input_labels"></a> [labels](#input\_labels) | Labels added to the key | `map(string)` | `{}` | no |
| <a name="input_project_id"></a> [project\_id](#input\_project\_id) | Google Cloud project of the key ring | `string` | n/a | yes |
| <a name="input_region"></a> [region](#input\_region) | Location of the key ring; must be the region of the GKE cluster | `string` | n/a | yes |
| <a name="input_rotation_period"></a> [rotation\_period](#input\_rotation\_period) | Automatic rotation period of the key, in seconds with an `s` suffix | `string` | `"7776000s"` | no |
## Outputs

| Name | Description |
| ---- | ----------- |
| <a name="output_key_iam_member"></a> [key\_iam\_member](#output\_key\_iam\_member) | IAM binding of the GKE service agent on the key; the cluster must be created after it |
| <a name="output_key_id"></a> [key\_id](#output\_key\_id) | ID of the key that encrypts Kubernetes Secrets |
<!-- END_TF_DOCS -->
