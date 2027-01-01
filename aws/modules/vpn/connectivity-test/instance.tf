data "aws_ssm_parameter" "al2023_arm64" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-arm64"
}

# Only the VPN endpoint's network interfaces may reach the instance, on 443. No egress at all
# (the empty list removes the default allow-all egress rule; replies are allowed, the group is stateful).
resource "aws_security_group" "instance" {
  name_prefix = "vpn-test-${var.session}-instance-"
  description = "Private test endpoint: HTTPS from the Client VPN endpoint only"
  vpc_id      = aws_vpc.this.id

  ingress {
    description     = "HTTPS from the Client VPN endpoint"
    from_port       = 443
    to_port         = 443
    protocol        = "tcp"
    security_groups = [module.vpn.security_group_id]
  }

  egress = []

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_instance" "probe" {
  ami                                  = data.aws_ssm_parameter.al2023_arm64.insecure_value
  instance_type                        = var.instance_type
  subnet_id                            = aws_subnet.private.id
  vpc_security_group_ids               = [aws_security_group.instance.id]
  associate_public_ip_address          = false
  instance_initiated_shutdown_behavior = "terminate"
  user_data_replace_on_change          = true

  user_data = templatefile("${path.module}/user-data.sh.tftpl", {
    probe_token      = var.probe_token
    lifetime_minutes = var.instance_lifetime_minutes
  })

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  root_block_device {
    volume_type           = "gp3"
    volume_size           = 8
    encrypted             = true
    delete_on_termination = true
  }

  tags = {
    Name = "vpn-test-${var.session}-probe"
  }

  volume_tags = {
    Name       = "vpn-test-${var.session}-probe"
    owner      = var.owner
    purpose    = "smx-qa-vpn-test"
    ttl        = "1d"
    managed-by = "vpn-connectivity-test"
    session    = var.session
  }
}
