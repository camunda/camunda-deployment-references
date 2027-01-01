prefix = "camunda-lean"

# Aurora Serverless v2: the instance scales between the two capacities, in ACUs
# (1 ACU is about 2 GiB of memory). The minimum stays at 0.5 or more. A serverless
# cluster can later join an Aurora Global Database without changing its instance class.
db_instance_class = "db.serverless"
db_serverless_capacity = {
  min_capacity = 0.5
  max_capacity = 8
}
