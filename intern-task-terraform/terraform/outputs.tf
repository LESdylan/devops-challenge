output "app_port" {
  description = "The port the app listens on, read from intern-task-app/Dockerfile."
  value       = local.app_port

  precondition {
    condition     = local.app_port != null
    error_message = "intern-task-app/Dockerfile must set the port once, on its own line: ENV PORT=<number>."
  }
  precondition {
    condition = length(regexall(
      "(?m)^EXPOSE (\\$\\{PORT\\}|\\$PORT|${coalesce(local.app_port, 0)})(/tcp)?[[:blank:]]*$",
      local.app_dockerfile
    )) == 1
    error_message = "intern-task-app/Dockerfile must EXPOSE the port it sets in ENV PORT."
  }
}

output "public_ip" {
  description = "Public IPv4 address of the instance."
  value       = aws_instance.app.public_ip
}
