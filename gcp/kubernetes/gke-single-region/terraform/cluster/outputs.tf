output "project_id" {
  description = "Google Cloud project of the reference"
  value       = var.project_id
}

output "gke_cluster_name" {
  description = "Name of the GKE cluster"
  value       = module.gke.cluster_name
}

output "gke_cluster_location" {
  description = "Region of the GKE cluster"
  value       = module.gke.cluster_location
}

output "gke_get_credentials_command" {
  description = "Command that writes the kubeconfig entry of the cluster"
  value       = "gcloud container clusters get-credentials ${module.gke.cluster_name} --region ${module.gke.cluster_location} --project ${var.project_id}"
}

output "dns_zone_name" {
  description = "Cloud DNS managed zone used by external-dns and cert-manager, empty when disabled"
  value       = var.dns_zone_name
}

output "dns_zone_domain" {
  description = "Domain of the Cloud DNS managed zone, without the trailing dot, empty when DNS is disabled"
  value       = local.dns_enabled ? trimsuffix(data.google_dns_managed_zone.this[0].dns_name, ".") : ""
}

output "external_dns_service_account_email" {
  description = "Google service account of external-dns, empty when DNS is disabled"
  value       = local.dns_enabled ? google_service_account.dns["external-dns"].email : ""
}

output "cert_manager_service_account_email" {
  description = "Google service account of the cert-manager DNS01 solver, empty when DNS is disabled"
  value       = local.dns_enabled ? google_service_account.dns["cert-manager"].email : ""
}
