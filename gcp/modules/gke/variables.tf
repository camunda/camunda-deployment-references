variable "project_id" {
  description = "Google Cloud project of the cluster"
  type        = string
}

variable "region" {
  description = "Region of the regional cluster"
  type        = string
}

variable "zones" {
  description = "Zones of the cluster and its node pool; three zones for zone redundancy"
  type        = list(string)
}

variable "cluster_name" {
  description = "Name of the GKE cluster"
  type        = string
}

variable "network_id" {
  description = "ID of the VPC"
  type        = string
}

variable "subnet_id" {
  description = "ID of the node subnet"
  type        = string
}

variable "pods_range_name" {
  description = "Secondary range of the subnet for Pods"
  type        = string
}

variable "services_range_name" {
  description = "Secondary range of the subnet for Services"
  type        = string
}

variable "release_channel" {
  description = "GKE release channel: RAPID, REGULAR or STABLE"
  type        = string
  default     = "REGULAR"
}

variable "private_endpoint" {
  description = "Reach the control plane only through its private endpoint, from the VPC"
  type        = bool
  default     = false
}

variable "master_authorized_networks" {
  description = "CIDR blocks allowed to reach the public control plane endpoint. Empty: no client outside Google Cloud"
  type = list(object({
    cidr_block   = string
    display_name = string
  }))
  default = []
}

variable "kms_key_id" {
  description = "Cloud KMS key that encrypts Kubernetes Secrets"
  type        = string
}

variable "machine_type" {
  description = "Machine type of the nodes"
  type        = string
  default     = "n2-standard-4"
}

variable "node_count_per_zone" {
  description = "Nodes in each zone of the node pool"
  type        = number
  default     = 2
}

variable "disk_size_gb" {
  description = "Boot disk size of the nodes, in GiB"
  type        = number
  default     = 100
}

variable "deletion_protection" {
  description = "Refuse to destroy the cluster from Terraform"
  type        = bool
  default     = true
}

variable "labels" {
  description = "Labels added to the cluster and its nodes"
  type        = map(string)
}
