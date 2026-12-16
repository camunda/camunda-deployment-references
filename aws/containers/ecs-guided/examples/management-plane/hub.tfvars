prefix = "camunda-mgmt"

# The Orchestration Clusters Camunda Hub connects to. compose.sh fills them in from
# CLUSTER_REGISTRATIONS_DIR, where each cluster's apply registers itself (see the README).
# Without compose.sh, list each cluster's cluster_registration output here, by ID:
#
# clusters = {
#   emea = {
#     version       = "8.11.0"
#     rest_url      = "http://orchestration-cluster.camunda-emea-oc.service.local:8080"
#     grpc_url      = "grpc://orchestration-cluster.camunda-emea-oc.service.local:26500"
#     readiness_url = "http://orchestration-cluster.camunda-emea-oc.service.local:9600/actuator/health/readiness"
#   }
# }
