output "network_id" {
  description = "ID of the VPC"
  value       = google_compute_network.vpc.id
}

output "network_name" {
  description = "Name of the VPC"
  value       = google_compute_network.vpc.name
}

output "subnet_id" {
  description = "ID of the node subnet"
  value       = google_compute_subnetwork.nodes.id
}

output "subnet_name" {
  description = "Name of the node subnet"
  value       = google_compute_subnetwork.nodes.name
}

output "pods_range_name" {
  description = "Name of the secondary range for Pods"
  value       = google_compute_subnetwork.nodes.secondary_ip_range[0].range_name
}

output "services_range_name" {
  description = "Name of the secondary range for Services"
  value       = google_compute_subnetwork.nodes.secondary_ip_range[1].range_name
}

output "private_service_access_connection" {
  description = "Private Service Access connection; Cloud SQL private IP depends on it"
  value       = google_service_networking_connection.private_service_access.id
}
