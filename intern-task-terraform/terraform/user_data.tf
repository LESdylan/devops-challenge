locals {
  cloud_config = {
    users = [
      "default",
      {
        name                = var.admin_user
        shell               = "/bin/bash"
        sudo                = "ALL=(ALL) NOPASSWD:ALL"
        lock_passwd         = true
        ssh_authorized_keys = [var.ssh_public_key]
      },
    ]

    # docker-buildx so the image builds with BuildKit, like task 1, not the legacy builder.
    package_update = true
    packages       = ["docker.io", "docker-buildx", "ufw"]

    write_files = concat(
      [
        for f in ["Dockerfile", "app/app.py"] : {
          path        = "/opt/intern-task-app/${f}"
          encoding    = "b64"
          content     = filebase64("${local.app_dir}/${f}")
          owner       = "root:root"
          permissions = "0644"
        }
      ],
      [
        {
          path        = "/etc/systemd/system/intern-task-app.service"
          encoding    = "b64"
          content     = filebase64("${path.module}/files/intern-task-app.service")
          owner       = "root:root"
          permissions = "0644"
        },
      ],
    )

    runcmd = concat(
      [
        ["ufw", "default", "deny", "incoming"],
        ["ufw", "default", "allow", "outgoing"],
        ["ufw", "allow", "${local.app_port}/tcp"],
      ],
      var.host_firewall_allows_ssh ? [["ufw", "allow", "from", var.ssh_cidr, "to", "any", "port", "22", "proto", "tcp"]] : [],
      [
        ["ufw", "--force", "enable"],
        ["systemctl", "daemon-reload"],
        ["systemctl", "enable", "--now", "--no-block", "intern-task-app.service"],
      ],
    )
  }

  user_data = "#cloud-config\n${yamlencode(local.cloud_config)}"
}
