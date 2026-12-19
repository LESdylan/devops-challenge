locals {
  app_dir        = "${path.module}/../../intern-task-app"
  app_dockerfile = file("${local.app_dir}/Dockerfile")

  # Parsed from the Dockerfile so the port can't drift from the image.
  app_port = one([
    for m in regexall("(?m)^ENV PORT=([0-9]+)[[:blank:]]*$", local.app_dockerfile) : tonumber(m[0])
  ])
}
