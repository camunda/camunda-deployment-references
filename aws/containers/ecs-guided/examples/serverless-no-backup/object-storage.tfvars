prefix     = "camunda-lean"
aws_region = "eu-west-1"
zones      = ["zone-a"]

# No backup bucket: the cluster runs without a backup store. No backup can be taken and
# nothing can be restored, so keep this for clusters whose data you can lose.
create_backup_bucket = false

# Dev and test only: lets terraform destroy remove buckets that contain objects.
force_destroy = true
