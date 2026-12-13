resource "terraform_data" "bootstrap_revision" {
  input = var.bootstrap_revision
}

resource "aws_instance" "app" {
  ami                         = var.ami_id
  instance_type               = var.instance_type
  subnet_id                   = aws_subnet.public.id
  vpc_security_group_ids      = [aws_security_group.app.id]
  associate_public_ip_address = true
  user_data                   = local.user_data

  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  root_block_device {
    encrypted   = true
    volume_type = "gp3"
    volume_size = 16
  }

  tags = {
    Name = var.name
  }

  lifecycle {
    # cloud-init reads user_data once, at first boot. A later change to it can
    # never reach this machine, so it is not a difference worth acting on:
    # ignoring it keeps the instance out of every unrelated plan.
    ignore_changes = [user_data]

    # The other half: when a new bootstrap must go out, say so by changing
    # bootstrap_revision. That replaces the instance, and the new one boots
    # with the user_data of the day.
    replace_triggered_by = [terraform_data.bootstrap_revision]

    precondition {
      condition     = length(local.user_data) <= 16384
      error_message = "user_data is over the 16 KiB EC2 limit."
    }
  }

  # First boot installs packages and pulls an image. Without the route and
  # its association in place before launch, cloud-init runs with no internet
  # and fails once, for good.
  depends_on = [
    aws_route.internet,
    aws_route_table_association.public,
  ]
}
