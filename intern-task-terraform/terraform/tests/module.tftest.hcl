mock_provider "aws" {}

variables {
  ssh_cidr       = "203.0.113.7/32"
  ssh_public_key = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBo2NY6NWbvA7FpQmMd4v2pXfivep4y+0yrjLbTSrfqN test"
}

run "subnet_is_public" {
  assert {
    condition     = aws_vpc.main.enable_dns_support && aws_vpc.main.enable_dns_hostnames
    error_message = "The VPC must have DNS support and hostnames on."
  }
  assert {
    condition     = aws_subnet.public.vpc_id == aws_vpc.main.id && aws_subnet.public.map_public_ip_on_launch
    error_message = "The subnet must be in the VPC and give instances a public IP."
  }
  assert {
    condition     = aws_internet_gateway.main.vpc_id == aws_vpc.main.id
    error_message = "The internet gateway must be attached to the VPC."
  }
  assert {
    condition     = aws_route.internet.route_table_id == aws_route_table.public.id && aws_route.internet.gateway_id == aws_internet_gateway.main.id
    error_message = "The subnet's route table must route through the internet gateway."
  }
  assert {
    condition     = aws_route.internet.destination_cidr_block == "0.0.0.0/0"
    error_message = "The internet route must cover 0.0.0.0/0."
  }
  assert {
    condition     = aws_route_table_association.public.subnet_id == aws_subnet.public.id && aws_route_table_association.public.route_table_id == aws_route_table.public.id
    error_message = "The route table must be associated with the subnet."
  }
}

run "security_group_is_least_privilege" {
  assert {
    condition     = aws_vpc_security_group_ingress_rule.ssh.cidr_ipv4 == var.ssh_cidr
    error_message = "SSH must be open from ssh_cidr only."
  }
  assert {
    condition     = [aws_vpc_security_group_ingress_rule.ssh.security_group_id, aws_vpc_security_group_ingress_rule.ssh.ip_protocol, aws_vpc_security_group_ingress_rule.ssh.from_port, aws_vpc_security_group_ingress_rule.ssh.to_port] == [aws_security_group.app.id, "tcp", 22, 22]
    error_message = "The SSH rule must be tcp 22 on the app security group."
  }
  assert {
    condition     = [aws_vpc_security_group_ingress_rule.app.security_group_id, aws_vpc_security_group_ingress_rule.app.cidr_ipv4, aws_vpc_security_group_ingress_rule.app.from_port, aws_vpc_security_group_ingress_rule.app.to_port] == [aws_security_group.app.id, "0.0.0.0/0", 8080, 8080]
    error_message = "The app port (8080, from the Dockerfile) must be open from anywhere."
  }
  assert {
    condition     = [aws_vpc_security_group_egress_rule.http.from_port, aws_vpc_security_group_egress_rule.http.ip_protocol, aws_vpc_security_group_egress_rule.https.from_port, aws_vpc_security_group_egress_rule.https.ip_protocol] == [80, "tcp", 443, "tcp"]
    error_message = "Egress must be tcp 80 and 443 only."
  }
}

run "instance" {
  assert {
    condition     = aws_instance.app.subnet_id == aws_subnet.public.id && aws_instance.app.vpc_security_group_ids == toset([aws_security_group.app.id])
    error_message = "The instance must sit in the public subnet behind the app security group only."
  }
  assert {
    condition     = aws_instance.app.metadata_options[0].http_tokens == "required"
    error_message = "IMDSv2 must be required."
  }
  assert {
    condition     = aws_instance.app.root_block_device[0].encrypted && aws_instance.app.root_block_device[0].volume_type == "gp3"
    error_message = "The root volume must be encrypted gp3."
  }
  assert {
    condition     = aws_instance.app.user_data == local.user_data && local.user_data_bytes <= 16384
    error_message = "The instance must get the rendered user_data, within the 16384-byte limit."
  }
}

run "user_data" {
  variables {
    host_firewall_allows_ssh = false
  }

  assert {
    condition     = startswith(local.user_data, "#cloud-config\n")
    error_message = "user_data must be a cloud-config."
  }
  assert {
    condition     = [yamldecode(local.user_data).users[1].name, yamldecode(local.user_data).users[1].sudo, yamldecode(local.user_data).users[1].ssh_authorized_keys] == ["deploy", "ALL=(ALL) NOPASSWD:ALL", [var.ssh_public_key]]
    error_message = "user_data must create deploy with passwordless sudo and the key."
  }
  assert {
    condition     = alltrue([for f in ["Dockerfile", "app/app.py"] : contains([for w in yamldecode(local.user_data).write_files : w.content if w.path == "/opt/intern-task-app/${f}"], filebase64("${local.app_dir}/${f}"))])
    error_message = "user_data must carry intern-task-app's Dockerfile and app.py byte for byte."
  }
  assert {
    condition     = contains(yamldecode(local.user_data).runcmd, ["ufw", "allow", "8080/tcp"])
    error_message = "ufw must allow the app port."
  }
  assert {
    condition     = length([for c in yamldecode(local.user_data).runcmd : c if contains(c, "22")]) == 0
    error_message = "ufw must keep 22 closed when host_firewall_allows_ssh is false."
  }
  assert {
    condition     = contains(yamldecode(local.user_data).runcmd, ["systemctl", "enable", "--now", "--no-block", "intern-task-app.service"])
    error_message = "user_data must enable and start the app unit."
  }
}

run "user_data_with_host_ssh" {
  variables {
    host_firewall_allows_ssh = true
  }

  assert {
    condition     = contains(yamldecode(local.user_data).runcmd, ["ufw", "allow", "from", var.ssh_cidr, "to", "any", "port", "22", "proto", "tcp"])
    error_message = "With host_firewall_allows_ssh, ufw must allow 22 from ssh_cidr only."
  }
}

run "outputs" {
  assert {
    condition     = output.app_port == 8080
    error_message = "app_port must be 8080, read from intern-task-app/Dockerfile."
  }
  assert {
    condition     = output.public_ip == aws_instance.app.public_ip
    error_message = "public_ip must be the instance's public IP."
  }
}
