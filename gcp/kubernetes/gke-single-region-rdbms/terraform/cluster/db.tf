# DB locals
locals {
  db_admin_username = "c8admin" # Cloud SQL admin user; creates the component databases and users (setup-postgres-create-db Job)
  db_admin_password = random_password.db_admin.result

  camunda_database_identity   = "camunda_identity"   # Name of your camunda database for Identity
  camunda_database_webmodeler = "camunda_webmodeler" # Name of your camunda database for WebModeler

  # RDBMS secondary storage: database of the Orchestration Cluster (Operate, Tasklist)
  camunda_database_orchestration = "camunda_orchestration"

  # Connection configuration
  camunda_identity_db_username      = "identity_db"      # Username for connection to the Identity DB
  camunda_webmodeler_db_username    = "webmodeler_db"    # Username for connection to the WebModeler DB
  camunda_orchestration_db_username = "orchestration_db" # Username for connection to the orchestration DB

  camunda_identity_db_password      = random_password.identity_db.result
  camunda_webmodeler_db_password    = random_password.webmodeler_db.result
  camunda_orchestration_db_password = random_password.orchestration_db.result
}

# Generate random passwords for database credentials
# To retrieve them after apply, source procedure/vars-create-db.sh from this directory.
resource "random_password" "db_admin" {
  length           = 24
  special          = true
  override_special = "!#%&*()-_=+[]{}:?"
  min_upper        = 1
  min_lower        = 1
  min_numeric      = 1
  min_special      = 1
}

resource "random_password" "identity_db" {
  length           = 24
  special          = true
  override_special = "!#%&*()-_=+[]{}:?"
  min_upper        = 1
  min_lower        = 1
  min_numeric      = 1
  min_special      = 1
}

resource "random_password" "webmodeler_db" {
  length           = 24
  special          = true
  override_special = "!#%&*()-_=+[]{}:?"
  min_upper        = 1
  min_lower        = 1
  min_numeric      = 1
  min_special      = 1
}

resource "random_password" "orchestration_db" {
  length           = 24
  special          = true
  override_special = "!#%&*()-_=+[]{}:?"
  min_upper        = 1
  min_lower        = 1
  min_numeric      = 1
  min_special      = 1
}

# Cloud SQL for PostgreSQL, private IP only
module "postgres_db" {
  source = "../../../../modules/postgres-db"

  project_id    = var.project_id
  region        = local.region
  instance_name = "${local.resource_prefix}-pg"

  postgres_version = var.postgres_version
  tier             = var.postgres_tier
  disk_size_gb     = var.postgres_disk_size_gb

  network_id     = module.network.network_id
  admin_username = local.db_admin_username
  admin_password = local.db_admin_password

  deletion_protection = var.deletion_protection

  labels = var.labels

  # The private IP needs the Private Service Access connection of the network.
  depends_on = [module.network]
}

# DB outputs, read all at once by procedure/vars-create-db.sh
output "postgres_private_ip" {
  description = "Private IP address of the Cloud SQL instance"
  value       = module.postgres_db.private_ip_address
}

output "postgres_instance_name" {
  description = "Name of the Cloud SQL instance"
  value       = module.postgres_db.instance_name
}

output "postgres_version" {
  description = "PostgreSQL major version"
  value       = var.postgres_version
}

output "postgres_admin_username" {
  description = "PostgreSQL admin user"
  value       = local.db_admin_username
}

output "postgres_admin_password" {
  description = "PostgreSQL admin password"
  value       = local.db_admin_password
  sensitive   = true
}

output "camunda_database_identity" {
  value = local.camunda_database_identity
}

output "camunda_identity_db_username" {
  value = local.camunda_identity_db_username
}

output "camunda_identity_db_password" {
  value     = local.camunda_identity_db_password
  sensitive = true
}

output "camunda_database_webmodeler" {
  value = local.camunda_database_webmodeler
}

output "camunda_webmodeler_db_username" {
  value = local.camunda_webmodeler_db_username
}

output "camunda_webmodeler_db_password" {
  value     = local.camunda_webmodeler_db_password
  sensitive = true
}

output "camunda_database_orchestration" {
  value = local.camunda_database_orchestration
}

output "camunda_orchestration_db_username" {
  value = local.camunda_orchestration_db_username
}

output "camunda_orchestration_db_password" {
  value     = local.camunda_orchestration_db_password
  sensitive = true
}
