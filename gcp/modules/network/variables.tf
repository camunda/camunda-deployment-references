variable "project_id" {
  description = "Google Cloud project that holds the network"
  type        = string
}

variable "region" {
  description = "Region of the subnet, the router and Cloud NAT"
  type        = string
}

variable "name_prefix" {
  description = "Prefix of every resource name"
  type        = string
}

variable "nodes_cidr" {
  description = "Primary range of the node subnet"
  type        = string
  default     = "10.10.0.0/20"
}

variable "pods_cidr" {
  description = "Secondary range of the node subnet used for Pod IP addresses"
  type        = string
  default     = "10.20.0.0/14"
}

variable "services_cidr" {
  description = "Secondary range of the node subnet used for Service IP addresses"
  type        = string
  default     = "10.24.0.0/20"
}

variable "private_service_access_prefix_length" {
  description = "Prefix length of the range reserved for Private Service Access (Cloud SQL private IP)"
  type        = number
  default     = 20
}
