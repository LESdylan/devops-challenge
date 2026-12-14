variable "ssh_cidr" {
  description = "The one CIDR allowed to reach SSH, e.g. your own address as 203.0.113.7/32. No default: nobody can guess it, and a wide one would be a hole."
  type        = string

  validation {
    condition     = can(cidrnetmask(var.ssh_cidr))
    error_message = "ssh_cidr must be a valid IPv4 CIDR such as 203.0.113.7/32."
  }

  # On the parsed mask, not the text: 0.0.0.0/00 is the whole internet too.
  # A value that does not parse is the check above's to refuse.
  validation {
    condition     = try(cidrnetmask(var.ssh_cidr) != "0.0.0.0", true)
    error_message = "ssh_cidr must not be the whole internet. Give the address you connect from."
  }
}

variable "name" {
  description = "Name given to the resources and used as their Project tag."
  type        = string
  default     = "intern-task-app"
}

variable "region" {
  description = "Region to deploy to. The default AMI id belongs to this region; change the two together."
  type        = string
  default     = "us-east-1"
}

# A data source would normally look the image up, but it calls AWS at plan
# time, which fake credentials cannot answer. Nothing here launches the image,
# so the default only has to be plausible: check it before a real apply.
variable "ami_id" {
  description = "Ubuntu 24.04 LTS (amd64) image in var.region. The bootstrap relies on apt, ufw and systemd as that release ships them."
  type        = string
  default     = "ami-0e86e20dae9224db8"

  validation {
    condition     = can(regex("^ami-[0-9a-f]{8,17}$", var.ami_id))
    error_message = "ami_id must look like ami-0123456789abcdef0."
  }
}

variable "instance_type" {
  description = "Instance size. The image is built on the instance at first boot, which fits in 1 GiB of memory."
  type        = string
  default     = "t3.micro"
}

variable "vpc_cidr" {
  description = "Address range of the VPC. The public subnet is its first /24."
  type        = string
  default     = "10.0.0.0/16"
}

variable "admin_user" {
  description = "Non-root user created on the instance, with passwordless sudo."
  type        = string
  default     = "deploy"
}

variable "ssh_public_key" {
  description = "Public key authorised for admin_user. Without one the user exists but nobody can log in as it."
  type        = string
  default     = null
}

variable "host_firewall_allows_ssh" {
  description = "Also open SSH (from ssh_cidr only) in the instance's own firewall. Off by default: the brief asks for the app port to be the only reachable one. Read at first boot, so changing it replaces the instance."
  type        = bool
  default     = false
}

variable "bootstrap_revision" {
  description = "Change this to roll out a new version of the app. user_data only runs at first boot, so the only honest way to apply a new one is a new instance, and that should be a decision rather than a side effect of an edit."
  type        = string
  default     = "1"
}
