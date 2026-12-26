# VRITAN staging deployment

Staging is for approved testers and synthetic data. The [security checklist](staging-security-checklist.md) and [test report](staging-test-report.md) govern promotion.

## Existing Vercel and Render deployment

The [hosted frontend](https://vritan-pied.vercel.app/) uses **Vritan-1** on Render for HTTPS and the `/voice/ws` WebSocket. Before a release, confirm the API origin in the deployed frontend and compare it with the service URL. The [public demo](https://vritan-pied.vercel.app/demo) runs separately with fictional data. A working demo alone cannot establish API health.

| Render setting | Active API |
| --- | --- |
| Service | Vritan-1 · https://vritan-1.onrender.com |
| Branch and root directory | `main` · `backend` |
| Runtime | Native Python 3.12 (existing `PYTHON_VERSION` setting) |
| Build | `pip install -r requirements.txt` |
| Start | `uvicorn main:app --host 0.0.0.0 --port $PORT` |

Keep Auto-Deploy off on the unused **Vritan** service. Its repository-root build cannot find `backend/requirements.txt`, and its placeholder WSGI command cannot serve the FastAPI application. Keep credentials and workers confined to the active API. The root Docker blueprint describes a separate setup.

Check the release commit, backend tests, dependency consistency, frontend lint and builds before deploying. In a clean test environment from `backend/`, install both requirement sets with `python -m pip install -r requirements.txt -r tests/requirements.txt`. Run `python -m pip check` and `python -m pytest tests -rs` with isolated fixtures. Keep the test dependencies out of the Render build.

Confirm the expected commit is live on Vritan-1 and [health](https://vritan-1.onrender.com/health) and [readiness](https://vritan-1.onrender.com/ready) both return HTTP 200. Readiness checks database connectivity and hosted storage. If startup validation reports missing schema, review the [migration guide](staging-database-migrations.md) before any separately approved migration. Never reset the database as part of deployment.

## Separate Railway rollout

The following provisioning instructions describe an alternative rollout with a Railway API worker and a fresh database. Skip provisioning when maintaining the existing Render API.

## Approval and source preparation

Have the credential owner invalidate the historical SMTP credential and review the other findings. Get separate approval before publishing source, creating services, enabling billing, or running hosted migrations. Keep existing cloud projects and local database infrastructure outside this rollout.

```powershell
Set-Location -LiteralPath D:\Vritan
$releaseFolder = Join-Path 'D:\Vritan\.codex-runtime' ('staging-export-' + (Get-Date -Format yyyyMMdd-HHmmss))
python .\scripts\export_staging.py $releaseFolder
if ($LASTEXITCODE -ne 0) { throw 'Staging export failed' }
Get-Content -LiteralPath (Join-Path $releaseFolder 'SHA256SUMS') | Measure-Object -Line
Get-Item -LiteralPath (Join-Path $releaseFolder '.git') -ErrorAction SilentlyContinue
```

Review the export and scan it with your approved secret scanner. CLI deployments can use the export directly. If Git integration is approved, create a new empty **private** GitHub repository, preferably without initial files. Create the first commit inside the export. Confirm the origin points only to that new repository before pushing. Do this from a pristine export before building or installing dependencies there.

```powershell
Set-Location -LiteralPath $releaseFolder
git init -b main
git add --all
git diff --cached --name-only
git commit -m 'Initial VRITAN staging snapshot'
$privateOrigin = Read-Host 'URL of the newly approved private repository'
git remote add origin $privateOrigin
git push -u origin main
```

## Cloud account and deployment sequence

1. In Railway, create a **new** staging project. Use a Docker Image service for `mariadb:11.4.14`, or a subsequently reviewed 11.4 patch pinned by digest. Mount a volume at `/var/lib/mysql`, disable public networking for this service, and configure fresh accounts using the [database runbook](staging-database-migrations.md).
2. In Firebase, create a dedicated staging Auth project. Configure fictional numbers and the matching web app as described in [Firebase setup](staging-firebase-setup.md). Keep real SMS unavailable. In Railway, provision a private bucket for the lowest-friction free-plan experiment, or get separate approval for Cloudflare R2 checkout. Follow [storage setup](staging-storage-setup.md).
3. Create a new Vercel Vite project rooted at `frontend`. Reserve its stable Vercel domain. Leave deployment protection or access restrictions enabled wherever they suit the group of approved testers. Use that stable domain in Firebase Authorized Domains and backend `FRONTEND_URL`.
4. On Railway, create the private maintenance service and apply the migration and synthetic fixtures. Create a new API service rooted at the export root. Set its [Railway variables](staging-environment-variables.md), enable the API service's Railway domain, and set its target port if required. Apply `railway.toml` and wait for `/ready`. Keep database and maintenance services private.
5. Set the API HTTPS URL and Firebase Web App variables in the Vercel project's correct environment. Deploy with Vite staging mode, then test production URL paths directly and on refresh. Enter the approved code on a registration or application status page. The backend restricts patient phone sign-in to configured fictional identities.
6. Complete the acceptance matrix and resource checks. Remove the idle maintenance service after removing its operator-only secrets, preserving the database volume. Recreate a private maintenance service from the same reviewed snapshot for later migrations if needed.

If using CLI deploys, install the Railway and Vercel CLIs and sign in. Their scopes are selected interactively from the approved accounts. Link against the new services only. `vercel --prod` promotes the build to that staging project's stable URL.

```powershell
Set-Location -LiteralPath $releaseFolder
railway login
railway link
railway status
railway up . --path-as-root --service vritan-api
Set-Location -LiteralPath (Join-Path $releaseFolder 'frontend')
vercel login
vercel link
vercel --prod
$stagingApi = (Read-Host 'Approved Railway HTTPS API origin').TrimEnd('/')
$stagingWeb = (Read-Host 'Approved stable Vercel HTTPS origin').TrimEnd('/')
Invoke-RestMethod "$stagingApi/health" -TimeoutSec 60
Invoke-RestMethod "$stagingApi/ready" -TimeoutSec 60
(Invoke-WebRequest "$stagingWeb/login/patient" -TimeoutSec 30).StatusCode
(Invoke-WebRequest "$stagingWeb/hospital/dashboard" -TimeoutSec 30).StatusCode
```

## Limits and cost

| Service | Starting estimate and conditions |
| --- | --- |
| Railway API and MariaDB | $0 on Free within $1/month of shared usage. Limit of 0.5 GB RAM per service, 0.5 GB volume, 1 GB ephemeral disk per service, and sleep behavior. At $10/GB-month, even 100 MB of continuous combined RAM alone uses $1. Verify actual burst and monthly usage before scheduling demos. Hobby starts at $5/month including the first $5 of usage and requires a separate approval. |
| Vercel | $0 on Hobby only if the project use qualifies as personal and non-commercial. Check mentor and stakeholder use against the terms. Seek plan approval if it does not qualify. |
| Firebase | Start on Spark with fictional numbers. Actual SMS requires a billing-linked project. If the console requires billing to exercise the fictional-number flow, stop for approval. |
| Railway Buckets or Cloudflare R2 | Railway Free includes one private bucket, with storage and API service bandwidth counted toward Railway usage as applicable. R2 Standard includes 10 GB-month and operation allowances, but requires an R2 subscription checkout with usage billing. Approve the billing setup before choosing R2. |
| Gemini and OCR.Space | $0 where the selected Gemini model has a free tier and the OCR.Space free quotas suffice. Enable `STAGING_ENABLE_AI_OCR` only for the synthetic pilot. OCR.Space free requests are limited to 1 MB and 3 PDF pages. |
| Mailtrap | $0 within the free Email Sandbox allowance. Railway Free, Trial, and Hobby block SMTP, so the backend uses a sandbox HTTPS endpoint. Keep forwarding off. |

Check Railway Metrics, deployment restarts and usage, Firebase Auth usage, object size and operation totals, and provider dashboards after each demonstration. Measure cold and warm timings for `/ready` and the first patient login, then record peak RSS during OCR, AI and WSS with one worker. If needed, tune MariaDB's InnoDB buffer pool and connection cap and limit concurrent OCR work. Maintain the role and storage flows during profiling.

[Railway Free](https://docs.railway.com/pricing/free-plan) · [Railway pricing](https://docs.railway.com/pricing/plans) · [Railway outbound networking](https://docs.railway.com/networking/outbound-networking) · [Railway CLI deployment](https://docs.railway.com/cli/up) · [Vercel Hobby](https://vercel.com/docs/plans/hobby) · [Vercel SPA configuration](https://vercel.com/docs/frameworks/frontend/vite) · [Firebase limits](https://firebase.google.com/docs/auth/limits) · [R2 pricing](https://developers.cloudflare.com/r2/pricing/) · [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing) · [OCR.Space quotas](https://ocr.space/ocrapi) · [Mailtrap sandbox limits](https://docs.mailtrap.io/account-and-organization/billing/faqs)
