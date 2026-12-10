# Staging MariaDB setup and migrations

## Create the isolated service

In the new Railway project, select **New → Docker Image** and add `mariadb:11.4.14`. Name it `vritan-db`. Attach its own persistent volume mounted at `/var/lib/mysql`. In Variables, set `MARIADB_DATABASE=vritan_staging` and a newly generated `MARIADB_ROOT_PASSWORD`. Do not add a public domain or TCP proxy. Set the Start Command below for the Free-plan trial and confirm private reachability. Leave room within the 0.5 GB volume for redo, undo and temporary files.

```text
mariadbd --bind-address=:: --skip-name-resolve --innodb-buffer-pool-size=64M --max-connections=25 --performance-schema=OFF --innodb-log-file-size=32M
```

Railway private DNS uses `vritan-db.railway.internal`. Verify the real internal hostname in the service's Networking panel. [Railway private networking](https://docs.railway.com/networking/private-networking) · [Railway volumes](https://docs.railway.com/volumes/reference)

## Provision separate accounts

Generate three independent random URL-safe passwords in your secret manager. Link the Railway CLI to the approved project, then open a shell in the database container.

```powershell
railway status
railway ssh --service vritan-db
```

In that shell, run the following initialization once. Values are entered with terminal echo off. Store each password only in the corresponding service or operator secret store. Let the command fail if the accounts already exist and inspect grants before resuming.

```bash
read -rs -p 'Migration account password: ' migration_password; printf '\n'
read -rs -p 'Runtime account password: ' runtime_password; printf '\n'
read -rs -p 'Backup account password: ' backup_password; printf '\n'
if [[ "$migration_password" =~ ^[A-Za-z0-9_-]{32,72}$ && "$runtime_password" =~ ^[A-Za-z0-9_-]{32,72}$ && "$backup_password" =~ ^[A-Za-z0-9_-]{32,72}$ ]]; then
  MYSQL_PWD="$MARIADB_ROOT_PASSWORD" mariadb --protocol=socket --user=root <<SQL
CREATE USER 'vritan_migrator'@'%' IDENTIFIED BY '$migration_password';
CREATE USER 'vritan_runtime'@'%' IDENTIFIED BY '$runtime_password';
CREATE USER 'vritan_backup'@'%' IDENTIFIED BY '$backup_password';
GRANT SELECT, INSERT, UPDATE, CREATE, ALTER, INDEX, REFERENCES ON vritan_staging.* TO 'vritan_migrator'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE ON vritan_staging.* TO 'vritan_runtime'@'%';
GRANT SELECT, SHOW VIEW, TRIGGER ON vritan_staging.* TO 'vritan_backup'@'%';
SQL
fi
unset migration_password runtime_password backup_password
exit
```

## Apply the fresh baseline

The legacy `database/schema.sql` has a partial historical schema. The archived upgrade files assume prior tables and some local fixes. Their November sequence was branch audit columns, pharmacy fulfillment, diagnostic workflow, and diagnostic results plus affiliations. The staging baseline incorporates the current ORM schema, including those workflows, with foreign keys, indexes and the provider quota table. Its immutable SQL snapshot is `backend/migrations/0001_staging_baseline.sql`. Do not replay legacy SQL over it.

Create a new private Railway service named `vritan-maintenance`. In its settings, set the Railway config file path to `/railway-maintenance.toml`. Keep the service private and use a single replica. Add `APP_ENV=staging` and `MIGRATION_DATABASE_URL` for `vritan_migrator`. Use the same migration artifact for every run. Run these commands from PowerShell.

```powershell
Set-Location -LiteralPath $releaseFolder
railway up . --path-as-root --service vritan-maintenance
railway ssh --service vritan-maintenance
```

From the container shell, run the migration twice and check both exit codes. `GET_LOCK` serializes migrations. MariaDB implicitly commits DDL. The ledger retains the pending revision and checksum before DDL starts. On failure, freeze writes and compare the partial schema to the same baseline before retrying. A nonempty database without the ledger is refused.

```bash
python staging_migrate.py && python staging_migrate.py
```

Revision 0003 creates the provider governance tables required by the email policy. Apply it before starting the updated API. The runtime account retains its existing DML-only grants.

Revision 0004 adds the stakeholder notification outbox and attempt history. Apply it before starting the API version with decision notifications. Existing application decisions and delivery audit records remain available. Set `FRONTEND_URL` to the public application origin and `VRITAN_SUPPORT_EMAIL` to the public support mailbox for applicant-facing messages.

For fixtures, set the runtime `DATABASE_URL`, `STAGING_TEST_PHONES`, `STAGING_SEED_PATIENT_PHONE`, and `STAGING_SEED_PASSWORDS_JSON` on the private maintenance service and redeploy its configuration. The password JSON keys are `admin`, `doctor`, `hospital_admin`, `branch_admin`, `pharmacist`, `lab_tech`, and `government_authority`. Use independent random passwords. The login emails use the role name at `vritan-staging.example.invalid`. One patient uses the configured Firebase fixture number. Reserve a second fictional number for a clean registration demonstration.

```powershell
railway ssh --service vritan-maintenance
```

```bash
python staging_seed.py
```

Verify fixture login and cross-branch denial before sharing any test credentials. Remove the migration and fixture secrets from the maintenance service after testing. Keep the runtime `DATABASE_URL` on the API only. The runtime connection is pooled with reconnect checks and UTC session time. Appointment displays should be verified in IST against persisted UTC timestamps.
