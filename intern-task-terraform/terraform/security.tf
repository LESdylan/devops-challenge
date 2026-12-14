resource "aws_security_group" "app" {
  name        = var.name
  description = "SSH from one CIDR, the app port from anywhere, nothing else in."
  vpc_id      = aws_vpc.this.id

  tags = {
    Name = var.name
  }
}

resource "aws_vpc_security_group_ingress_rule" "ssh" {
  security_group_id = aws_security_group.app.id
  description       = "SSH from the operator only"
  cidr_ipv4         = var.ssh_cidr
  ip_protocol       = "tcp"
  from_port         = 22
  to_port           = 22
}

resource "aws_vpc_security_group_ingress_rule" "app" {
  security_group_id = aws_security_group.app.id
  description       = "The app, public"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = local.app_port
  to_port           = local.app_port
}

# The bootstrap downloads packages and the base image. A security group
# created by Terraform has no egress rule at all unless one is declared.
resource "aws_vpc_security_group_egress_rule" "all" {
  security_group_id = aws_security_group.app.id
  description       = "Outbound, for packages and image layers"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
}
