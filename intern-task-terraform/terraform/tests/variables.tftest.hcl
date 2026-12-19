mock_provider "aws" {}

variables {
  ssh_cidr       = "203.0.113.7/32"
  ssh_public_key = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBo2NY6NWbvA7FpQmMd4v2pXfivep4y+0yrjLbTSrfqN test"
}

run "ssh_cidr_accepts_a_host" {
  command = plan
}

run "ssh_cidr_rejects_the_world" {
  command = plan
  variables {
    ssh_cidr = "0.0.0.0/0"
  }
  expect_failures = [var.ssh_cidr]
}

run "ssh_cidr_rejects_a_bare_ip" {
  command = plan
  variables {
    ssh_cidr = "203.0.113.7"
  }
  expect_failures = [var.ssh_cidr]
}

run "ssh_cidr_rejects_a_host_address_with_a_prefix" {
  command = plan
  variables {
    ssh_cidr = "203.0.113.7/24"
  }
  expect_failures = [var.ssh_cidr]
}

run "ssh_cidr_rejects_ipv6" {
  command = plan
  variables {
    ssh_cidr = "::/0"
  }
  expect_failures = [var.ssh_cidr]
}

run "admin_user_rejects_root" {
  command = plan
  variables {
    admin_user = "root"
  }
  expect_failures = [var.admin_user]
}
