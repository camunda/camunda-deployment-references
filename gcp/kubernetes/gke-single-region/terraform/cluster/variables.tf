variable "project_id" {
  description = "Google Cloud project to deploy into"
  type        = string
}

variable "labels" {
  description = "Labels added to every resource that supports them"
  type        = map(string)
  default = {
    environment = "testing"
    purpose     = "reference-implementation"
  }
}

variable "nodes_cidr" {
  description = "Primary range of the node subnet"
  type        = string
  default     = "10.10.0.0/20"
}

variable "pods_cidr" {
  description = "Secondary range for Pod IP addresses"
  type        = string
  default     = "10.20.0.0/14"
}

variable "services_cidr" {
  description = "Secondary range for Service IP addresses"
  type        = string
  default     = "10.24.0.0/20"
}

variable "master_authorized_networks" {
  description = "CIDR blocks allowed to reach the GKE control plane, for example your workstation or VPN. Empty: no client outside Google Cloud can reach it"
  type = list(object({
    cidr_block   = string
    display_name = string
  }))
  default = []
}

variable "private_endpoint" {
  description = "Reach the GKE control plane only through its private endpoint, from the VPC"
  type        = bool
  default     = false
}

variable "release_channel" {
  description = "GKE release channel: RAPID, REGULAR or STABLE"
  type        = string
  default     = "REGULAR"
}

variable "machine_type" {
  description = "Machine type of the nodes (docs: n1/n2-standard-4 minimum)"
  type        = string
  default     = "n2-standard-4"
}

variable "node_count_per_zone" {
  description = "Nodes in each of the three zones; the documentation asks for four nodes or more in total"
  type        = number
  default     = 2
}

variable "deletion_protection" {
  description = "Refuse to destroy the GKE cluster and the Cloud SQL instance. Set to false, apply, then destroy"
  type        = bool
  default     = true
}

variable "postgres_version" {
  description = "PostgreSQL major version of Cloud SQL"
  type        = string
  # renovate: datasource=endoflife-date depName=postgresql versioning=loose extractVersion=^(?<version>\d+)
  default = "18"
}

variable "postgres_tier" {
  description = "Machine tier of the Cloud SQL instance"
  type        = string
  default     = "db-custom-2-7680"
}

variable "postgres_disk_size_gb" {
  description = "Initial disk size of the Cloud SQL instance, in GiB"
  type        = number
  default     = 32
}

variable "dns_zone_name" {
  description = "Name of an existing Cloud DNS managed zone of the project for external-dns and cert-manager. Empty: no DNS service accounts"
  type        = string
  default     = ""
}
