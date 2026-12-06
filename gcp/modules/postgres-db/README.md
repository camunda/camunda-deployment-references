# postgres-db

Cloud SQL for PostgreSQL, regional (high availability), private IP only, TLS required, with point-in-time recovery and audit logging flags. Creates the admin user; component databases are created by the setup Job of the reference.

<!-- BEGIN_TF_DOCS -->
## Modules

No modules.
## Resources

| Name | Type |
| ---- | ---- |
| [google_sql_database_instance.this](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/sql_database_instance) | resource |
| [google_sql_user.admin](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/sql_user) | resource |
## Inputs

| Name | Description | Type | Default | Required |
| ---- | ----------- | ---- | ------- | :------: |
| <a name="input_admin_password"></a> [admin\_password](#input\_admin\_password) | Password of the admin user | `string` | n/a | yes |
| <a name="input_admin_username"></a> [admin\_username](#input\_admin\_username) | Name of the admin user | `string` | n/a | yes |
| <a name="input_backup_retention_count"></a> [backup\_retention\_count](#input\_backup\_retention\_count) | Number of daily backups kept | `number` | `7` | no |
| <a name="input_backup_start_time"></a> [backup\_start\_time](#input\_backup\_start\_time) | Start of the daily backup window, HH:MM in UTC | `string` | `"02:00"` | no |
| <a name="input_deletion_protection"></a> [deletion\_protection](#input\_deletion\_protection) | Refuse to delete the instance, from Terraform and from the API | `bool` | `true` | no |
| <a name="input_disk_size_gb"></a> [disk\_size\_gb](#input\_disk\_size\_gb) | Initial disk size in GiB; the disk grows automatically | `number` | `32` | no |
| <a name="input_instance_name"></a> [instance\_name](#input\_instance\_name) | Name of the Cloud SQL instance. Names cannot be reused for about a week after deletion | `string` | n/a | yes |
| <a name="input_labels"></a> [labels](#input\_labels) | Labels added to the instance | `map(string)` | `{}` | no |
| <a name="input_network_id"></a> [network\_id](#input\_network\_id) | ID of the VPC the private IP is allocated in | `string` | n/a | yes |
| <a name="input_postgres_version"></a> [postgres\_version](#input\_postgres\_version) | PostgreSQL major version | `string` | n/a | yes |
| <a name="input_project_id"></a> [project\_id](#input\_project\_id) | Google Cloud project of the instance | `string` | n/a | yes |
| <a name="input_region"></a> [region](#input\_region) | Region of the instance | `string` | n/a | yes |
| <a name="input_tier"></a> [tier](#input\_tier) | Machine tier of the instance | `string` | `"db-custom-2-7680"` | no |
| <a name="input_transaction_log_retention_days"></a> [transaction\_log\_retention\_days](#input\_transaction\_log\_retention\_days) | Days of transaction logs kept for point-in-time recovery | `number` | `7` | no |
## Outputs

| Name | Description |
| ---- | ----------- |
| <a name="output_connection_name"></a> [connection\_name](#output\_connection\_name) | Connection name of the instance (project:region:name) |
| <a name="output_instance_name"></a> [instance\_name](#output\_instance\_name) | Name of the instance |
| <a name="output_private_ip_address"></a> [private\_ip\_address](#output\_private\_ip\_address) | Private IP address of the instance |
<!-- END_TF_DOCS -->
