mock_provider "azurerm" {}

variables {
  resource_group_name = "test-rg"
  location            = "swedencentral"
}

run "default_https" {
  command = plan

  assert {
    condition     = one([for rule in azurerm_network_security_group.aks_nsg.security_rule : rule if rule.name == "AllowHTTPS"]).source_address_prefix == "*"
    error_message = "The default HTTPS rule must retain the wildcard source prefix."
  }
}

run "restricted_https" {
  command = plan
  variables {
    api_server_authorized_ranges  = "192.0.2.0/24"
    https_source_address_prefixes = ["198.51.100.0/24", "203.0.113.0/24"]
  }

  assert {
    condition     = one([for rule in azurerm_network_security_group.aks_nsg.security_rule : rule if rule.name == "AllowHTTPS"]).source_address_prefixes == toset(var.https_source_address_prefixes)
    error_message = "The HTTPS rule must receive the configured source prefixes."
  }
}

run "reject_mixed_wildcard" {
  command = plan
  variables {
    https_source_address_prefixes = ["*", "198.51.100.0/24"]
  }
  expect_failures = [var.https_source_address_prefixes]
}

run "reject_empty_prefixes" {
  command = plan
  variables {
    https_source_address_prefixes = []
  }
  expect_failures = [var.https_source_address_prefixes]
}
