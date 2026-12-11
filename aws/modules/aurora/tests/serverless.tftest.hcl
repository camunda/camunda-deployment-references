mock_provider "aws" {}

variables {
  cluster_name = "test"
  username     = "admin"
  password     = "not-a-real-password" # gitleaks:allow (mocked provider, never sent anywhere)
  subnet_ids   = ["subnet-a1", "subnet-b2", "subnet-c3"]
  cidr_blocks  = ["10.0.0.0/16"]
  vpc_id       = "vpc-0abc123"
}

run "provisioned_cluster_has_no_scaling_configuration" {
  command = plan

  assert {
    condition     = length(aws_rds_cluster.aurora_cluster.serverlessv2_scaling_configuration) == 0
    error_message = "a provisioned cluster must not get a serverless scaling configuration"
  }
}

run "serverless_v2_cluster" {
  command = plan

  variables {
    instance_class                     = "db.serverless"
    serverlessv2_scaling_configuration = { min_capacity = 0.5, max_capacity = 8 }
  }

  assert {
    condition     = aws_rds_cluster.aurora_cluster.serverlessv2_scaling_configuration[0].max_capacity == 8
    error_message = "db.serverless sets the capacity range on the cluster"
  }

  assert {
    condition     = aws_rds_cluster_instance.aurora_instance[0].instance_class == "db.serverless"
    error_message = "the instances are db.serverless"
  }
}

run "serverless_v2_without_capacity_rejected" {
  command = plan

  variables {
    instance_class = "db.serverless"
  }

  expect_failures = [aws_rds_cluster.aurora_cluster]
}

run "capacity_out_of_range_rejected" {
  command = plan

  variables {
    instance_class                     = "db.serverless"
    serverlessv2_scaling_configuration = { min_capacity = 0.5, max_capacity = 512 }
  }

  expect_failures = [var.serverlessv2_scaling_configuration]
}
