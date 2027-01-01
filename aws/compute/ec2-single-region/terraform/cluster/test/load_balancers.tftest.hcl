# Copy test/fixtures/ci/fixture_local_override.tf to the root, then run
# terraform test -test-directory=test. Remove the override after the test.
mock_provider "aws" {}
mock_provider "tls" {}

override_data {
  target = data.aws_availability_zones.available
  values = { names = ["us-east-1a", "us-east-1b", "us-east-1c"] }
}

override_module {
  target = module.vpc
  outputs = {
    vpc_id                      = "vpc-test"
    vpc_cidr_block              = "10.200.0.0/16"
    private_subnets             = ["subnet-private-a", "subnet-private-b", "subnet-private-c"]
    private_subnets_cidr_blocks = ["10.200.0.0/20", "10.200.16.0/20", "10.200.32.0/20"]
    public_subnets              = ["subnet-public-a", "subnet-public-b", "subnet-public-c"]
    azs                         = ["us-east-1a", "us-east-1b", "us-east-1c"]
  }
}

run "public_by_default" {
  command = plan

  assert {
    condition = alltrue([
      !aws_lb.main[0].internal && aws_lb.main[0].subnets == toset(module.vpc.public_subnets),
      !aws_lb.grpc[0].internal && aws_lb.grpc[0].subnets == toset(module.vpc.public_subnets),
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
      aws_lb.main[0].internal && aws_lb.main[0].subnets == toset(module.vpc.private_subnets),
      aws_lb.grpc[0].internal && aws_lb.grpc[0].subnets == toset(module.vpc.private_subnets),
    ])
    error_message = "Application and gRPC load balancers should use private subnets when internal"
  }
}
