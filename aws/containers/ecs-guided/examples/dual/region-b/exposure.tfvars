prefix = "camunda-demo-b"

enable_raft_nlb = true

# Who can reach the load balancers. Required: replace the documentation range below with
# yours. ["0.0.0.0/0"] opens them to the internet.
limit_access_to_cidrs = ["203.0.113.0/24"]
