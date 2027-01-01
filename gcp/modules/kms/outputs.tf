output "key_id" {
  description = "ID of the key that encrypts Kubernetes Secrets"
  value       = google_kms_crypto_key.gke_secrets.id
}

output "key_iam_member" {
  description = "IAM binding of the GKE service agent on the key; the cluster must be created after it"
  value       = google_kms_crypto_key_iam_member.gke_service_agent.id
}
