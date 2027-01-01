# vpn connectivity test

Proves that a client (a GitHub-hosted runner in CI) reaches a private address in AWS through the
[Client VPN module](../), and only through it. Run by
`.github/workflows/aws_modules_vpn_connectivity_tests.yml`.

What it creates, all tagged `purpose=smx-qa-vpn-test`, `managed-by=vpn-connectivity-test` and
`session=<run>`:

- an isolated VPC with one private subnet: no internet gateway, no NAT gateway;
- a `t4g.nano` probe instance without public IP, IAM role or egress, reachable on 443 only from the
  VPN endpoint's security group. It serves a per-run token over HTTPS (self-signed) and shuts itself
  down, and terminates, after `instance_lifetime_minutes`;
- the Client VPN endpoint of the module, split tunnel, with a CA, server and client certificates valid
  for `certificate_validity_hours` and connection logs kept one day.

## Security notes

- The Client VPN endpoint has a public DNS name and accepts connections from anywhere: clients are
  authenticated by mutual TLS (certificates of this run only). AWS applies its security group to the
  endpoint's network interfaces in the VPC (traffic from VPN clients into the VPC); it is not documented
  to filter who may connect, so do not count on the ingress rule on UDP 443 set from
  `vpn_allowed_cidr_blocks` (the runner's address in CI). Restricting connections themselves needs a
  Client VPN authorization policy or a client-connect handler, which this test does not use.
- The module imports the CA **with its private key** into ACM, and the Terraform state holds every
  private key: keep the state in the encrypted S3 backend, and delete it after the destroy.
- `vpn_client_config` contains the client private key: write it to a file with mode 600, never print it.

## Run it by hand

```bash
terraform init -backend-config=bucket=<bucket> -backend-config=key=<prefix>/<session>.tfstate -backend-config=region=<bucket-region>
export TF_VAR_session=<session> TF_VAR_probe_token="$(openssl rand -hex 16)" TF_VAR_vpn_allowed_cidr_blocks='["<your-ip>/32"]'
# The module iterates over the subnet ids: they must exist before the full plan.
terraform apply -target=aws_subnet.private
terraform apply
terraform output -json resource_ids > resource_ids.json
(umask 077; terraform output -raw vpn_client_config > client.ovpn)
./scripts/check-client-config.sh client.ovpn 5
./scripts/probe.sh unreachable "$(terraform output -raw probe_private_ip)"
# connect with openvpn, then:
./scripts/probe.sh reachable "$(terraform output -raw probe_private_ip)" <file holding the token>
terraform destroy
./scripts/verify-teardown.sh resource_ids.json
```

<!-- BEGIN_TF_DOCS -->
## Modules

| Name | Source | Version |
| ---- | ------ | ------- |
| <a name="module_vpn"></a> [vpn](#module\_vpn) | ../ | n/a |
## Resources

| Name | Type |
| ---- | ---- |
| [aws_default_security_group.this](https://registry.terraform.io/providers/hashicorp/aws/latest/docs/resources/default_security_group) | resource |
| [aws_instance.probe](https://registry.terraform.io/providers/hashicorp/aws/latest/docs/resources/instance) | resource |
| [aws_security_group.instance](https://registry.terraform.io/providers/hashicorp/aws/latest/docs/resources/security_group) | resource |
| [aws_subnet.private](https://registry.terraform.io/providers/hashicorp/aws/latest/docs/resources/subnet) | resource |
| [aws_vpc.this](https://registry.terraform.io/providers/hashicorp/aws/latest/docs/resources/vpc) | resource |
| [aws_availability_zones.available](https://registry.terraform.io/providers/hashicorp/aws/latest/docs/data-sources/availability_zones) | data source |
| [aws_ssm_parameter.al2023_arm64](https://registry.terraform.io/providers/hashicorp/aws/latest/docs/data-sources/ssm_parameter) | data source |
## Inputs

| Name | Description | Type | Default | Required |
| ---- | ----------- | ---- | ------- | :------: |
| <a name="input_certificate_validity_hours"></a> [certificate\_validity\_hours](#input\_certificate\_validity\_hours) | Validity of the CA, server and client certificates generated for this run | `number` | `4` | no |
| <a name="input_instance_lifetime_minutes"></a> [instance\_lifetime\_minutes](#input\_instance\_lifetime\_minutes) | The instance shuts itself down (and terminates) after this many minutes, whatever happens to the run | `number` | `120` | no |
| <a name="input_instance_type"></a> [instance\_type](#input\_instance\_type) | Type of the private test instance (arm64) | `string` | `"t4g.nano"` | no |
| <a name="input_owner"></a> [owner](#input\_owner) | Value of the owner tag | `string` | `"marcel-dias"` | no |
| <a name="input_probe_token"></a> [probe\_token](#input\_probe\_token) | Random value the private endpoint returns, so the client knows it reached this run's instance | `string` | n/a | yes |
| <a name="input_region"></a> [region](#input\_region) | CI region to create the test in | `string` | `"eu-west-3"` | no |
| <a name="input_session"></a> [session](#input\_session) | Unique id of this test run, used in names and the session tag (e.g. gh-<run\_id>-<attempt>) | `string` | n/a | yes |
| <a name="input_vpc_cidr"></a> [vpc\_cidr](#input\_vpc\_cidr) | CIDR of the temporary VPC (must not overlap the runner's networks) | `string` | `"10.231.0.0/24"` | no |
| <a name="input_vpn_allowed_cidr_blocks"></a> [vpn\_allowed\_cidr\_blocks](#input\_vpn\_allowed\_cidr\_blocks) | Source CIDRs written to the ingress rule of the VPN endpoint security group (the runner's egress IP) | `list(string)` | n/a | yes |
| <a name="input_vpn_client_cidr"></a> [vpn\_client\_cidr](#input\_vpn\_client\_cidr) | Addresses given to VPN clients (private range, /22 at least, outside vpc\_cidr) | `string` | `"10.232.0.0/22"` | no |
## Outputs

| Name | Description |
| ---- | ----------- |
| <a name="output_probe_private_ip"></a> [probe\_private\_ip](#output\_probe\_private\_ip) | Private address of the test instance |
| <a name="output_resource_ids"></a> [resource\_ids](#output\_resource\_ids) | Identifiers of the AWS resources created by this test |
| <a name="output_vpc_cidr"></a> [vpc\_cidr](#output\_vpc\_cidr) | CIDR the VPN routes to (split tunnel) |
| <a name="output_vpn_client_config"></a> [vpn\_client\_config](#output\_vpn\_client\_config) | OpenVPN client configuration, with the client private key inline |
<!-- END_TF_DOCS -->
