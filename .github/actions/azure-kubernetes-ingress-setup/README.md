# Azure Kubernetes Ingress Setup

## Description

Install and configure Contour, external-dns, and cert-manager for Azure AKS clusters

## Inputs

| name | description | required | default |
| --- | --- | --- | --- |
| `cluster-name` | <p>Name of the cluster (used for external-dns owner ID)</p> | `true` | `""` |
| `scenario-short-name` | <p>Short name of the scenario (used for external-dns owner ID)</p> | `true` | `""` |
| `scenario-name` | <p>Full name of the scenario (e.g., aks-single-region)</p> | `true` | `""` |
| `mail` | <p>Email address for Let's Encrypt certificates</p> | `false` | `admin@camunda.ie` |
| `tld` | <p>Top-level domain for the cluster</p> | `false` | `azure.camunda.ie` |
| `azure-dns-resource-group` | <p>Azure resource group containing the DNS zone</p> | `true` | `""` |
| `azure-subscription-id` | <p>Azure subscription ID where the DNS zone is located</p> | `true` | `""` |
| `use-wildcard-cert` | <p>Use wildcard certificate from Vault instead of ACME/Let's Encrypt. When true, ACME issuer is not installed and wildcard certificate is created from Vault.</p> | `false` | `false` |
| `wildcard-cert-namespace` | <p>Namespace where the wildcard TLS certificate will be created (when use-wildcard-cert is true)</p> | `false` | `camunda` |
| `wildcard-cert-secret-name` | <p>Name of the wildcard TLS secret to create (when use-wildcard-cert is true)</p> | `false` | `camunda-tls` |
| `vault-addr` | <p>Vault server address (required when use-wildcard-cert is true)</p> | `false` | `""` |
| `vault-jwt-path` | <p>Vault JWT auth mount path, typically <code>secrets.VAULT_JWT_PATH</code> (required when use-wildcard-cert is true). The calling job needs <code>id-token: write</code>.</p> | `false` | `""` |
| `vault-jwt-role` | <p>Vault JWT role, typically <code>secrets.VAULT_JWT_ROLE</code> (required when use-wildcard-cert is true).</p> | `false` | `""` |
| `vault-jwt-audience` | <p>GitHub OIDC audience of the Vault JWT role, typically <code>secrets.VAULT_JWT_AUDIENCE</code> (required when use-wildcard-cert is true).</p> | `false` | `""` |


## Runs

This action is a `composite` action.

## Usage

```yaml
- uses: camunda/camunda-deployment-references/.github/actions/azure-kubernetes-ingress-setup@main
  with:
    cluster-name:
    # Name of the cluster (used for external-dns owner ID)
    #
    # Required: true
    # Default: ""

    scenario-short-name:
    # Short name of the scenario (used for external-dns owner ID)
    #
    # Required: true
    # Default: ""

    scenario-name:
    # Full name of the scenario (e.g., aks-single-region)
    #
    # Required: true
    # Default: ""

    mail:
    # Email address for Let's Encrypt certificates
    #
    # Required: false
    # Default: admin@camunda.ie

    tld:
    # Top-level domain for the cluster
    #
    # Required: false
    # Default: azure.camunda.ie

    azure-dns-resource-group:
    # Azure resource group containing the DNS zone
    #
    # Required: true
    # Default: ""

    azure-subscription-id:
    # Azure subscription ID where the DNS zone is located
    #
    # Required: true
    # Default: ""

    use-wildcard-cert:
    # Use wildcard certificate from Vault instead of ACME/Let's Encrypt.
    # When true, ACME issuer is not installed and wildcard certificate is created from Vault.
    #
    # Required: false
    # Default: false

    wildcard-cert-namespace:
    # Namespace where the wildcard TLS certificate will be created (when use-wildcard-cert is true)
    #
    # Required: false
    # Default: camunda

    wildcard-cert-secret-name:
    # Name of the wildcard TLS secret to create (when use-wildcard-cert is true)
    #
    # Required: false
    # Default: camunda-tls

    vault-addr:
    # Vault server address (required when use-wildcard-cert is true)
    #
    # Required: false
    # Default: ""

    vault-jwt-path:
    # Vault JWT auth mount path, typically `secrets.VAULT_JWT_PATH` (required when use-wildcard-cert is true). The calling job needs `id-token: write`.
    #
    # Required: false
    # Default: ""

    vault-jwt-role:
    # Vault JWT role, typically `secrets.VAULT_JWT_ROLE` (required when use-wildcard-cert is true).
    #
    # Required: false
    # Default: ""

    vault-jwt-audience:
    # GitHub OIDC audience of the Vault JWT role, typically `secrets.VAULT_JWT_AUDIENCE` (required when use-wildcard-cert is true).
    #
    # Required: false
    # Default: ""
```
