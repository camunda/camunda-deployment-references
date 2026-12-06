terraform {
  # 1.9 for the variable validations that refer to other variables.
  required_version = ">= 1.9.0"

  backend "s3" {
    encrypt = true
  }

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

provider "aws" {
  default_tags {
    tags = var.default_tags
  }
}
