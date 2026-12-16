variable "prefix" {
  type        = string
  description = "Name prefix of the services and secrets"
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
  description = "Compute stage output: security group that opens the Camunda ports inside the VPC"
}

variable "egress_security_group_id" {
  type        = string
  description = "Compute stage output: security group that allows outbound HTTP and HTTPS"
}

variable "efs_security_group_id" {
  type        = string
  description = "Compute stage output: security group of the EFS file systems"
}

################################################################
#                Inputs from the object storage stage          #
################################################################

variable "backup_bucket_name" {
  type        = string
  default     = null
  description = "Object storage stage output: backup bucket. null runs the cluster without a backup store (create_backup_bucket = false in the object storage stage)."
}

variable "backup_access_policy_arn" {
  type        = string
  default     = null
  description = "Object storage stage output: policy granting access to the backup bucket. Set together with backup_bucket_name."

  validation {
    condition     = (var.backup_access_policy_arn == null) == (var.backup_bucket_name == null)
    error_message = "backup_bucket_name and backup_access_policy_arn are set together: both, or neither for a cluster without backups."
  }
}

variable "lease_bucket" {
  type = object({
    bucket_name       = string
    access_policy_arn = string
  })
  description = "Object storage stage output lease_buckets[<zone>]: the node ID lease bucket of this zone. One bucket per zone, never shared."
}

################################################################
#                 Inputs from the storage stage                #
################################################################

variable "secondary_storage" {
  type = object({
    type                   = string
    host                   = string
    port                   = number
    database_name          = string
    jdbc_url               = string
    jdbc_driver_class_name = string
    iam_auth_enabled       = bool
  })
  description = "Storage stage output: connection settings of the secondary storage"

  validation {
    condition     = var.secondary_storage.type == "rdbms" && var.secondary_storage.iam_auth_enabled
    error_message = "This stage supports RDBMS secondary storage with IAM authentication."
  }
}

variable "rds_db_connect_policy_arn" {
  type        = string
  description = "Storage stage output rds_db_connect_policy_arns[\"camunda\"]: lets the task role connect as the camunda database user"
}

variable "db_seed_done" {
  type        = string
  default     = ""
  description = "Storage stage output: changes once the database users exist. Only used to order the deployment."
}

################################################################
#                Inputs from the exposure stage                #
################################################################

variable "alb_listener_http_webapp_arn" {
  type        = string
  description = "Exposure stage output: listener the web app rules attach to"
}

variable "alb_listener_http_management_arn" {
  type        = string
  description = "Exposure stage output: listener for the management endpoint"
}

variable "nlb_grpc_arn" {
  type        = string
  description = "Exposure stage output: network load balancer for gRPC"
}

variable "enable_management_endpoint" {
  type        = bool
  default     = false
  description = "Publish the management endpoint (9600) on the load balancer. It is unauthenticated: leave it off and reach it through a jump host or a VPN."
}

################################################################
#                Inputs from the identity stage                #
################################################################

variable "oidc" {
  type = object({
    issuer_uri      = string
    token_uri       = string
    audience        = string
    redirect_uri    = string
    username_claim  = string
    client_id_claim = string
    admin_claim     = string
    orchestration = object({
      client_id         = string
      client_secret_arn = string
    })
    connectors = object({
      client_id         = string
      client_secret_arn = string
      token_scope       = string
    })
  })
  default     = null
  description = "Identity stage output oidc. null selects basic authentication with built-in users."
}

################################################################
#                   Camunda configuration                      #
################################################################

variable "zone" {
  type        = string
  default     = "zone-a"
  description = "Zone of this deployment. The brokers are named <zone>_<index>. Growing to a second region later adds a zone: it does not rename these brokers."
}

variable "zones" {
  type = list(object({
    name               = string
    number_of_brokers  = number
    number_of_replicas = number
    priority           = number
  }))
  default = [
    { name = "zone-a", number_of_brokers = 3, number_of_replicas = 3, priority = 1000 },
  ]
  description = "Every zone of the cluster. List only zones whose brokers run. The replication factor is the sum of number_of_replicas."
}

variable "orchestration_cluster_image" {
  type = string
  # TODO: [release-duty] before the release, update the below versions to the stable release!
  # TODO: [release-duty] remove the alpha suffix from the regex for stable versions
  # renovate: datasource=docker depName=camunda/camunda versioning=regex:^8\.11\.(?<patch>\d+)(-alpha(?<prerelease>\d+))?$
  default     = "camunda/camunda:8.11.0-alpha2"
  description = "Image of the Orchestration Cluster (brokers, gateway, web apps). The default is a pre-release of the next minor: pin a released version for anything but a trial. Its version also selects the cluster API that Camunda Hub uses, see camunda_version."
}

variable "connectors_image" {
  type = string
  # TODO: [release-duty] before the release, update the below versions to the stable release!
  # TODO: [release-duty] remove the alpha suffix from the regex for stable versions
  # renovate: datasource=docker depName=camunda/connectors-bundle versioning=regex:^8\.11\.(?<patch>\d+)(-alpha(?<prerelease>\d+))?$
  default     = "camunda/connectors-bundle:8.11.0-alpha2"
  description = "Image of the Connectors. Keep it on the minor of the Orchestration Cluster."
}

variable "camunda_version" {
  type        = string
  default     = null
  description = "Version that Camunda Hub is told this cluster runs (x.y.z). From 8.8 on it selects the REST and gRPC cluster API. null derives it from the tag of orchestration_cluster_image; set it when the image is pinned by digest only."

  validation {
    condition     = var.camunda_version == null || can(regex("^[0-9]+\\.[0-9]+\\.[0-9]+$", var.camunda_version))
    error_message = "camunda_version must be x.y.z, for example 8.11.0."
  }
}

variable "partition_count" {
  type        = number
  default     = 3
  description = "Number of partitions. It does not change when a zone is added."
}

################################################################
#            Growing into more than one region                 #
################################################################

variable "initial_contact_points" {
  type        = string
  default     = ""
  description = "Initial contact points of the cluster (host:26502, comma separated). Empty keeps the local Service Connect name. A second region lists its own name and the first region's raft_nlb_dns_name here."
}

variable "raft_nlb_arn" {
  type        = string
  default     = ""
  description = "Exposure stage output nlb_raft_arn: internal load balancer on which the brokers of other regions reach this one. Required when enable_raft_listener = true."
}

variable "enable_raft_listener" {
  type        = bool
  default     = false
  description = "Register the brokers on raft_nlb_arn (port 26502). A plain flag, not derived from the ARN, because Terraform must know it at plan time."
}

variable "cross_region_membership" {
  type        = bool
  default     = false
  description = "Relax the membership probe and failure timeouts for the latency between regions (the defaults are too tight for a cross-region link)."
}

variable "rdbms_async_replication_monitoring" {
  type        = bool
  default     = false
  description = "Hold the Zeebe log until the secondary storage confirms replication to its replica region. Turn it on when the database is an Aurora Global Database."
}

variable "admin_user_password" {
  type        = string
  default     = ""
  sensitive   = true
  description = "Password of the admin user in basic authentication mode. Empty generates one. A second region must receive the first region's: the user exists in the cluster, not in each region."
}

variable "connectors_user_password" {
  type        = string
  default     = ""
  sensitive   = true
  description = "Password of the connectors user in basic authentication mode. Empty generates one. A second region must receive the first region's: the user exists in the cluster, not in each region."
}
