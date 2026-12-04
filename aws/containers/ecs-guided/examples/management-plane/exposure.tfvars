prefix = "camunda-mgmt"

# Who can reach the load balancers. Required: replace the documentation range below with
# yours. ["0.0.0.0/0"] opens them to the internet.
limit_access_to_cidrs = ["203.0.113.0/24"]

# TLS on a hostname you control: the issuer and every login redirect are built from it, and the
# clusters (cluster/exposure.tfvars) are served over HTTPS too. Point its DNS at the load
# balancer after the apply.
alb_certificate_arn = "arn:aws:acm:eu-west-1:111111111111:certificate/00000000-0000-0000-0000-000000000001"
alb_public_hostname = "camunda.example.com"
