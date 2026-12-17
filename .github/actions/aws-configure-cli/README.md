# Configure AWS CLI

## Description

Assume the SMX CI role with the GitHub OIDC token and write its session to an AWS CLI profile. The job needs `id-token: write`.

## Inputs

| name | description | required | default |
| --- | --- | --- | --- |
| `aws-profile` | <p>AWS CLI profile name</p> | `true` | `""` |
| `aws-region` | <p>AWS region</p> | `true` | `""` |
| `session-policy` | <p>Inline IAM policy (JSON) that limits the session. Empty keeps the permissions of the role.</p> | `false` | `""` |


## Runs

This action is a `composite` action.

## Usage

```yaml
- uses: camunda/camunda-deployment-references/.github/actions/aws-configure-cli@main
  with:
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

    session-policy:
    # Inline IAM policy (JSON) that limits the session. Empty keeps the permissions of the role.
    #
    # Required: false
    # Default: ""
```
