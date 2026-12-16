module "network" {
  source = "../../../../modules/network"

  project_id  = var.project_id
  region      = local.region
  name_prefix = local.resource_prefix

  nodes_cidr    = var.nodes_cidr
  pods_cidr     = var.pods_cidr
  services_cidr = var.services_cidr

  depends_on = [google_project_service.this]
}
