mock_provider "aws" {
  mock_data "aws_subnet" {
    defaults = {
      availability_zone = "eu-west-1a"
    }
  }
  mock_data "aws_caller_identity" {
    defaults = {
      account_id = "000000000000"
    }
  }
  mock_resource "aws_iam_policy" {
    defaults = {
      arn = "arn:aws:iam::000000000000:policy/mock"
    }
  }
  mock_resource "aws_rds_cluster" {
    defaults = {
      cluster_resource_id = "cluster-ABC"
      endpoint            = "db.example"
      port                = 5432
    }
  }
}
mock_provider "random" {}
mock_provider "null" {}

variables {
  prefix                   = "test"
  vpc_id                   = "vpc-0abc123"
  vpc_cidr                 = "10.0.0.0/16"
  private_subnet_ids       = ["subnet-a1", "subnet-b2", "subnet-c3"]
  ecs_cluster_arn          = "arn:aws:ecs:eu-west-1:000000000000:cluster/test"
  task_execution_role_arn  = "arn:aws:iam::000000000000:role/exec"
  task_execution_role_name = "exec"
  secrets_kms_key_arn      = "arn:aws:kms:eu-west-1:000000000000:key/abc"
  seed_security_group_ids  = ["sg-ports"]
}

run "standalone_by_default" {
  command = plan

  assert {
    condition     = var.global_cluster_identifier == null
    error_message = "the cluster starts standalone"
  }
}

run "one_connect_policy_per_iam_user" {
  command = plan

  variables {
    db_seed_iam_usernames = ["camunda", "other"]
  }

  assert {
    condition     = length(aws_iam_policy.rds_db_connect) == 2
    error_message = "each IAM database user needs a connect policy"
  }
}

run "iam_auth_is_required" {
  command = plan

  variables {
    db_iam_auth_enabled = false
  }

  expect_failures = [var.db_iam_auth_enabled]
}

run "further_databases_get_roles_and_policies" {
  command = plan

  variables {
    databases = {
      hub      = { database_name = "camunda_hub", username = "camunda_hub" }
      provider = { database_name = "oidc_provider", username = "oidc_provider", auth = "password" }
    }
  }

  assert {
    condition     = length(aws_secretsmanager_secret.database) == 1 && contains(keys(aws_iam_policy.rds_db_connect), "camunda_hub")
    error_message = "a password database gets a secret, an IAM database gets a connect policy"
  }
}

run "unsafe_database_names_rejected" {
  command = plan

  variables {
    databases = {
      bad = { database_name = "x\"; DROP", username = "x" }
    }
  }

  expect_failures = [var.databases]
}

run "provisioned_by_default" {
  command = plan

  assert {
    condition     = local.serverlessv2_scaling == null
    error_message = "a provisioned instance class has no serverless scaling configuration"
  }
}

run "serverless_v2_gets_its_capacity_range" {
  command = plan

  variables {
    db_instance_class      = "db.serverless"
    db_serverless_capacity = { min_capacity = 1, max_capacity = 16 }
  }

  assert {
    condition     = local.serverlessv2_scaling == { min_capacity = 1, max_capacity = 16 }
    error_message = "db.serverless passes the capacity range to the cluster"
  }
}

run "serverless_v2_default_capacity" {
  command = plan

  variables {
    db_instance_class = "db.serverless"
  }

  assert {
    condition     = local.serverlessv2_scaling.min_capacity == 0.5 && local.serverlessv2_scaling.max_capacity == 8
    error_message = "the default capacity range is 0.5 to 8 ACU"
  }
}

run "serverless_v2_auto_pause_rejected" {
  command = plan

  variables {
    db_instance_class      = "db.serverless"
    db_serverless_capacity = { min_capacity = 0, max_capacity = 8 }
  }

  expect_failures = [var.db_serverless_capacity]
}

run "serverless_v2_inverted_range_rejected" {
  command = plan

  variables {
    db_instance_class      = "db.serverless"
    db_serverless_capacity = { min_capacity = 16, max_capacity = 8 }
  }

  expect_failures = [var.db_serverless_capacity]
}

run "serverless_v2_capacity_step_rejected" {
  command = plan

  variables {
    db_instance_class      = "db.serverless"
    db_serverless_capacity = { min_capacity = 0.75, max_capacity = 8 }
  }

  expect_failures = [var.db_serverless_capacity]
}

run "unknown_instance_class_rejected" {
  command = plan

  variables {
    db_instance_class = "serverless"
  }

  expect_failures = [var.db_instance_class]
}
