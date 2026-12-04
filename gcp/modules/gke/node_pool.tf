resource "google_container_node_pool" "camunda" {
  project  = var.project_id
  name     = "camunda"
  cluster  = google_container_cluster.this.id
  location = var.region

  # Per zone: a regional pool creates this many nodes in each zone of the cluster.
  node_count = var.node_count_per_zone

  management {
    auto_repair  = true
    auto_upgrade = true
  }

  node_config {
    machine_type    = var.machine_type
    disk_type       = "pd-ssd"
    disk_size_gb    = var.disk_size_gb
    image_type      = "COS_CONTAINERD"
    service_account = google_service_account.nodes.email
    # Access is limited by the IAM roles of the node service account.
    oauth_scopes = ["https://www.googleapis.com/auth/cloud-platform"]

    workload_metadata_config {
      mode = "GKE_METADATA"
    }

    shielded_instance_config {
      enable_secure_boot          = true
      enable_integrity_monitoring = true
    }

    metadata = {
      disable-legacy-endpoints = "true"
    }

    resource_labels = var.labels
  }

  depends_on = [google_project_iam_member.nodes]
}
