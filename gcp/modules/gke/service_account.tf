# Dedicated node service account with the minimal role GKE documents for nodes
# (logging, monitoring), instead of the Compute Engine default service account
# (Editor on the project). The reference pulls public images only; add
# roles/artifactregistry.reader when the nodes pull from a private Artifact Registry.
resource "google_service_account" "nodes" {
  project      = var.project_id
  account_id   = "${var.cluster_name}-nodes"
  display_name = "GKE nodes of ${var.cluster_name}"
}

resource "google_project_iam_member" "nodes" {
  for_each = toset([
    "roles/container.defaultNodeServiceAccount",
  ])

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.nodes.email}"
}
