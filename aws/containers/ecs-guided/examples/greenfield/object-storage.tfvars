prefix     = "camunda-demo"
aws_region = "eu-west-1"
zones      = ["zone-a"]

# Dev and test only: lets terraform destroy remove buckets that contain objects.
force_destroy = true

# Backups go to a versioned bucket of this stage. Without it the cluster has no backup
# store: no backup can be taken and nothing can be restored.
# create_backup_bucket = false
