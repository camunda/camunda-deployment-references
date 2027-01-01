variable "resource_group_name" {
  description = "Name of the Azure resource group"
  type        = string
}

variable "location" {
  description = "Region where resources will be deployed"
  type        = string
}

variable "resource_prefix" {
  description = "Prefix for resource names"
  type        = string
  default     = "camunda"
}

variable "nsg_name" {
  description = "Name of the Network Security Group"
  type        = string
  default     = "camunda-aks-nsg"
}

variable "vnet_address_space" {
  description = "Address space for the virtual network"
  type        = list(string)
  default     = ["10.1.0.0/16"]
}

variable "aks_subnet_address_prefix" {
  description = "Address prefix for the AKS subnet"
  type        = list(string)
  default     = ["10.1.0.0/24"]
}

variable "db_subnet_address_prefix" {
  description = "Address prefix for the database subnet"
  type        = list(string)
  default     = ["10.1.1.0/24"]
}

variable "api_server_authorized_ranges" {
  description = "DEPRECATED: unused. Set api_server_authorized_ranges on the aks module instead."
  type        = string
  default     = "*"
}

variable "https_source_address_prefixes" {
  description = "Source address prefixes for HTTPS to the AKS subnet; [\"*\"] allows all."
  type        = list(string)
  default     = ["*"]

  validation {
    condition     = length(var.https_source_address_prefixes) > 0 && (!contains(var.https_source_address_prefixes, "*") || length(var.https_source_address_prefixes) == 1)
    error_message = "Provide at least one source prefix; '*' cannot be combined with other prefixes."
  }
}

variable "tags" {
  description = "A map of tags to add to all resources"
  type        = map(string)
  default     = {}
}

variable "pe_subnet_address_prefix" {
  description = "Address prefix for the private endpoint subnet"
  type        = list(string)
  default     = ["10.1.2.0/24"]
}
