# VRITAN staging environment variables

Use Railway service variables for backend values and Vercel project variables for browser values. Keep secrets in the provider dashboards. The [backend sample](../backend/.env.staging.example) and [frontend sample](../frontend/.env.staging.example) are empty templates.

| Service | Names | Configuration |
| --- | --- | --- |
| Railway API | `APP_ENV`, `PORT`, `FRONTEND_URL` | Use `staging`, Railway's assigned port and the exact stable frontend HTTPS origin. Docker sets `VRITAN_HOSTED=1`. |
| Railway API | `DATABASE_URL`, `DB_CONNECT_TIMEOUT` | Use `mysql+pymysql`, account `vritan_runtime`, the service's `.railway.internal` DNS, and `vritan_staging`. Percent-encode the username/password if needed. The connection timeout defaults to 5 seconds. |
| Railway API | `MEDILOCKER_JWT_SECRET` | Generate a unique random secret of at least 32 bytes for this service. Rotate separately from Firebase and database credentials. |
| Railway API | `FIREBASE_PROJECT_ID`, `FIREBASE_SERVICE_ACCOUNT_JSON`, `VRITAN_PATIENT_AUTH_MODE` | Exact Firebase project ID, raw or base64-encoded service account JSON from that project, and `firebase`. Base64 is transport encoding. |
| Railway API | `STAGING_TEST_PHONES`, `STAGING_ENROLLMENT_CODES` | Comma-separated fictional E.164 numbers in the supported `+120255501xx` block and independently generated 32–128 character tester enrollment codes. Share securely. |
| Railway API | `S3_ENDPOINT_URL`, `S3_BUCKET`, `S3_REGION`, `S3_ADDRESSING_STYLE`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` | Private object storage. Use `auto` and `path` for R2. Set `virtual` and the provided endpoint/region for Railway Buckets. |
| Railway API | `STAGING_ENABLE_AI_OCR`, `STAGING_AI_OCR_DOCUMENT_SHA256`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `OCR_SPACE_API_KEY` | Feature flag defaults off. To enable document calls, supply a comma-separated list of lowercase SHA-256 hashes of reviewed synthetic documents. PowerShell computes them with `Get-FileHash -Algorithm SHA256`. Verify entitlement before enabling. The app defaults to `gemini-3.1-flash-lite`. Provider attempts consume a durable shared quota of 40 Gemini and 20 OCR calls per UTC day. |
| Railway API | `EMAIL_TRANSPORT`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `FROM_EMAIL`, `ADMIN_EMAIL` | Set `EMAIL_TRANSPORT=smtp` for live verification and approval email, with a fresh secret and a sender accepted by the provider. Use port 587 with STARTTLS or 465 with implicit TLS. Store the secret in the deployment dashboard. |
| Railway API | `STAGING_ALLOWED_EMAIL_RECIPIENTS`, `STAGING_ENABLE_EMAIL` | Optional comma-separated deployment allowlist and staging kill switch. Set the kill switch to `0` to pause staging delivery. |
| Railway API | `EMAIL_POLICY_MODE`, `EMAIL_BLOCKED_DOMAINS` | Set `EMAIL_POLICY_MODE=strict` to lock automated environments to the individual allowlist. Optionally list additional synthetic domains in `EMAIL_BLOCKED_DOMAINS`. The block covers subdomains and applies in every mode. |
| Railway API | `MAILTRAP_SANDBOX_ID`, `MAILTRAP_SANDBOX_TOKEN` | `EMAIL_TRANSPORT=mailtrap_sandbox` enables staging capture for supported notifications. Keep forwarding disabled. Verification, password reset, and approval require live SMTP. |
| Maintenance only | `MIGRATION_DATABASE_URL`, `STAGING_SEED_PASSWORDS_JSON`, `STAGING_SEED_PATIENT_PHONE` | Migration account URL, JSON mapping of role to generated password, and one of the staging test phones. Remove the secrets after use. The fixture command also uses the runtime `DATABASE_URL` and `STAGING_TEST_PHONES`. |
| Vercel | `VITE_API_URL`, `VITE_WS_URL` | Use HTTPS origin. Optional WSS origin defaults to the API host. The app adds `/voice/ws`. |
| Vercel | `VITE_FIREBASE_API_KEY`, `VITE_FIREBASE_AUTH_DOMAIN`, `VITE_FIREBASE_PROJECT_ID`, `VITE_FIREBASE_APP_ID`, `VITE_FIREBASE_STORAGE_BUCKET`, `VITE_FIREBASE_MESSAGING_SENDER_ID` | Firebase Web App values from the same staging project. Keep Admin credentials, integration secrets, database URLs and enrollment codes out of the browser build. |

The hosted startup validates the explicit profile, database URL, JWT, Firebase credentials and schema. It refuses local service account paths, Firebase emulators, development credentials and OTP bypasses. `/ready` checks the database and private bucket. `GET /public/staging-capabilities` displays enabled integrations without exposing credentials or usage.

Before enabling the providers on Railway, confirm in Google AI Studio that the staging project is on the intended tier and check its active model quota. Gemini limits are per project and vary by model. OCR.Space's free endpoint lists 500 requests per day per IP address, 25,000 per month, a 1 MB upload limit, and up to three PDF pages. The app's staged daily limits are lower. Keep provider keys in Railway secrets and verify them using generated documents. Clinical history summaries remain disabled in staging. [Gemini rate limits](https://ai.google.dev/gemini-api/docs/rate-limits) · [OCR.Space free endpoint](https://ocr.space/ocrapi)

`APP_ENV=local` runs the established local database configuration with schema validation and no bootstrap. `APP_ENV=development` is for an explicitly configured disposable development database and retains the development schema helpers. `APP_ENV=test` creates isolated SQLite storage and allows the opt-in loopback offline phone fixture when `VRITAN_PATIENT_AUTH_MODE=offline`, `VRITAN_OFFLINE_PATIENT_KEY` and `VRITAN_OFFLINE_PATIENT_CODE` are explicitly set. Production uses `APP_ENV=production` with separately provisioned credentials and hosted configuration. The staging schema/fixture commands target the staging database only.

Deploy email policy migration 0003 with the migrator account before updating a hosted API. The migration adds provider governance tables and preserves existing recipient authorizations, applications and tokens. For production databases provisioned outside the staging migrator, apply the same additive SQL with the migration account. [Email policy migration](../backend/migrations/0003_email_delivery_policy.sql)

Super Admin can set the delivery mode and daily quota under **System Health → Email Delivery Policy**.

- **Individual allowlist** is the default in staging. It uses the existing individual database entries and deployment variable.
- **Allowlist and approved domains** also permits addresses at each exact domain authorized by Super Admin. Authorize domains controlled by the testing organization.
- **Time-limited registration pilot** also allows codes issued by registration workflows for up to seven days. During that window, transactional email can go to addresses verified by the registration workflows. Invitations for new addresses outside the pilot registrations require an approved address or domain. Strict allowlist mode resumes at expiry. Hosted staging enrollment still requires its existing access code.
- **Production delivery** is the default for `APP_ENV=production` and allows real recipients in the application's transactional workflows. Reserved, synthetic, and explicitly blocked domains are rejected in every mode.

Staging defaults to 10 attempts per UTC day and retains the limit of 45 per UTC month. Production defaults to 200 attempts per UTC day. All modes limit each mailbox to six attempts per UTC day across workflows, with Gmail aliases sharing a bucket. Code issuance also enforces a 60-second cooldown and four requests per hour per account and code purpose. The policy reserves quota before submitting a message, so a provider failure also counts as an attempt.

The System Health connection test validates SMTP TLS and authentication. **Send test email** submits a message to an individually authorized tester. Confirm the displayed subject in the destination inbox to verify receipt. To revoke an environment-managed entry, remove it from the deployment variable. The local staging launcher continues loading the existing rotated SMTP password from Windows DPAPI.

Railway's SMTP egress is available on Pro and above. A deployment on another plan needs a platform that permits SMTP egress for live verification. Sandbox capture remains available over HTTPS for supported staging notifications. [Railway outbound networking](https://docs.railway.com/networking/outbound-networking)

For a Windows-local random token, place it on the clipboard for immediate paste into the approved secret store, then clear the clipboard. Use fresh independent values for each credential. Disable clipboard history when handling secrets.

```powershell
$randomBytes = [byte[]]::new(36)
$randomGenerator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
try { $randomGenerator.GetBytes($randomBytes) } finally { $randomGenerator.Dispose() }
$newSecret = [Convert]::ToBase64String($randomBytes).TrimEnd('=').Replace('+','-').Replace('/','_')
Set-Clipboard -Value $newSecret
Remove-Variable newSecret,randomBytes,randomGenerator
# Paste into the provider's secret field, then run:
Set-Clipboard -Value ''
```
