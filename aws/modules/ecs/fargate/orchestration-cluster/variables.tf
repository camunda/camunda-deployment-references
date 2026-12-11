################################################################
#                        ECS Configs                           #
################################################################

variable "aws_region" {
  description = "The AWS region to deploy resources in"
  type        = string
}

variable "ecs_cluster_id" {
  description = "The cluster id of the ECS cluster to spawn the ECS service in"
  type        = string
}

variable "vpc_id" {
  description = "The VPC id where the ECS cluster and service are deployed"
  type        = string
}

variable "vpc_private_subnets" {
  description = "List of private subnet IDs within the VPC"
  type        = list(string)
}

variable "service_security_group_ids" {
  description = "List of security group IDs to associate with the ECS service"
  type        = list(string)
  default     = []
}

variable "efs_security_group_ids" {
  description = "List of security group IDs to associate with the EFS file system"
  type        = list(string)
  default     = []
}

variable "task_cpu" {
  description = "The amount of cpu to allocate to the ECS task"
  type        = number
  default     = 4096
}

variable "task_memory" {
  description = "The amount of memory to allocate to the ECS task"
  type        = number
  default     = 8192
}

variable "task_enable_execute_command" {
  description = "Whether to enable execute command for the ECS service"
  type        = bool
  default     = false
}

variable "task_operating_system_family" {
  description = "The operating system family to use for the ECS task"
  type        = string
  default     = "LINUX"
}

variable "task_cpu_architecture" {
  description = "The CPU architecture to use for the ECS task"
  type        = string
  default     = "X86_64"
}

variable "prefix" {
  description = "The prefix to use for naming resources"
  type        = string
}

variable "nlb_arn" {
  description = "The ARN of the Network Load Balancer to use"
  type        = string
  default     = ""
}

variable "registry_credentials_arn" {
  description = "The ARN of the Secrets Manager secret containing registry credentials"
  type        = string
  default     = ""
}

variable "extra_task_role_attachments" {
  description = "List of additional IAM policy ARNs to attach to the ECS task role"
  type        = list(string)
  default     = []
}

variable "ecs_task_execution_role_arn" {
  description = "ARN of the ECS task execution role (centrally managed)"
  type        = string
}

variable "service_force_new_deployment" {
  description = "Whether to force a new deployment of the ECS service"
  type        = bool
  default     = false
}

variable "service_health_check_grace_period_seconds" {
  description = "Seconds to ignore failing load balancer health checks on newly instantiated tasks to prevent premature shutdown"
  type        = number
  default     = 900
}

variable "container_health_check_start_period_seconds" {
  description = "Seconds ECS will ignore container health check failures during container startup (startPeriod). For dual-region deployments, Zeebe Raft quorum formation can take 5-15 minutes, so set this to at least 600."
  type        = number
  default     = 300
}

variable "cloudwatch_retention_days" {
  description = "The number of days to retain CloudWatch logs"
  type        = number
  default     = 30
}

variable "efs_throughput_mode" {
  description = "The throughput mode for the EFS file system"
  type        = string
  default     = "elastic"
}

variable "efs_provisioned_throughput_in_mibps" {
  description = "The provisioned throughput in MiB/s for the EFS file system if using provisioned mode"
  type        = number
  default     = 50
}

variable "efs_performance_mode" {
  description = "The performance mode for the EFS file system"
  type        = string
  default     = "generalPurpose"
}

variable "alb_listener_http_webapp_arn" {
  description = "The ARN of the ALB listener for the web application port HTTP(s) traffic"
  type        = string
  default     = ""
}

variable "enable_alb_http_webapp_listener_rule" {
  description = "Whether to create the ALB listener rule for the WebApp (must be a known boolean at plan time)"
  type        = bool
  default     = true
}

variable "alb_listener_http_management_arn" {
  description = "The ARN of the ALB listener for the management port HTTP(s) traffic"
  type        = string
  default     = ""
}

variable "enable_alb_http_management_listener_rule" {
  description = "Whether to create the ALB listener rule for the management port (must be a known boolean at plan time)"
  type        = bool
  default     = false
}

