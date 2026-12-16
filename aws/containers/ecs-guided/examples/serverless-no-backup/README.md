# Lean single region: Aurora Serverless v2, no backup bucket

The greenfield example with two choices changed:

- `storage.tfvars`: `db_instance_class = "db.serverless"` with a capacity range, instead of a
  provisioned `db.t3.medium`.
- `object-storage.tfvars`: `create_backup_bucket = false`. The Camunda stage then receives
  `backup_bucket_name = null` from `compose.sh` and configures no backup store.

```bash
./procedure/compose.sh apply examples/serverless-no-backup
```
