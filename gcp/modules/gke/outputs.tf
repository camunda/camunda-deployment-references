output "cluster_name" {
  description = "Name of the GKE cluster"
  value       = google_container_cluster.this.name
}

output "cluster_location" {
  description = "Location (region) of the GKE cluster"
  value       = google_container_cluster.this.location
}

output "cluster_endpoint" {
  description = "Public endpoint of the control plane"
  value       = google_container_cluster.this.endpoint
  sensitive   = true
}

output "workload_pool" {
  description = "Workload Identity pool of the cluster"
  value       = google_container_cluster.this.workload_identity_config[0].workload_pool
}

output "node_service_account" {
  description = "E-mail of the node service account"
  value       = google_service_account.nodes.email
}
