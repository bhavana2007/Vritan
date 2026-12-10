# Staging security checklist

## Release blockers

- [ ] Credential owner invalidated the historically exposed SMTP app password and reviewed historical access. Evidence is in the historical mail-service and environment-template paths at `d3116eb`, `7104094`, `81f2ae2`, and `7d0168d`. Treat leads as potentially active until the owner confirms rotation. Avoid carrying historical credentials into any provider account configuration.
- [ ] Reviewer cleared tracked database, session and debug artifacts. The tracked SQLite paths were excluded without reading their contents. Historical session material, diagnostic logs and debug outputs were also excluded. Commit `802d7eb` introduced examples of these categories, and `2ae7012` and `d3116eb` touch tracked SQLite paths. The main repository still contains historical objects. Publish only a reviewed fresh snapshot after approval.
- [ ] Credential owner reviewed GitHub secret scanning and repository access. Check whether any signing secrets or Firebase credentials were disclosed and invalidate affected sessions if the review finds exposure. No content inspection was performed on original uploads, dumps, or recovery backups.

## Before a tester gets access

- [ ] Dedicated Firebase staging project and exact authorized web origin. Fictional numbers only, real SMS unavailable, enrollment codes restricted to the approved group, and separate unique fixture credentials.
- [ ] Fresh private `vritan_staging` schema, dedicated runtime and migration accounts, private persisted volume, and verified isolated restore. Run `/health` and `/ready` after redeployment.
- [ ] Hosted API disallows offline credentials, development endpoints, default administrator passwords, legacy static medical file paths, and public Swagger. Check allowed origins, WSS upgrade, and origin rejection. WebSocket clients offer `vritan.voice` and the bearer as separate subprotocols. The server echoes only `vritan.voice`.
- [ ] Verify CDN and provider logs omit credentials, form payloads and medical data. API access logging is disabled in the hosted entry point. Check host logs for query-based setup/email links and QR paths before sharing a hosted URL. Use synthetic probes and record only redacted results.
- [ ] Verify private object storage settings and unauthenticated denial. Validate document permissions against consent, role and branch membership. Keep cached browser downloads separate from server-side revocation expectations.
- [ ] Confirm the approved use of sandbox email, AI and OCR. Keep emails in the sandbox and mark dashboard metrics derived from fixtures or illustrative values. The provider quotas are application caps and are separate from account spending controls.
- [ ] Verify the [acceptance matrix](staging-test-report.md) and obtain approval before any paid service, public source publication, or hosted migrations. Review dependency scan results and archive the build and image digests.
