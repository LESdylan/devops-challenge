variable "ssh_cidr" {
  description = "IPv4 CIDR allowed to reach SSH, e.g. your address as a /32."
  type        = string

  validation {
    condition = (
      can(regex("^[0-9]+\\.[0-9]+\\.[0-9]+\\.[0-9]+/[0-9]+$", var.ssh_cidr))
      ? can(cidrhost(var.ssh_cidr, 0)) && cidrsubnet(var.ssh_cidr, 0, 0) == var.ssh_cidr && !endswith(var.ssh_cidr, "/0")
      : false
    )
    error_message = "ssh_cidr must be one IPv4 network written as its network address (e.g. 203.0.113.7/32), and not /0."
  }
}

variable "ssh_public_key" {
  description = "OpenSSH public key installed for admin_user, e.g. the contents of ~/.ssh/id_ed25519.pub."
  type        = string
}

variable "region" {
  description = "AWS region. The default ami_id is from us-east-1."
  type        = string
  default     = "us-east-1"
}

variable "name" {
  description = "Name given to the resources and used as their Project tag."
  type        = string
  default     = "intern-task-app"
}

variable "availability_zone" {
  description = "Availability zone of the subnet, in region."
  type        = string
  default     = "us-east-1a"
}

variable "ami_id" {
  description = "Ubuntu 24.04 amd64 AMI in us-east-1, release 20261017."
  type        = string
  default     = "ami-02a9cdd4e98bc3c78"
}

variable "instance_type" {
  description = "EC2 instance type. Must be x86_64 to match the default AMI."
  type        = string
  default     = "t3.micro"
}

variable "vpc_cidr" {
  description = "IPv4 CIDR of the VPC."
  type        = string
  default     = "10.0.0.0/16"
}

variable "subnet_cidr" {
  description = "IPv4 CIDR of the public subnet, inside vpc_cidr."
  type        = string
  default     = "10.0.1.0/24"
}

variable "admin_user" {
  description = "Non-root user cloud-init creates with passwordless sudo and ssh_public_key."
  type        = string
  default     = "deploy"

  validation {
    condition     = can(regex("^[a-z][a-z0-9_-]{0,31}$", var.admin_user)) && var.admin_user != "root"
    error_message = "admin_user must be a lowercase login name of 1 to 32 characters, other than root."
  }
}

variable "host_firewall_allows_ssh" {
  description = "Also open 22/tcp from ssh_cidr in the host firewall."
  type        = bool
  default     = false
}

variable "bootstrap_revision" {
  description = "Bump to replace the instance with one that boots the current user_data."
  type        = number
  default     = 1
}
