locals {
  app_dir    = "${path.module}/../../intern-task-app"
  dockerfile = file("${local.app_dir}/Dockerfile")
  app_source = file("${local.app_dir}/app/app.py")

  # The app's port is decided once, in its Dockerfile. Reading it from there
  # means the security group, the host firewall, the container and the output
  # cannot disagree with the image; a Dockerfile without it fails the plan.
  app_port = tonumber(regex("(?m)^ENV PORT=(\\d+)\\s*$", local.dockerfile)[0])

  user_data = templatefile("${path.module}/templates/cloud-init.yaml.tftpl", {
    admin_user     = var.admin_user
    ssh_public_key = var.ssh_public_key
    ssh_cidr       = var.host_firewall_allows_ssh ? var.ssh_cidr : null
    app_port       = local.app_port
    dockerfile_b64 = base64encode(local.dockerfile)
    app_source_b64 = base64encode(local.app_source)
  })
}
