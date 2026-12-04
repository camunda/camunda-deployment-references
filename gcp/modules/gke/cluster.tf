resource "google_container_cluster" "this" {
  project  = var.project_id
  name     = var.cluster_name
  location = var.region
  # Regional cluster: control plane and nodes spread over the zones of the region.
  node_locations = var.zones

  # Set to true before you rely on the cluster: Terraform then refuses to destroy it.
  # The reference keeps it configurable so that `terraform destroy` works when you
  # try it out; see the README.
  deletion_protection = var.deletion_protection

  # The default node pool is replaced by the managed pool in node_pool.tf.
  # remove_default_node_pool is deprecated in provider 8.x in favour of creating the
  # cluster without a default pool, which needs GKE 1.36.4-gke.1469000 or later. It is
  # kept so that the cluster can be created on every version of the release channel.
  remove_default_node_pool = true
  initial_node_count       = 1

  # Settings of the transient default pool: it runs with the dedicated node service
  # account rather than the Compute Engine default one (Editor on the project) for the
  # few minutes before it is removed. Ignored afterwards: the pool no longer exists.
  node_config {
    service_account = google_service_account.nodes.email
    oauth_scopes    = ["https://www.googleapis.com/auth/cloud-platform"]

    workload_metadata_config {
      mode = "GKE_METADATA"
    }

    shielded_instance_config {
      enable_secure_boot          = true
      enable_integrity_monitoring = true
    }
  }

  lifecycle {
    ignore_changes = [node_config]
  }

  network    = var.network_id
  subnetwork = var.subnet_id

  ip_allocation_policy {
    cluster_secondary_range_name  = var.pods_range_name
    services_secondary_range_name = var.services_range_name
  }

  release_channel {
    channel = var.release_channel
  }

  # Dataplane V2 (eBPF): enforces Kubernetes NetworkPolicy.
  datapath_provider = "ADVANCED_DATAPATH"

  private_cluster_config {
    # Nodes have private IP addresses only; egress goes through Cloud NAT.
    enable_private_nodes = true
    # The control plane keeps a public endpoint, restricted below to
    # `master_authorized_networks`. Set to true to reach it only from the VPC.
    enable_private_endpoint = var.private_endpoint
  }

  # Enabled even with an empty list: with no CIDR, the public endpoint accepts no
  # client outside Google Cloud. Add the CIDR of your workstation, VPN or CI runners.
  master_authorized_networks_config {
    gcp_public_cidrs_access_enabled = false

    dynamic "cidr_blocks" {
      for_each = var.master_authorized_networks
      content {
        cidr_block   = cidr_blocks.value.cidr_block
        display_name = cidr_blocks.value.display_name
      }
    }
  }

  workload_identity_config {
    workload_pool = "${var.project_id}.svc.id.goog"
  }

  # Application-layer encryption of Kubernetes Secrets with a Cloud KMS key.
  database_encryption {
    state    = "ENCRYPTED"
    key_name = var.kms_key_id
  }

  enable_shielded_nodes = true
  enable_legacy_abac    = false

  # Anonymous requests reach the health check endpoints only, and no RoleBinding may
  # grant anything to system:anonymous, system:unauthenticated or system:authenticated.
  anonymous_authentication_config {
    mode = "LIMITED"
  }

  rbac_binding_config {
    enable_insecure_binding_system_unauthenticated = false
    enable_insecure_binding_system_authenticated   = false
  }

  # Services may not claim arbitrary external IPs (CVE-2020-8554).
  service_external_ips_config {
    enabled = false
  }

  master_auth {
    client_certificate_config {
      issue_client_certificate = false
    }
  }

  logging_config {
    enable_components = ["SYSTEM_COMPONENTS", "WORKLOADS"]
  }

  monitoring_config {
    enable_components = ["SYSTEM_COMPONENTS"]
    managed_prometheus {
      enabled = true
    }
  }

  resource_labels = var.labels

  depends_on = [google_project_iam_member.nodes]
}
