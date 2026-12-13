terraform {
  required_version = ">= 1.5"

  required_providers {
    aws = {
      source = "hashicorp/aws"
      # How a user_data change is planned is provider behaviour and has changed
      # between major versions, so the major version is part of the design.
      version = "~> 6.0"
    }
  }
}
