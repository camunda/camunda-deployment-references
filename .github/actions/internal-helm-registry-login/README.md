# Internal Helm Registry Login

## Description

Authenticate to registry.camunda.cloud OCI registry for Helm chart pulls.
Only performs login when the chart version matches a dev pattern (e.g. dev-latest).
Retrieves credentials from Vault automatically.


## Inputs

| name | description | required | default |
| --- | --- | --- | --- |
| `helm-chart-version` | <p>The Helm chart version being used. Login is only performed for non-standard versions (e.g. dev-latest).</p> | `true` | `""` |
| `vault-addr` | <p>Vault server URL</p> | `true` | `""` |
| `vault-jwt-path` | <p>Vault JWT auth mount path, typically <code>secrets.VAULT_JWT_PATH</code>.</p> | `true` | `""` |
| `vault-jwt-role` | <p>Vault JWT role, typically <code>secrets.VAULT_JWT_ROLE</code>. The job needs <code>id-token: write</code>.</p> | `true` | `""` |
| `vault-jwt-audience` | <p>GitHub OIDC audience of the Vault JWT role, typically <code>secrets.VAULT_JWT_AUDIENCE</code>.</p> | `true` | `""` |
| `registry-host` | <p>The OCI registry host to authenticate against</p> | `false` | `registry.camunda.cloud` |


## Runs

This action is a `composite` action.

## Usage

```yaml
- uses: camunda/camunda-deployment-references/.github/actions/internal-helm-registry-login@main
  with:
    helm-chart-version:
    # The Helm chart version being used. Login is only performed for non-standard versions (e.g. dev-latest).
    #
    # Required: true
    # Default: ""

    vault-addr:
    # Vault server URL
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

    registry-host:
    # The OCI registry host to authenticate against
    #
    # Required: false
    # Default: registry.camunda.cloud
```
