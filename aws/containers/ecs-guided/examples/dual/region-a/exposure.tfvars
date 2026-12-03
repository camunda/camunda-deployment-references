prefix = "camunda-demo"

# The brokers of region B join through this internal load balancer. Enable it from the
# start if you expect to grow: adding it later makes the camunda stage register a target
# group on an existing ECS service, which Terraform may replace.
enable_raft_nlb = true

# Who can reach the load balancers. Required: replace the documentation range below with
# yours. ["0.0.0.0/0"] opens them to the internet.
limit_access_to_cidrs = ["203.0.113.0/24"]
