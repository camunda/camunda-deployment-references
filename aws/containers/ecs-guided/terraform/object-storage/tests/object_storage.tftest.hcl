mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = {
      account_id = "000000000000"
    }
  }
}

variables {
  prefix     = "test"
  aws_region = "eu-west-1"
}

run "one_lease_bucket_per_zone" {
  command = plan

  variables {
    zones = ["london", "paris"]
  }

  assert {
    condition     = length(module.lease) == 2
    error_message = "each zone needs its own lease bucket"
  }
}

run "invalid_zone_name_rejected" {
  command = plan

  variables {
    zones = ["bad_zone"]
  }

  expect_failures = [var.zones]
}

run "backup_bucket_by_default" {
  command = plan

  variables {
    zones = ["zone-a"]
  }

  assert {
    condition     = length(module.backup) == 1
    error_message = "the backup bucket is created by default"
  }
}

run "no_backup_bucket" {
  command = plan

  variables {
    zones                = ["zone-a"]
    create_backup_bucket = false
  }

  assert {
    condition     = length(module.backup) == 0 && output.backup_bucket_name == null && output.backup_access_policy_arn == null
    error_message = "create_backup_bucket = false creates no backup bucket and outputs null"
  }

  assert {
    condition     = length(module.lease) == 1
    error_message = "the lease buckets do not depend on the backup bucket"
  }
}
