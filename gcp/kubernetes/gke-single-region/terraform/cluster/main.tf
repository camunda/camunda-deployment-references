locals {
  resource_prefix = "camunda"                                              # Change this to a name of your choice
  region          = "europe-west1"                                         # Change this to your desired Google Cloud region
  zones           = ["europe-west1-b", "europe-west1-c", "europe-west1-d"] # Three zones of that region
}
