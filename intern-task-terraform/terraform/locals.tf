locals {
  app_dir    = "${path.module}/../../intern-task-app"
  dockerfile = file("${local.app_dir}/Dockerfile")
  app_source = file("${local.app_dir}/app/app.py")

  # The app's port is decided once, in its Dockerfile. Reading it from there
  # means the security group, the host firewall, the container and the output
  # cannot disagree with the image; a Dockerfile without it fails the plan.
  app_port = tonumber(regex("(?m)^ENV PORT=(\\d+)\\s*$", local.dockerfile)[0])

  # What the host is set up with at first boot that the rest of the plan
  # relies on: the security group opens app_port and ssh_cidr, the output
  # reports app_port. A running instance cannot take a change to these, so a
  # change replaces it (see compute.tf) rather than leave the two disagreeing.
  host = {
    admin_user     = var.admin_user
    ssh_public_key = var.ssh_public_key
    ssh_cidr       = var.host_firewall_allows_ssh ? var.ssh_cidr : null
    app_port       = local.app_port
  }

  user_data = templatefile("${path.module}/templates/cloud-init.yaml.tftpl", merge(local.host, {
    dockerfile_b64 = base64encode(local.dockerfile)
    app_source_b64 = base64encode(local.app_source)
  }))
}
