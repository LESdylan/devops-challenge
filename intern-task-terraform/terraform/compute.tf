locals {
  # EC2's 16384 limit is in bytes and length() counts characters, so count via base64.
  user_data_b64   = base64encode(local.user_data)
  user_data_bytes = length(local.user_data_b64) * 3 / 4 - length(regexall("=", local.user_data_b64))
}

resource "terraform_data" "bootstrap" {
  input = var.bootstrap_revision
}

resource "aws_instance" "app" {
  ami                    = var.ami_id
  instance_type          = var.instance_type
  subnet_id              = aws_subnet.public.id
  vpc_security_group_ids = [aws_security_group.app.id]
  user_data              = local.user_data

  metadata_options {
    http_tokens = "required"
  }

  root_block_device {
    volume_type = "gp3"
    encrypted   = true
  }

  tags = {
    Name = var.name
  }

  # Nothing references the route, but the one-time first boot needs it to install packages.
  depends_on = [aws_route.internet, aws_route_table_association.public]

  lifecycle {
    # cloud-init reads user_data only at first boot; bump bootstrap_revision to replace instead.
    ignore_changes       = [user_data]
    replace_triggered_by = [terraform_data.bootstrap]

    precondition {
      condition     = local.user_data_bytes <= 16384
      error_message = "user_data is over the 16384-byte EC2 limit: the embedded app files grew too large."
    }
  }
}
