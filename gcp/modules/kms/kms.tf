data "google_project" "this" {
  project_id = var.project_id
}

# Key ring and key that encrypt Kubernetes Secrets in etcd (application-layer secrets
# encryption). A key ring cannot be deleted in Google Cloud: `terraform destroy`
# removes it from the state and schedules the key versions for destruction.
resource "google_kms_key_ring" "this" {
  project  = var.project_id
  name     = var.key_ring_name
  location = var.region
}

resource "google_kms_crypto_key" "gke_secrets" {
  name            = var.key_name
  key_ring        = google_kms_key_ring.this.id
  purpose         = "ENCRYPT_DECRYPT"
  rotation_period = var.rotation_period

  labels = var.labels
}

# Only the GKE service agent of the project may use the key.
resource "google_kms_crypto_key_iam_member" "gke_service_agent" {
  crypto_key_id = google_kms_crypto_key.gke_secrets.id
  role          = "roles/cloudkms.cryptoKeyEncrypterDecrypter"
  member        = "serviceAccount:service-${data.google_project.this.number}@container-engine-robot.iam.gserviceaccount.com"
}
