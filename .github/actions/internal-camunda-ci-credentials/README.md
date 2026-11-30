# Internal — Camunda CI basic-auth credentials

## Description

Fetches a shared Camunda basic-auth user/password from Vault and exposes
them to the workflow so that publicly reachable CI deployments never run
with the chart/config default `demo` credentials (see incident
INC-5340).

Outputs:
- The credentials are exported to `$GITHUB_ENV` as `CAMUNDA_BASIC_AUTH_USER`
  and `CAMUNDA_BASIC_AUTH_PASSWORD` (written via the GITHUB_ENV heredoc
  form so the values are never interpolated into the shell source).
- A Helm overlay values file (JSON, which is valid YAML for helm) is
  written at `$RUNNER_TEMP/ci-camunda-basic-auth.json` with
  init-user overrides for the `camunda-platform` chart, with `0600`
  perms. Its path is exposed as the `values-file` step output, so
  callers can append it to their `helm -f` invocation (or to a
  multi-region tests `extra-values-yaml` input) to make the deployed
  chart use the Vault credentials.


## Inputs

| name | description | required | default |
| --- | --- | --- | --- |
| `vault-addr` | <p>Vault address (typically secrets.VAULT_ADDR).</p> | `true` | `""` |
| `vault-jwt-path` | <p>Vault JWT auth mount path, typically <code>secrets.VAULT_JWT_PATH</code>. The calling job needs <code>id-token: write</code>.</p> | `true` | `""` |
| `vault-jwt-role` | <p>Vault JWT role, typically <code>secrets.VAULT_JWT_ROLE</code>.</p> | `true` | `""` |
| `vault-jwt-audience` | <p>GitHub OIDC audience of the Vault JWT role, typically <code>secrets.VAULT_JWT_AUDIENCE</code>.</p> | `true` | `""` |
| `vault-secret-path` | <p>Vault KV v2 data path holding the basic-auth credentials. Defaults to the shared <code>ci/common</code> secret already used by other workflows: its <code>CI_CAMUNDA_USER_TEST_CLIENT_ID</code> / <code>CI_CAMUNDA_USER_TEST_CLIENT_SECRET</code> keys are reused here as the Camunda basic-auth username/password (the chart provisions a local user matching them via the generated overlay values).</p> | `false` | `secret/data/products/infrastructure-experience/ci/common` |


## Outputs

| name | description |
| --- | --- |
| `values-file` | <p>Path of the generated Helm overlay values file.</p> |


## Runs

This action is a `composite` action.

## Usage

```yaml
- uses: camunda/camunda-deployment-references/.github/actions/internal-camunda-ci-credentials@main
  with:
    vault-addr:
    # Vault address (typically secrets.VAULT_ADDR).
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

    vault-secret-path:
    # Vault KV v2 data path holding the basic-auth credentials.
    # Defaults to the shared `ci/common` secret already used by other
    # workflows: its `CI_CAMUNDA_USER_TEST_CLIENT_ID` /
    # `CI_CAMUNDA_USER_TEST_CLIENT_SECRET` keys are reused here as the
    # Camunda basic-auth username/password (the chart provisions a local
    # user matching them via the generated overlay values).
    #
    # Required: false
    # Default: secret/data/products/infrastructure-experience/ci/common
```
