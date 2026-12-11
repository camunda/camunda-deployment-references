prefix = "camunda-demo"

# Aurora Global Databases do not support db.t3 / db.t4g. Keep the default for a demo that
# stays in one region; start from an r-class if you plan to add a second region.
# db_instance_class = "db.r6g.large"

# Aurora Serverless v2 instead of a provisioned instance (see ../serverless-no-backup):
# db_instance_class      = "db.serverless"
# db_serverless_capacity = { min_capacity = 0.5, max_capacity = 8 }
