terraform {
  required_version = ">= 1.7.0"

  # Partial configuration: pass the bucket at init time, for example
  # terraform init -backend-config="bucket=<your-state-bucket>" -backend-config="prefix=camunda/gke"
  backend "gcs" {}
}
