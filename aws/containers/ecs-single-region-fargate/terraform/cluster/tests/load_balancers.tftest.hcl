mock_provider "aws" {}
mock_provider "random" {}
mock_provider "null" {}

override_data {
  target = data.aws_availability_zones.available
  values = { names = ["us-east-1a", "us-east-1b", "us-east-1c"] }
}

override_data {
  target = data.aws_servicequotas_service_quota.elastic_ip_quota
  values = { value = 100 }
}

override_data {
  target = data.aws_eips.current_usage
  values = { public_ips = [] }
}

override_data {
  target = data.aws_vpcs.current_vpcs
  values = { ids = [] }
}

override_module {
  target = module.vpc
  outputs = {
    vpc_id          = "vpc-test"
    vpc_cidr_block  = "10.190.0.0/16"
    private_subnets = ["subnet-private-a", "subnet-private-b", "subnet-private-c"]
    public_subnets  = ["subnet-public-a", "subnet-public-b", "subnet-public-c"]
  }
}

run "public_by_default" {
  command = plan

  assert {
    condition = alltrue([
      !aws_lb.main.internal && aws_lb.main.subnets == toset(module.vpc.public_subnets),
      !aws_lb.grpc.internal && aws_lb.grpc.subnets == toset(module.vpc.public_subnets),
    ])
    error_message = "Application and gRPC load balancers should use public subnets by default"
  }
}

run "internal_when_enabled" {
  command = plan

  variables {
    internal_load_balancers = true
  }

  assert {
    condition = alltrue([
      aws_lb.main.internal && aws_lb.main.subnets == toset(module.vpc.private_subnets),
      aws_lb.grpc.internal && aws_lb.grpc.subnets == toset(module.vpc.private_subnets),
    ])
    error_message = "Application and gRPC load balancers should use private subnets when internal"
  }
}

run "remote_access_uses_cidrs" {
  command = plan

  variables {
    limit_access_to_cidrs = ["192.0.2.0/24"]
  }

  assert {
    condition = alltrue(concat(
      [for rule in aws_security_group.allow_remote_80_443.ingress : toset(rule.cidr_blocks) == toset(var.limit_access_to_cidrs)],
      [for rule in aws_security_group.allow_remote_9600.ingress : toset(rule.cidr_blocks) == toset(var.limit_access_to_cidrs)],
      [for rule in aws_security_group.allow_remote_grpc.ingress : toset(rule.cidr_blocks) == toset(var.limit_access_to_cidrs)],
    ))
    error_message = "Remote load balancer ingress should use the configured CIDRs"
  }
}
