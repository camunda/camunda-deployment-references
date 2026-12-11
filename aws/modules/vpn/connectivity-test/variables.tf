variable "region" {
  type        = string
  default     = "eu-west-3"
  description = "CI region to create the test in"

  validation {
    condition     = contains(["eu-west-2", "eu-west-3"], var.region)
    error_message = "Only the CI regions eu-west-2 and eu-west-3 are allowed."
  }
}

variable "session" {
  type        = string
  description = "Unique id of this test run, used in names and the session tag (e.g. gh-<run_id>-<attempt>)"

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{2,30}$", var.session))
    error_message = "session: 3 to 31 characters, lowercase letters, digits and dashes."
  }
}

variable "owner" {
  type        = string
  default     = "marcel-dias"
  description = "Value of the owner tag"
}

variable "probe_token" {
  type        = string
  sensitive   = true
  description = "Random value the private endpoint returns, so the client knows it reached this run's instance"

  validation {
    condition     = can(regex("^[a-f0-9]{32,64}$", var.probe_token))
    error_message = "probe_token: 32 to 64 lowercase hex characters."
  }
}

variable "vpn_allowed_cidr_blocks" {
  type        = list(string)
  description = "Source CIDRs written to the ingress rule of the VPN endpoint security group (the runner's egress IP)"

  validation {
    condition     = length(var.vpn_allowed_cidr_blocks) > 0 && alltrue([for c in var.vpn_allowed_cidr_blocks : can(cidrhost(c, 0)) && c != "0.0.0.0/0"])
    error_message = "vpn_allowed_cidr_blocks: at least one valid CIDR, never 0.0.0.0/0."
  }
}

variable "vpc_cidr" {
  type        = string
  default     = "10.231.0.0/24"
  description = "CIDR of the temporary VPC (must not overlap the runner's networks)"
}

variable "vpn_client_cidr" {
  type        = string
  default     = "10.232.0.0/22"
  description = "Addresses given to VPN clients (private range, /22 at least, outside vpc_cidr)"
}

variable "instance_type" {
  type        = string
  default     = "t4g.nano"
  description = "Type of the private test instance (arm64)"
}

variable "instance_lifetime_minutes" {
  type        = number
  default     = 120
  description = "The instance shuts itself down (and terminates) after this many minutes, whatever happens to the run"

  validation {
    condition     = var.instance_lifetime_minutes >= 15 && var.instance_lifetime_minutes <= 360
    error_message = "instance_lifetime_minutes: 15 to 360."
  }
}

variable "certificate_validity_hours" {
  type        = number
  default     = 4
  description = "Validity of the CA, server and client certificates generated for this run"
}
