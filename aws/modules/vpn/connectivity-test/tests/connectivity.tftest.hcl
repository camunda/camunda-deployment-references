# Offline checks of the connectivity test root: the isolation and the short-lived
# VPN material it promises, planned against mock providers (no AWS access).

mock_provider "aws" {
  mock_data "aws_availability_zones" {
    defaults = {
      names = ["eu-west-3a", "eu-west-3b"]
    }
  }
  mock_data "aws_ssm_parameter" {
    defaults = {
      insecure_value = "ami-0123456789abcdef0"
    }
  }
}

mock_provider "tls" {}

# The VPN module iterates over the subnet ids, so they must be known at plan time:
# the workflow creates the subnet first with a targeted apply, the test overrides it.
override_resource {
  target          = aws_subnet.private
  override_during = plan
  values = {
    id = "subnet-0123456789abcdef0"
  }
}

variables {
  session                 = "unit-test"
  probe_token             = "0123456789abcdef0123456789abcdef"
  vpn_allowed_cidr_blocks = ["198.51.100.7/32"]
}

run "private_instance_without_internet" {
  command = plan

  assert {
    condition     = aws_instance.probe.associate_public_ip_address == false
    error_message = "The probe instance must not get a public IP"
  }

  assert {
    condition     = aws_subnet.private.map_public_ip_on_launch == false
    error_message = "The subnet must not assign public IPs"
  }

  assert {
    condition     = aws_instance.probe.instance_initiated_shutdown_behavior == "terminate"
    error_message = "The probe instance must terminate when it shuts itself down"
  }

  assert {
    condition     = aws_instance.probe.metadata_options[0].http_tokens == "required"
    error_message = "IMDSv2 must be required"
  }

  assert {
    condition     = length(aws_security_group.instance.egress) == 0
    error_message = "The probe instance must have no egress rule"
  }

  assert {
    condition = alltrue([
      for rule in aws_security_group.instance.ingress :
      length(coalesce(rule.cidr_blocks, [])) == 0 && length(coalesce(rule.ipv6_cidr_blocks, [])) == 0 && rule.from_port == 443 && rule.to_port == 443
    ])
    error_message = "The probe instance may only be reached on 443 from the VPN endpoint security group, never from a CIDR"
  }
}

run "vpn_open_to_the_world_is_refused" {
  command = plan

  variables {
    vpn_allowed_cidr_blocks = ["0.0.0.0/0"]
  }

  expect_failures = [var.vpn_allowed_cidr_blocks]
}

run "non_ci_region_is_refused" {
  command = plan

  variables {
    region = "us-east-1"
  }

  expect_failures = [var.region]
}

run "client_cidr_is_private_and_apart_from_the_vpc" {
  command = plan

  assert {
    condition     = cidrsubnet(var.vpn_client_cidr, 0, 0) != cidrsubnet(var.vpc_cidr, 0, 0) && startswith(var.vpn_client_cidr, "10.")
    error_message = "The client CIDR must be a private range outside the VPC (the module default 172.0.0.0/22 is public address space)"
  }
}
