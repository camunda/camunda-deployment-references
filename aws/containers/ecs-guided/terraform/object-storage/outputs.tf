output "backup_bucket_name" {
  value       = var.create_backup_bucket ? module.backup[0].bucket_name : null
  description = "Name of the backup bucket, null when create_backup_bucket = false"
}

output "backup_access_policy_arn" {
  value       = var.create_backup_bucket ? module.backup[0].access_policy_arn : null
  description = "IAM policy granting access to the backup bucket; attach it to the Orchestration Cluster task role. null when create_backup_bucket = false"
}

output "lease_buckets" {
  value = {
    for zone, m in module.lease : zone => {
      bucket_name       = m.bucket_name
      access_policy_arn = m.access_policy_arn
    }
  }
  description = "Per zone: the node ID lease bucket and the IAM policy that grants access to it"
}
