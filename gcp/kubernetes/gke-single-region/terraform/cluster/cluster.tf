module "gke" {
  source = "../../../../modules/gke"

  project_id   = var.project_id
  region       = local.region
  zones        = local.zones
  cluster_name = "${local.resource_prefix}-gke"

  network_id          = module.network.network_id
  subnet_id           = module.network.subnet_id
  pods_range_name     = module.network.pods_range_name
  services_range_name = module.network.services_range_name

  release_channel            = var.release_channel
  private_endpoint           = var.private_endpoint
  master_authorized_networks = var.master_authorized_networks
  kms_key_id                 = module.kms.key_id

  machine_type        = var.machine_type
  node_count_per_zone = var.node_count_per_zone

  deletion_protection = var.deletion_protection

  labels = var.labels

  # The GKE service agent must be allowed to use the key before the cluster exists.
  depends_on = [module.kms]
}
