prefix = "camunda-mgmt"

# Who can reach the load balancers. Required: replace the documentation range below with
# yours. ["0.0.0.0/0"] opens them to the internet.
limit_access_to_cidrs = ["203.0.113.0/24"]

# With TLS, set the certificate and the public hostname: every login redirect is built from it.
# alb_certificate_arn = "arn:aws:acm:eu-west-1:111111111111:certificate/..."
# alb_public_hostname = "camunda.example.com"
