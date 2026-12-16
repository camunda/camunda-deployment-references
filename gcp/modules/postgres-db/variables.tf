variable "project_id" {
  description = "Google Cloud project of the instance"
  type        = string
}

variable "region" {
  description = "Region of the instance"
  type        = string
}

variable "instance_name" {
  description = "Name of the Cloud SQL instance. Names cannot be reused for about a week after deletion"
  type        = string
}

variable "postgres_version" {
  description = "PostgreSQL major version"
  type        = string
}

variable "tier" {
  description = "Machine tier of the instance"
  type        = string
  default     = "db-custom-2-7680"
}

variable "disk_size_gb" {
  description = "Initial disk size in GiB; the disk grows automatically"
  type        = number
  default     = 32
}

variable "network_id" {
  description = "ID of the VPC the private IP is allocated in"
  type        = string
}

variable "admin_username" {
  description = "Name of the admin user"
  type        = string
}

variable "admin_password" {
  description = "Password of the admin user"
  type        = string
  sensitive   = true
}

variable "backup_start_time" {
  description = "Start of the daily backup window, HH:MM in UTC"
  type        = string
  default     = "02:00"
}

variable "backup_retention_count" {
  description = "Number of daily backups kept"
  type        = number
  default     = 7
}

variable "transaction_log_retention_days" {
  description = "Days of transaction logs kept for point-in-time recovery"
  type        = number
  default     = 7
}

variable "deletion_protection" {
  description = "Refuse to delete the instance, from Terraform and from the API"
  type        = bool
  default     = true
}

variable "labels" {
  description = "Labels added to the instance"
  type        = map(string)
  default     = {}
}
