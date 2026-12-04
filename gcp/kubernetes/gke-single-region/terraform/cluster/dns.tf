# Optional: Google service accounts for external-dns and the cert-manager DNS01
# solver, bound through Workload Identity to their Kubernetes service accounts.
# Created only when `dns_zone_name` names an existing Cloud DNS managed zone of the project.

locals {
  dns_enabled = var.dns_zone_name != ""
  dns_service_accounts = local.dns_enabled ? {
    external-dns = { account_id = "${local.resource_prefix}-external-dns", ksa = "external-dns/external-dns" }
    cert-manager = { account_id = "${local.resource_prefix}-cert-manager", ksa = "cert-manager/cert-manager" }
  } : {}
}

data "google_dns_managed_zone" "this" {
  count = local.dns_enabled ? 1 : 0

  project = var.project_id
  name    = var.dns_zone_name
}

resource "google_service_account" "dns" {
  for_each = local.dns_service_accounts

  project      = var.project_id
  account_id   = each.value.account_id
  display_name = "${each.key} of ${local.resource_prefix}-gke"

  depends_on = [google_project_service.this]
}

# Write access to the one zone only.
resource "google_dns_managed_zone_iam_member" "dns" {
  for_each = local.dns_service_accounts

  project      = var.project_id
  managed_zone = data.google_dns_managed_zone.this[0].name
  role         = "roles/dns.admin"
  member       = "serviceAccount:${google_service_account.dns[each.key].email}"
}

# external-dns lists the managed zones of the project to find the one that matches,
# which zone-level IAM does not grant: read-only access to the project's zones.
resource "google_project_iam_member" "external_dns_reader" {
  count = local.dns_enabled ? 1 : 0

  project = var.project_id
  role    = "roles/dns.reader"
  member  = "serviceAccount:${google_service_account.dns["external-dns"].email}"
}

resource "google_service_account_iam_member" "dns_workload_identity" {
  for_each = local.dns_service_accounts

  service_account_id = google_service_account.dns[each.key].name
  role               = "roles/iam.workloadIdentityUser"
  member             = "serviceAccount:${module.gke.workload_pool}[${each.value.ksa}]"
}
