mock_provider "azurerm" {}

variables {
  aks_cluster_name    = "test-aks"
  location            = "swedencentral"
  resource_group_name = "test-rg"
  subnet_id           = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/test-rg/providers/Microsoft.Network/virtualNetworks/test-vnet/subnets/test-subnet"
  uami_id             = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/test-rg/providers/Microsoft.ManagedIdentity/userAssignedIdentities/test"
  uami_object_id      = "00000000-0000-0000-0000-000000000000"
  kms_key_id          = "https://test-vault.vault.azure.net/keys/test"
  kms_key_vault_id    = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/test-rg/providers/Microsoft.KeyVault/vaults/test-vault"
}

run "default_network" {
  command = plan

  assert {
    condition     = length(azurerm_kubernetes_cluster.aks.api_server_access_profile) == 0 && !azurerm_kubernetes_cluster.aks.private_cluster_enabled && azurerm_kubernetes_cluster.aks.key_management_service[0].key_vault_network_access == "Public"
    error_message = "Default AKS network settings must remain public and unrestricted."
  }
}

run "authorized_ranges" {
  command = plan
  variables {
    api_server_authorized_ranges = ["198.51.100.0/24", "203.0.113.0/24"]
  }

  assert {
    condition     = azurerm_kubernetes_cluster.aks.api_server_access_profile[0].authorized_ip_ranges == toset(var.api_server_authorized_ranges)
    error_message = "AKS must receive the authorized API server ranges."
  }
}

run "private_network" {
  command = plan
  variables {
    private_cluster_enabled  = true
    key_vault_network_access = "Private"
  }

  assert {
    condition     = azurerm_kubernetes_cluster.aks.private_cluster_enabled && azurerm_kubernetes_cluster.aks.key_management_service[0].key_vault_network_access == "Private"
    error_message = "AKS must receive the private cluster and KMS settings."
  }
}

run "private_cluster_rejects_authorized_ranges" {
  command = plan
  variables {
    private_cluster_enabled      = true
    api_server_authorized_ranges = ["198.51.100.0/24"]
  }
  expect_failures = [azurerm_kubernetes_cluster.aks]
}
