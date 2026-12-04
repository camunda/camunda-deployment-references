variable "project_id" {
  description = "Google Cloud project of the key ring"
  type        = string
}

variable "region" {
  description = "Location of the key ring; must be the region of the GKE cluster"
  type        = string
}

variable "key_ring_name" {
  description = "Name of the key ring. Key ring names cannot be reused in a project once created"
  type        = string
}

variable "key_name" {
  description = "Name of the key that encrypts Kubernetes Secrets"
  type        = string
}

variable "rotation_period" {
  description = "Automatic rotation period of the key, in seconds with an `s` suffix"
  type        = string
  default     = "7776000s" # 90 days
}

variable "labels" {
  description = "Labels added to the key"
  type        = map(string)
  default     = {}
}
