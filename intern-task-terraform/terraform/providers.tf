provider "aws" {
  region = var.region

  # Nothing here is ever applied. These three let `terraform plan` compute a
  # real plan from fake credentials without calling AWS.
  skip_credentials_validation = true
  skip_requesting_account_id  = true
  skip_region_validation      = true

  default_tags {
    tags = {
      Project   = var.name
      ManagedBy = "terraform"
    }
  }
}
