variable "prefix" {
  type        = string
  description = "Name prefix of the resources"
}

################################################################
#                  Inputs from the network stage               #
################################################################

variable "vpc_id" {
  type        = string
  description = "Network stage output: ID of the VPC"
}

variable "private_subnet_ids" {
  type        = list(string)
  description = "Network stage output: private subnet IDs"
}

################################################################
#                  Inputs from the compute stage               #
################################################################

variable "ecs_cluster_id" {
  type        = string
  description = "Compute stage output: ID of the ECS cluster"
}

variable "task_execution_role_arn" {
  type        = string
  description = "Compute stage output: ARN of the task execution role"
}

variable "task_execution_role_name" {
  type        = string
  description = "Compute stage output: name of the task execution role, to attach the secret read policy of this stage"
}

variable "secrets_kms_key_arn" {
  type        = string
  description = "Compute stage output: KMS key that encrypts the secrets"
}

variable "registry_credentials_arn" {
  type        = string
  default     = ""
  description = "Compute stage output: registry credentials secret, empty for public images"
}

variable "camunda_ports_security_group_id" {
  type        = string
  description = "Compute stage output: security group that opens the ports inside the VPC"
}

variable "egress_security_group_id" {
  type        = string
  description = "Compute stage output: security group that allows outbound HTTP and HTTPS"
}

variable "service_connect_namespace_arn" {
  type        = string
  description = "Compute stage output: Service Connect namespace shared by the management plane components"
}

variable "log_group_name" {
  type        = string
  description = "Compute stage output components_log_group_name"
}

################################################################
#                 Inputs from the exposure stage               #
################################################################

variable "alb_listener_http_webapp_arn" {
  type        = string
  description = "Exposure stage output: listener Management Identity attaches its rule to"
}

variable "public_base_url" {
  type        = string
  description = "Exposure stage output: browser-facing base URL"
}

################################################################
#                 Inputs from the storage stage                #
################################################################

variable "database" {
  type = object({
    database_name      = string
    username           = string
    jdbc_url           = string
    connect_policy_arn = string
  })
  description = "Storage stage output databases[\"management_identity\"], declared with auth = iam"

  validation {
    condition     = var.database.connect_policy_arn != ""
    error_message = "Management Identity connects with an IAM token: declare its database with auth = iam in the storage stage."
  }
}

variable "db_seed_done" {
  type        = string
  default     = ""
  description = "Storage stage output: changes once the database exists. Only used to order the deployment."
}

################################################################
#               Input from the OIDC provider stage             #
################################################################

variable "oidc" {
  type = object({
    issuer_uri         = string
    issuer_backend_uri = string
    username_claim     = string
    admin_claim        = string
    identity = object({
      client_id         = string
      client_secret_arn = string
      audience          = string
    })
    hub = object({
      client_id         = string
      audience_internal = string
      audience_public   = string
    })
  })
  description = "OIDC provider stage output management. It can also describe an OIDC provider that you run yourself, as long as it has the client that identity names and the audiences."
}

################################################################
#                       Configuration                          #
################################################################

variable "context_path" {
  type        = string
  default     = "/identity"
  description = "Context path Management Identity is served under on the load balancer"
}

variable "image" {
  type = string
  # No 8.11 image of Management Identity is published yet: this is the newest patched 8.10.
  # TODO: [release-duty] move to the minor that the supported environments page pairs with Camunda Hub.
  # renovate: datasource=docker depName=camunda/identity versioning=regex:^8\.10\.(?<patch>\d+)$
  default     = "camunda/identity:8.10.7"
  description = "Image of Management Identity"
}

variable "enable_hub_authorization" {
  type        = bool
  default     = false
  description = "Declare the roles Camunda Hub needs (Web Modeler, Web Modeler Admin) and grant them to the administrator. Turn it on when Camunda Hub uses this Management Identity: without it Hub signs in, but every authorization check is denied."
}
