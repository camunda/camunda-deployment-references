data "aws_availability_zones" "available" {
  state = "available"
}

# Isolated VPC: no internet gateway, no NAT gateway. The only way in is the Client VPN.
resource "aws_vpc" "this" {
  cidr_block           = var.vpc_cidr
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = {
    Name = "vpn-test-${var.session}"
  }
}

resource "aws_subnet" "private" {
  vpc_id                  = aws_vpc.this.id
  cidr_block              = cidrsubnet(var.vpc_cidr, 1, 0)
  availability_zone       = data.aws_availability_zones.available.names[0]
  map_public_ip_on_launch = false

  tags = {
    Name = "vpn-test-${var.session}-private"
  }
}

# Take over the default security group so it allows nothing.
resource "aws_default_security_group" "this" {
  vpc_id = aws_vpc.this.id
}

module "vpn" {
  source = "../"

  vpn_name                = "vpn-test-${var.session}"
  vpc_id                  = aws_vpc.this.id
  vpc_subnet_ids          = [aws_subnet.private.id]
  vpc_target_network_cidr = var.vpc_cidr
  vpn_client_cidr         = var.vpn_client_cidr
  vpn_split_tunnel        = true
  vpn_allowed_cidr_blocks = var.vpn_allowed_cidr_blocks
  client_key_names        = ["github-runner"]

  # Short-lived material instead of the module defaults (10-year CA, 1-year certificates, 365-day logs).
  ca_common_name                           = "vpn-test-${var.session}.local"
  server_common_name                       = "server.vpn-test-${var.session}.local"
  ca_validity_period_hours                 = var.certificate_validity_hours
  ca_early_renewal_hours                   = 0
  server_certificate_validity_period_hours = var.certificate_validity_hours
  client_certificate_validity_period_hours = var.certificate_validity_hours
  vpn_cloudwatch_log_group_retention       = 1
  vpn_session_timeout_hours                = 8
}
