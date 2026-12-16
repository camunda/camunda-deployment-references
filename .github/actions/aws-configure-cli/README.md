# Configure AWS CLI

## Description

Assume the SMX CI role with the GitHub OIDC token and write its session to an AWS CLI profile

## Inputs

| name | description | required | default |
| --- | --- | --- | --- |
| `aws-profile` | <p>AWS CLI profile name</p> | `true` | `""` |
| `aws-region` | <p>AWS region</p> | `true` | `""` |
| `role-arn` | <p>IAM role to assume with the GitHub OIDC token. The job needs <code>id-token: write</code>.</p> | `false` | `arn:aws:iam::444804106854:role/smx-github-actions-ci` |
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

    role-arn:
    # IAM role to assume with the GitHub OIDC token. The job needs `id-token: write`.
    #
    # Required: false
    # Default: arn:aws:iam::444804106854:role/smx-github-actions-ci

    session-policy:
    # Inline IAM policy (JSON) that limits the session. Empty keeps the permissions of the role.
    #
    # Required: false
    # Default: ""
```
