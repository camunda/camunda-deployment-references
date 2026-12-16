module "kms" {
  source = "../../../../modules/kms"

  project_id = var.project_id
  region     = local.region
  # Key ring names cannot be reused in a project, even after destroy: change the
  # suffix when you recreate the reference in the same project.
  key_ring_name = "${local.resource_prefix}-gke"
  key_name      = "${local.resource_prefix}-gke-secrets"

  labels = var.labels

  depends_on = [google_project_service.this]
}