check "monitoring_port_9600_exposure" {
  assert {
    condition     = !var.enable_alb_http_management_listener_rule
    error_message = "enable_alb_http_9600_listener_rule is true. The management port (9600) should not be exposed without intent, as it is not secured by default. Consider using a temporary jump host, Lambda, Step Functions or a VPN connected to the VPC to access it securely."
  }
}

variable "enable_nlb_grpc_26500_listener" {
  description = "Whether to create the NLB listener on port 26500 (must be a known boolean at plan time)"
  type        = bool
  default     = true
}

variable "wait_for_steady_state" {
  description = "Whether to wait for the ECS service to reach a steady state after deployment"
  type        = bool
  default     = true
}

variable "service_timeouts" {
  description = "Timeout configuration for ECS service operations"
  type = object({
    create = optional(string, "30m")
    update = optional(string, "30m")
    delete = optional(string, "20m")
  })
  default = {
    create = "30m"
    update = "30m"
    delete = "20m"
  }
}

################################################################
#                      Camunda Configs                         #
################################################################

variable "image" {
  description = "The container image to use for the Camunda orchestration cluster"
  type        = string
  # TODO: [release-duty] before the release, update the below versions to the stable release!
  # TODO: [release-duty] adjust renovate comment to bump the minor version to the new stable release
  # renovate: datasource=docker depName=camunda/camunda versioning=regex:^8\.10\.(?<patch>\d+)(-alpha(?<prerelease>[1-9]|[1-4][0-9]|50))?$
  default = "camunda/camunda:8.10.13"
}

variable "environment_variables" {
  description = "List of environment variable name-value pairs to set in the ECS task"
  type = list(object({
    name  = string
    value = string
  }))
  default = []
}

variable "secrets" {
  description = "List of ECS task secrets to expose to the container (rendered as container definition 'secrets'). Each item must be { name = string, valueFrom = string } where valueFrom is typically a Secrets Manager secret ARN."
  type = list(object({
    name      = string
    valueFrom = string
  }))
  default = []
}

variable "init_container_enabled" {
  description = "Whether to add an init container that must complete successfully before the main container starts."
  type        = bool
  default     = false
}

variable "init_container_name" {
  description = "Name of the init container (referenced by dependsOn)."
  type        = string
  default     = "init"
}

variable "init_container_image" {
  description = "Container image for the init container."
  type        = string
  default     = ""
}

variable "init_container_command" {
  description = "Command for the init container (Docker CMD). If empty, uses the image default."
  type        = list(string)
  default     = []
}

variable "init_container_environment_variables" {
  description = "Environment variables for the init container."
  type = list(object({
    name  = string
    value = string
  }))
  default = []
}

variable "init_container_secrets" {
  description = "ECS task secrets for the init container (rendered as container definition 'secrets')."
  type = list(object({
    name      = string
    valueFrom = string
  }))
  default = []
}

################################################################
#                 Restore Init Container                       #
################################################################

variable "restore_enabled" {
  description = "Whether to enable the restore init container that runs before the main container. When true, the restore container will run with the restore command."
  type        = bool
  default     = false
}

variable "restore_backup_id" {
  description = "The backup ID to restore from. When non-empty and restore_enabled is true, the restore command will include the --backupId flag."
  type        = string
  default     = ""

  validation {
    condition     = can(regex("^[a-zA-Z0-9,_-]*$", var.restore_backup_id))
    error_message = "restore_backup_id must only contain alphanumeric characters, commas, hyphens, and underscores."
  }
}

variable "restore_container_image" {
  description = "Container image for the restore init container. Required when restore_enabled is true."
  type        = string
  # TODO: [release-duty] before the release, update the below versions to the stable release!
  # TODO: [release-duty] adjust renovate comment to bump the minor version to the new stable release
  # renovate: datasource=docker depName=camunda/camunda versioning=regex:^8\.10\.(?<patch>\d+)(-alpha(?<prerelease>[1-9]|[1-4][0-9]|50))?$
  default = "camunda/camunda:8.10.13"
}

variable "restore_container_entrypoint" {
  description = "Entrypoint for the restore init container (Docker ENTRYPOINT). The RESTORE_ARGS environment variable is computed automatically based on restore_backup_id."
  type        = list(string)
  default = [
    "bash",
    "-c",
    "/usr/local/camunda/bin/restore $RESTORE_ARGS"
  ]
}

