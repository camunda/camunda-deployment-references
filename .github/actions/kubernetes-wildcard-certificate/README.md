# Kubernetes Wildcard Certificate Setup

## Description

Setup wildcard TLS certificate from Vault for Kubernetes clusters

## Inputs

| name | description | required | default |
| --- | --- | --- | --- |
| `tld` | <p>Top-level domain for the wildcard certificate</p> | `false` | `camunda.ie` |
| `namespace` | <p>Kubernetes namespace where the TLS secret will be created</p> | `false` | `camunda` |
| `secret-name` | <p>Name(s) of the TLS secret(s) to create from the same wildcard certificate. Accepts a single name or a newline-separated list to provision multiple identical TLS secrets (e.g. one for the Camunda ingress and one consumed by the Bitnami Keycloak sub-chart) without burning Let's Encrypt quota.</p> | `false` | `camunda-tls` |
| `vault-addr` | <p>Vault server address</p> | `true` | `""` |
| `vault-jwt-path` | <p>Vault JWT auth mount path, typically <code>secrets.VAULT_JWT_PATH</code>.</p> | `true` | `""` |
| `vault-jwt-role` | <p>Vault JWT role, typically <code>secrets.VAULT_JWT_ROLE</code>. The job needs <code>id-token: write</code>.</p> | `true` | `""` |
| `vault-jwt-audience` | <p>GitHub OIDC audience of the Vault JWT role, typically <code>secrets.VAULT_JWT_AUDIENCE</code>.</p> | `true` | `""` |


## Runs

This action is a `composite` action.

## Usage

```yaml
- uses: camunda/camunda-deployment-references/.github/actions/kubernetes-wildcard-certificate@main
  with:
    tld:
    # Top-level domain for the wildcard certificate
    #
    # Required: false
    # Default: camunda.ie

    namespace:
    # Kubernetes namespace where the TLS secret will be created
    #
    # Required: false
    # Default: camunda

    secret-name:
    # Name(s) of the TLS secret(s) to create from the same wildcard certificate.
    # Accepts a single name or a newline-separated list to provision multiple
    # identical TLS secrets (e.g. one for the Camunda ingress and one consumed
    # by the Bitnami Keycloak sub-chart) without burning Let's Encrypt quota.
    #
    # Required: false
    # Default: camunda-tls

    vault-addr:
    # Vault server address
    #
    # Required: true
    # Default: ""

    vault-jwt-path:
    # Vault JWT auth mount path, typically `secrets.VAULT_JWT_PATH`.
    #
    # Required: true
    # Default: ""

    vault-jwt-role:
    # Vault JWT role, typically `secrets.VAULT_JWT_ROLE`. The job needs `id-token: write`.
    #
    # Required: true
    # Default: ""

    vault-jwt-audience:
    # GitHub OIDC audience of the Vault JWT role, typically `secrets.VAULT_JWT_AUDIENCE`.
    #
    # Required: true
    # Default: ""
```
