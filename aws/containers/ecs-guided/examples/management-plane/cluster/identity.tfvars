# The identity stage of an Orchestration Cluster that signs in against the management plane's
# OIDC provider. With CLUSTER_ID and OIDC_PROVIDER_OUTPUTS_FILE, compose.sh sets
# authentication_mode = "oidc", external_oidc to clusters[CLUSTER_ID] of the OIDC provider stage
# and admin_claim_value to its administrator. Nothing to copy by hand.
prefix = "camunda-emea"