variable "restore_container_secrets" {
  description = "ECS task secrets for the restore init container (rendered as container definition 'secrets')."
  type = list(object({
    name      = string
    valueFrom = string
  }))
  default = []
}

variable "task_desired_count" {
  description = "The desired count of ECS tasks to run in the ECS service - directly impacts the Zeebe cluster size"
  type        = number
  default     = 3
}

################################################################
#                 Dual-Region Configs                          #
################################################################

variable "cluster_size" {
  description = "Total Zeebe cluster size across all regions. Defaults to task_desired_count for single-region."
  type        = number
  default     = 0 # 0 means use task_desired_count
}

variable "replication_factor" {
  description = "Zeebe replication factor. Must be 4 for dual-region."
  type        = number
  default     = 0 # 0 means do not set (use Camunda default)
}

variable "partition_count" {
  description = "Zeebe partition count. Must equal cluster_size for dual-region."
  type        = number
  default     = 0 # 0 means do not set (use Camunda default)
}

variable "initial_contact_points" {
  description = "Override for CAMUNDA_CLUSTER_INITIALCONTACTPOINTS. If set, replaces the default Service Connect-based value."
  type        = string
  default     = ""
}

variable "internal_nlb_arn" {
  description = "ARN of the internal NLB for cross-region Raft traffic on port 26502. If set, registers a target group."
  type        = string
  default     = ""
}

variable "enable_internal_nlb_raft_listener" {
  description = "Whether to create the internal NLB listener and target group for cross-region Raft on port 26502 (must be a known boolean at plan time)"
  type        = bool
  default     = false
}

variable "region_id" {
  description = "Multi-region region ID (0 or 1). If >= 0, sets CAMUNDA_MULTIREGION_REGIONID."
  type        = number
  default     = -1 # -1 means do not set
}

variable "s3_force_destroy" {
  description = "Whether to force destroy the S3 bucket even if it contains objects. Set to true for dev/test environments."
  type        = bool
  default     = false
}

variable "service_circuit_breaker_enabled" {
  description = "Whether to enable the ECS deployment circuit breaker. Disable for initial deployments of Zeebe-based clusters where cross-region Raft formation causes transient task failures that would prematurely trigger the breaker before the cluster self-heals."
  type        = bool
  default     = true
}

variable "lease_bucket_name" {
  description = "Existing S3 bucket for the node ID leases. When empty, the module creates a bucket and its KMS key. Use one bucket per zone: never share it with another zone or cluster."
  type        = string
  default     = ""
}

variable "lease_access_policy_arn" {
  description = "ARN of the IAM policy granting access to lease_bucket_name and its KMS key. Required when lease_bucket_name is set."
  type        = string
  default     = ""

  validation {
    condition     = var.lease_bucket_name == "" || var.lease_access_policy_arn != ""
    error_message = "lease_access_policy_arn is required when lease_bucket_name is set."
  }
}

################################################################
#                       Zone-aware brokers                     #
################################################################

variable "zone" {
  description = "Zone of the brokers of this module (CAMUNDA_CLUSTER_ZONE). Empty keeps numbered brokers. Must be listed in zones. 63 characters at most, alphanumerics and hyphens, starting with an alphanumeric."
  type        = string
  default     = ""

  validation {
    condition     = var.zone == "" || can(regex("^[A-Za-z0-9][A-Za-z0-9-]{0,62}$", var.zone))
    error_message = "zone must be at most 63 characters of [A-Za-z0-9-], starting with an alphanumeric."
  }
}

variable "zones" {
  description = "Complete zone list of the cluster (identical for every zone): CAMUNDA_CLUSTER_PARTITIONING_ZONEAWARE_ZONES_<i>_*. Only list zones whose brokers run. Empty disables zone-aware partitioning."
  type = list(object({
    name               = string
    number_of_brokers  = number
    number_of_replicas = number
    priority           = number
  }))
  default = []

  validation {
    condition     = length(var.zones) == 0 || var.zone != ""
    error_message = "zone must be set when zones is set."
  }

  validation {
    condition     = var.zone == "" || contains([for z in var.zones : z.name], var.zone)
    error_message = "zone must be one of the names in zones."
  }
}
