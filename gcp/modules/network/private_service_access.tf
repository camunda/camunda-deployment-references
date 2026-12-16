# Private Service Access: Cloud SQL gets a private IP in a range reserved in this VPC
# and is reachable from the cluster without a public address.
resource "google_compute_global_address" "private_service_access" {
  project       = var.project_id
  name          = "${var.name_prefix}-psa"
  purpose       = "VPC_PEERING"
  address_type  = "INTERNAL"
  prefix_length = var.private_service_access_prefix_length
  network       = google_compute_network.vpc.id
}

resource "google_service_networking_connection" "private_service_access" {
  network                 = google_compute_network.vpc.id
  service                 = "servicenetworking.googleapis.com"
  reserved_peering_ranges = [google_compute_global_address.private_service_access.name]

  # Removing the connection fails while Cloud SQL still holds it, which is the case
  # right after the instance is deleted. ABANDON lets `terraform destroy` succeed by
  # dropping the connection from the state (provider documentation); the peering is
  # removed together with the VPC.
  deletion_policy = "ABANDON"
}
