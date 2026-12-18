terraform {
  required_version = ">= 1.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    tls = {
      source  = "hashicorp/tls"
      version = "~> 4.0"
    }
  }

  # Partial configuration: bucket, key and region are passed to `terraform init`.
  # The state holds the VPN private keys, keep it in the encrypted S3 backend only.
  backend "s3" {}
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      owner      = var.owner
      purpose    = "smx-qa-vpn-test"
      ttl        = "1d"
      managed-by = "vpn-connectivity-test"
      session    = var.session
    }
  }

  # cloud-nuke adds this tag to fresh resources and breaks the idempotency check
  ignore_tags {
    keys = ["cloud-nuke-first-seen"]
  }
}
