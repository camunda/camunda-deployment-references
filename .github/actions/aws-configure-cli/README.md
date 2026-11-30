# Configure AWS CLI

## Description

Import AWS Secrets from Vault and configure AWS CLI profile

## Inputs

| name | description | required | default |
| --- | --- | --- | --- |
| `vault-addr` | <p>The URL of the Vault server</p> | `true` | `""` |
| `vault-jwt-path` | <p>Vault JWT auth mount path, typically <code>secrets.VAULT_JWT_PATH</code>. The calling job needs <code>id-token: write</code>.</p> | `true` | `""` |
| `vault-jwt-role` | <p>Vault JWT role, typically <code>secrets.VAULT_JWT_ROLE</code>.</p> | `true` | `""` |
| `vault-jwt-audience` | <p>GitHub OIDC audience of the Vault JWT role, typically <code>secrets.VAULT_JWT_AUDIENCE</code>.</p> | `true` | `""` |
| `aws-profile` | <p>AWS CLI profile name</p> | `true` | `""` |
| `aws-region` | <p>AWS region</p> | `true` | `""` |


## Runs

This action is a `composite` action.

## Usage

```yaml
- uses: camunda/camunda-deployment-references/.github/actions/aws-configure-cli@main
  with:
    vault-addr:
    # The URL of the Vault server
    #
    # Required: true
    # Default: ""

    vault-jwt-path:
    # Vault JWT auth mount path, typically `secrets.VAULT_JWT_PATH`. The calling job needs `id-token: write`.
    #
    # Required: true
    # Default: ""

    vault-jwt-role:
    # Vault JWT role, typically `secrets.VAULT_JWT_ROLE`.
    #
    # Required: true
    # Default: ""

    vault-jwt-audience:
    # GitHub OIDC audience of the Vault JWT role, typically `secrets.VAULT_JWT_AUDIENCE`.
    #
    # Required: true
    # Default: ""

    aws-profile:
    # AWS CLI profile name
    #
    # Required: true
    # Default: ""

    aws-region:
    # AWS region
    #
    # Required: true
    # Default: ""
```
