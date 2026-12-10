# Backup, restore and rollback

Record the API and Vercel deployment identifiers, the baseline checksum from `vritan_schema_version`, and the current database and bucket namespaces. Take a logical database backup and an independent private copy of referenced staging objects. Pause switching or deleting objects during the snapshot if necessary to keep references consistent. Keep copies outside the service volume and encrypt them in transit and at rest. Preserve original documents, dispensing receipts, diagnostic versions, and audit rows.

From PowerShell use the approved Railway project link and connect to the database service. Do not open a public TCP proxy. In the container, the backup operator uses the separate read-only backup credential. The file under `/tmp` is temporary. Transfer it promptly to the approved encrypted private destination using the organization's secure transfer procedure, then verify its checksum. Back up referenced objects with separate scoped read credentials and a new destination prefix. Save the matching object inventory by key, SHA-256 and size alongside the logical backup.

```powershell
railway status
railway ssh --service vritan-db
```

```bash
umask 077
backup_file="/tmp/vritan-staging-$(date -u +%Y%m%dT%H%M%SZ).sql"
mariadb-dump --protocol=tcp --host=127.0.0.1 --user=vritan_backup --password \
  --single-transaction --skip-lock-tables --no-tablespaces vritan_staging > "$backup_file" && sha256sum "$backup_file"
```

After separately provisioning and authorizing a **new** isolated MariaDB restore target, verify the backup hash and use an operator account with restore privileges. Set `restore_file` to the transferred path on that target. Use the exact target schema name only after confirming the host and the schema is empty.

```bash
mariadb --protocol=socket --user=root --password -e 'SELECT @@hostname, VERSION(); SHOW DATABASES;'
mariadb --protocol=socket --user=root --password -e 'CREATE DATABASE vritan_staging_restore CHARACTER SET utf8mb4;'
mariadb --protocol=socket --user=root --password vritan_staging_restore < "$restore_file"
mariadb --protocol=socket --user=root --password vritan_staging_restore \
  -e 'SELECT version, applied FROM vritan_schema_version; SELECT COUNT(*) FROM users;'
```

Restore the companion test bucket objects into a separate bucket with the same keys. Compare record counts, database constraints, synthetic fixture identifiers and file hashes. To exercise the API against restored data, use a separate private Railway project with a database named `vritan_staging`, new private credentials and the restored bucket. Revalidate download authorization after configuring the restored target.

For an application-only rollback, block new releases, select the last known compatible API revision in Railway, and promote its matching Vercel deployment in the staging project. Check `/ready`, login, file access and voice. For a schema or data rollback, freeze writes, keep the current database and bucket intact, reconcile activity after the backup, and get approval to point the API at the verified isolated restore. Avoid reverse DDL on the live snapshot. Retain previous deployment and backup references until acceptance checks pass.
