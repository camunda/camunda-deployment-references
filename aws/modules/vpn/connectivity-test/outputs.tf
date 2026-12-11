output "probe_private_ip" {
  description = "Private address of the test instance"
  value       = aws_instance.probe.private_ip
}

output "vpc_cidr" {
  description = "CIDR the VPN routes to (split tunnel)"
  value       = var.vpc_cidr
}

output "vpn_client_config" {
  description = "OpenVPN client configuration, with the client private key inline"
  value       = module.vpn.vpn_configs["github-runner"]
  sensitive   = true
}

# Identifiers of every AWS object, for the teardown check (scripts/verify-teardown.sh).
output "resource_ids" {
  description = "Identifiers of the AWS resources created by this test"
  value = {
    region              = var.region
    session             = var.session
    vpc_id              = aws_vpc.this.id
    subnet_id           = aws_subnet.private.id
    instance_id         = aws_instance.probe.id
    instance_sg_id      = aws_security_group.instance.id
    vpn_sg_id           = module.vpn.security_group_id
    client_vpn_endpoint = module.vpn.vpn_endpoint_id
    acm_certificates    = module.vpn.acm_certificate_arns
    log_group           = module.vpn.log_group_name
  }
}
