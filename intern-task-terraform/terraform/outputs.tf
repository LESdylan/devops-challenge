output "public_ip" {
  description = "Public IPv4 address of the instance."
  value       = aws_instance.app.public_ip
}

output "app_port" {
  description = "Port the app listens on, as declared by its Dockerfile."
  value       = local.app_port
}
