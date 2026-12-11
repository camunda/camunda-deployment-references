prefix = "camunda-emea"

# The OIDC provider redirects to the base_url declared for this cluster in
# oidc-provider.tfvars (https://emea.camunda.example.com). Serve the cluster on that hostname.
alb_certificate_arn = "arn:aws:acm:eu-west-1:111111111111:certificate/00000000-0000-0000-0000-000000000000"
alb_public_hostname = "emea.camunda.example.com"

# Who can reach the load balancers. Required: replace the documentation range below with
# yours. ["0.0.0.0/0"] opens them to the internet.
limit_access_to_cidrs = ["203.0.113.0/24"]
