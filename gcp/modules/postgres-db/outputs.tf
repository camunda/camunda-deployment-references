output "private_ip_address" {
  description = "Private IP address of the instance"
  value       = google_sql_database_instance.this.private_ip_address
}

output "instance_name" {
  description = "Name of the instance"
  value       = google_sql_database_instance.this.name
}

output "connection_name" {
  description = "Connection name of the instance (project:region:name)"
  value       = google_sql_database_instance.this.connection_name
}
