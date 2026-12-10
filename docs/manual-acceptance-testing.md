# VRITAN manual acceptance testing

Run this checklist in an approved isolated staging environment with synthetic people, organizations, prescriptions and files. Owner acceptance is pending. Record each case as **Pass**, **Fail**, or **Blocked** after executing it. Record the build identifier, environment, device, browser, time and evidence reference. Keep evidence free of passwords, OTPs, JWTs, QR images and confidential documents.

## Test accounts and data

| Account or fixture | Required setup |
| --- | --- |
| Patients A and B | Two staging Firebase test identities, each with a separate synthetic profile. Use Patient A for appointments and consent. |
| Doctors A and B | Doctor A starts pending review, then becomes the ordering doctor. Doctor B is verified and unaffiliated with the test consultation. |
| Hospital representatives A and B | One approved representative in each of two hospitals, with test departments, doctor schedules and appointments. |
| Branch administrators A1 and A2 | Approved accounts scoped to two sibling branches of Hospital A. Give each branch its own documents and department. |
| Laboratory technicians A and B | Active users of two separate laboratories. Lab A receives the test order. Lab B is the negative control. |
| Pharmacists A and B | Active users of separate approved pharmacies. Stock Pharmacy A with an in-date batch sufficient for a partial fill and another batch for the remainder. Prepare a deliberately expired batch and an out-of-stock item. |
| Super Admins A and B | Two active synthetic accounts for account suspension and last-administrator protection. |
| Government user | One approved synthetic account with its assigned jurisdiction. |
| Evidence and documents | A valid synthetic medical PDF, a separate synthetic diagnostic PDF, a synthetic clinician credential and an invalid upload. Record the original PDF hashes for later comparison. |

Use separate browser profiles or private sessions for each role. Set up future appointment slots at both organizations. Use a separate short-lived consent and prescription for expiry checks. Prepare genuinely expired fixtures in staging if the UI cannot create a short expiry. Never change the host clock. Record any unavailable optional provider or feature as **Blocked**.

## Sign-in and access boundaries

| ID | Steps | Expected result |
| --- | --- | --- |
| AUTH-01 | Register Patient A with the staging Firebase test number. Verify by OTP, sign out, then sign in again. Open the patient dashboard. | The synthetic profile is created once and reopens on sign-in. Wrong or expired verification is rejected. |
| AUTH-02 | Sign in as each approved non-patient role. Use Hospital sign-in for the representative and a Branch Admin, and try both legacy dashboard bookmarks. Sign out and revisit the protected page. | Both hospital roles reach `/hospital/dashboard` with navigation for their scope. Signed-out requests return to sign-in or receive an authorization error. |
| AUTH-03 | Attempt Doctor A’s sign-in while pending. Open the Super Admin page using the doctor, branch, and unauthenticated sessions. Try an anonymous private-file URL. | Pending status blocks the doctor. Governance is denied to the other sessions. No private response body or usable file is returned. |
| AUTH-04 | In Patient A’s authorized session, open voice assistance and begin a benign appointment lookup. Retry signed out and after the synthetic patient account has been suspended. | The original authenticated session can interact. Unauthorized connections close or show a safe sign-in message. The suspended open session rejects its next operation. |

## Patient, consent, and consultation

| ID | Steps | Expected result |
| --- | --- | --- |
| PAT-01 | As Patient A, upload the valid PDF. Download it from the records page. Attempt the invalid upload. Open the valid file link in an anonymous tab and as Patient B. Try its legacy `/uploads/` address. | The valid download matches the original bytes. The invalid upload fails cleanly. The other sessions and legacy URL disclose no private document. Authorized download responses specify `private, no-store`. |
| PAT-02 | Book Doctor A at Branch A1. Inspect the appointment from both accounts. As Doctor A, start the consultation and request record access. Approve the request as Patient A. | Both sides see the same patient, appointment and branch. Doctor A cannot download Patient A’s document before approval and can download it afterward. Doctor B cannot retrieve it. |
| PAT-03 | Revoke the approved grant as Patient A while Doctor A has the consultation open. Retry the same record and file URLs as Doctor A. Reproduce with an expired grant. | Fresh requests fail immediately after revocation or expiry. Patient A retains access. The audit view shows the grant, revocation and denied attempts. |
| PAT-04 | As Patient A, check notices after prescription issuance and diagnostic completion. Open the matching items from patient history. Switch to Patient B and request the same resource IDs. | The correct patient sees the notifications and history. An unrelated patient receives no prescription, results or report contents. |

## Prescriptions and pharmacy

| ID | Steps | Expected result |
| --- | --- | --- |
| RX-01 | As Doctor A, open the authorized consultation, create a prescription with two synthetic items, save a draft, then finalize. As Patient A, open it and display the QR. | The draft and finalized states are distinct. Patient A sees the finalized prescription and its QR. Wrong-patient and unrelated-doctor access is denied. |
| RX-02 | Use the pharmacy dashboard to scan or enter a synthetic QR. Try a malformed QR, an expired QR and another with a patient revocation before fulfillment. | The valid code opens the authorized workflow. Invalid, expired and revoked codes show a safe error. Verification does not disclose the patient’s general medical history. |
| RX-03 | As Pharmacy A, verify a fresh QR, inspect eligible stock and dispense part of the quantity. Refresh and dispense the remaining quantity. Record stock and receipts before and after each step. | Only the dispensed quantity is removed from the selected pharmacy’s stock. The order progresses through partial to complete, with separate audited receipts. Expired or insufficient stock cannot be used. |
| RX-04 | Resend the same completed dispensing request, then try it in Pharmacy B’s session. Repeat using two Pharmacy A tabs to submit against the last available units. | Replay and cross-pharmacy attempts add no receipt and remove no stock. Concurrent fulfillment cannot overdraw the batch or dispense the same units twice. |

## Diagnostics and laboratory

| ID | Steps | Expected result |
| --- | --- | --- |
| LAB-01 | Request affiliation from Branch A1. Accept it as Lab A and reject a separate request. Start a Branch A1 consultation as Doctor A and look up eligible laboratories. Repeat from a sibling branch without the affiliation. | Active affiliations appear only in their branch. Rejected, suspended or unrelated affiliations cannot be selected. |
| LAB-02 | Order a diagnostic test under Patient A’s authorized consultation. Retry the submission. As Lab A, accept the order, record sample collection and move it to processing. Try a second order with rejection, and try a transition out of order. | One request creates one order. The permitted status transitions appear to Patient A. Invalid transitions are rejected. Lab B cannot view or update Lab A’s order and Lab A cannot browse the patient’s medical history. |
| LAB-03 | Upload the original synthetic report. Enter a panel with numeric and textual values, units and reference ranges. Save a draft, try missing or invalid values, then finalize as an authorized technician. | Draft values are private. Validation identifies invalid inputs. Finalization exposes reviewed results and relevant flags to Patient A. The original download matches its recorded hash and the UI identifies the flags as informational. |
| LAB-04 | Create and finalize an authorized correction. View prior results as Patient A and compare results as Doctor A with valid consent. Revoke consent and retry as Doctor A. Use Doctor B as a negative control. | Prior finalized values and original report are retained. Access and comparisons follow consent. Corrections and report delivery appear in the audit history. |
| LAB-05 | Review an AI-extracted field if staging provides one. Try to release a result containing an unreviewed uncertain value. | Source and review status are visible. Uncertain extraction requires the authorized review step. Manual values are distinguishable from extracted values. |

## Organization, branch, and government

| ID | Steps | Expected result |
| --- | --- | --- |
| ORG-01 | As Hospital Admin A, check its departments, appointments, doctor affiliation and diagnostic operations. Request a branch or lab affiliation through the available flow. Repeat a read and an action against Hospital B’s organization ID. | Work is limited to Hospital A and supported roles. Hospital B data is denied, including when a direct URL is used. |
| ORG-02 | As Branch Admin A1, inspect appointments and documents for A1. Try selecting A2 from Account and workspaces and opening A2's document list, download and mutation URLs. Repeat from A2 against A1. | Branch isolation applies in both directions. Each workspace lists and downloads its permitted branch documents. |
| ORG-03 | Give one Branch Admin active assignments to A1 and A2, with a second administrator also assigned to A2. Switch from A1 to A2 via Account and workspaces. Try A1's location and document APIs from the A2 session. Suspend A2 and retry both sessions. | The selected branch is displayed. Each token is confined to its selected branch. A2 becomes unavailable to both administrators, and A1 remains available. |
| ORG-04 | Create a treating appointment, grant the doctor record consent, and attempt to open the same clinical record from both administrative workspaces. Revoke the doctor's consent and retry from the doctor workspace. | Hospital Portal list and download deny clinical access. The doctor can read while their grant is active, and revocation takes effect on the next request. |
| ORG-05 | Follow technician and branch-admin onboarding with synthetic accounts. Try branch approval before email verification and with an email assigned to a different role or organization. Approve a verified second branch for an existing Branch Admin in the same hospital. | Approval requires an eligible parent and verified email. The second branch adds a workspace to the existing administrator's account. Record any environment-specific invitation or assignment schema problem as **Blocked**. |
| GOV-01 | Sign in as the government user and open the existing dashboard. Request a patient report, prescription, another role’s private route, and the Super Admin audit endpoint. | Government navigation works. Private healthcare and governance endpoints deny access. Existing example analytics values are excluded from acceptance as real metrics. |

## Super Admin and audit

| ID | Steps | Expected result |
| --- | --- | --- |
| ADM-01 | Inspect overview counts against known synthetic fixture totals. Open Verification and filter by type or state. Search stakeholders by role, internal ID or VRITAN ID. Use both pagination directions. | Counts reflect staged data. Filters, loading, empty states and successful page changes are visible. No patient contact information or document content is displayed. |
| ADM-02 | Start review for a pending synthetic application, request corrected evidence, record receipt of the corrected evidence and approve with a controlled reason. Separately reject a synthetic application. Verify that submitting without a reason fails. Open doctor or laboratory review evidence. | Only allowed transitions succeed, and every decision has reviewer, timestamp and reason. Evidence uses authenticated private delivery. The reviewer, rather than a self-service upload flow, records receipt of resubmission. |
| ADM-03 | Suspend a synthetic stakeholder while their session is open. Try another API action and sign-in. Reactivate, retry the old session, then sign in again. Suspend the second Super Admin and attempt to suspend the remaining active administrator. | The old session stays invalid after reactivation. Fresh sign-in restores supported access. The last active Super Admin remains enabled. |
| ADM-04 | Filter audit entries by verification, consent, medical access, account action and outcome. Compare the history with events deliberately generated during these cases. Attempt to download Patient A’s original report with the Super Admin session. | Events are attributed where captured and include time and outcome. No raw IP, credentials, token or document content is exposed. Super Admin download is denied. |
| ADM-05 | Open System health, Data integrity and Settings. View a prepared aggregate report with a known timestamp, then exercise the unavailable-report state in an isolated deployment. | Health is meaningful, report values match the fixture, timestamps are visible, and unavailable evidence is explicit. Settings show the authenticated identity. |

## Mobile and release checks

1. At approximately 390 px and 768 px widths, repeat login, patient history and QR viewing, prescription lookup and partial dispensing, laboratory report review, and admin verification. Check that forms remain usable, tables scroll inside their containers, navigation stays available, and modals can close via keyboard or touch.
2. Use keyboard navigation for login, filters, decisions, and document dialogs. Confirm focus is visible and errors or loading states are legible. Retry a deliberately interrupted staged request and confirm that a submit is not duplicated.
3. On approved hosted staging, verify HTTPS, WSS, exact-origin CORS, Firebase sign-in, QR and private-download cache denial, legacy URL denial, and proxy/CDN log redaction. Use synthetic credentials and a restricted log view.
4. Leave results pending for the project owner. Record unresolved failures with the case ID, expected and actual outcome, build and device, and a redacted evidence reference. Repeat affected cases after a fix.


## 11. Browser credential management

Run native password manager checks on the same stable HTTPS test origin in Google Chrome, Microsoft Edge, Android Chrome, Firefox and Safari with iCloud Keychain. Use fresh browser profiles and two consenting test identities. The automated browser test at [browser-credentials.cjs](../frontend/tests/browser-credentials.cjs) uses synthetic DOM values and mocked HTTP responses. Browser-managed prompts, password generation, saved vault entries and OS code suggestions require separate observation in the actual browser or device.

The automated form test passed in desktop Chrome and Edge. It exercised submission with values filled directly into the DOM, password changes and resets, session reload and logout, and email correction after a delivery failure.

| Check | Expected result |
| --- | --- |
| Existing stakeholder sign-in | Email or VRITAN ID and password submit by Enter or the submit button. The reveal button retains the value while toggling visibility. |
| Save and autofill | Sign in successfully, accept the browser's save prompt, sign out, reload, and select the saved credential. Check that autofill submits the intended identity. |
| Strong password generation | Generate a password during signup or setup. Confirm it, complete verification and approval, and sign in using the saved credential. |
| Reset and credential update | Reset by emailed code, then observe whether the browser offers to update the credential after reset or on the next successful sign-in. Confirm the new saved password works and the old one fails. |
| Multiple identities | Save two identities on the same origin and sign in as each from the browser's chooser. |
| OTP autofill | Verify the code using the OS suggestion where available, then repeat with pasted and manually typed codes. Check that leading zeros are retained. |
| Google and role switching | Sign in with Google and with an existing password in separate sessions. Open Account and switch to an approved role with an active membership where required. A pending, suspended or unassigned workspace must stay inaccessible. |
| Persistence and logout | Reload an authenticated workspace, sign out, and revisit it. Confirm the revoked account session is rejected by the API. |
| Storage | Inspect Local Storage, Session Storage, IndexedDB and cookies after sign-in, reset, and password change. Inspect sanitized application logs. Application passwords should appear only in the TLS request to the authentication handler and the browser's own password manager. |

VRITAN uses standard form autocomplete metadata and submits form controls through React's submit event. The browser can decide when to save, generate, fill or update a password. The experimental PasswordCredential API has limited availability and remains optional for any future enhancement. [Chrome sign-in form guidance](https://web.dev/articles/sign-in-form-best-practices) · [MDN PasswordCredential compatibility](https://developer.mozilla.org/en-US/docs/Web/API/PasswordCredential)

The original Passlib backend could emit a bcrypt version-detection warning. Modern bcrypt also rejects inputs beyond 72 bytes. The current backend calls bcrypt directly, verifies stored legacy bcrypt hashes with their historical 72-byte limit, and prehashes newly set passwords before bcrypt to preserve the full password input. The application keeps existing hashes until the owner updates the password. [pyca bcrypt](https://github.com/pyca/bcrypt)

### Passkey readiness

A future WebAuthn deployment should use an established server library or identity provider and bind credentials to the VRITAN identity ID. Configure the RP ID against the stable frontend HTTPS hostname or an explicitly chosen registrable parent domain, and validate the exact allowed origin on each environment. Use separate staging and production RP IDs when their origin boundaries differ. Select the RP ID before enrollment because changing it can strand registered credentials. [W3C WebAuthn Level 3](https://www.w3.org/TR/webauthn-3/)

Register only after recent verified sign-in. Verify a single-use challenge, origin, RP ID hash, signature, and required user-verification flags on the server for every ceremony. Persist the credential ID, public key and relevant metadata against the identity. Let users enroll and revoke multiple passkeys. Keep recovery through already verified methods with step-up checks and audit events for linking, removing, or recovering credentials. A successful assertion should issue the existing account session. Workspace selection then performs current role, approval, suspension and membership checks. [W3C registration and assertion requirements](https://www.w3.org/TR/webauthn-3/)

Firebase currently supplies Google and phone identity proofs. If Firebase services also need the resulting session, Firebase custom authentication can exchange a server-minted token after successful WebAuthn verification. Preserve explicit UID-to-identity bindings, validate the Firebase project, and require the existing account linking rules for any additional method. Review Firebase client and server token handling before enabling this path. [Firebase custom authentication](https://firebase.google.com/docs/auth/web/custom-auth)

## 12. SMTP delivery and verification

1. Configure a rotated SMTP credential and a verified sender in staging. From System Health, run the SMTP connection test. This confirms TLS authentication. Authorize a consenting tester's inbox in **Authorized Staging Email Recipients**.
2. Register a stakeholder using a controlled address absent from the staging allowlist. Confirm the registration remains pending and no send-success message appears. System Health should show the sanitized reason for the block. Check that synthetic seed addresses produce no external messages.
3. Use **Correct email address** before verification. Authorize the change with the registration password or the owning signed-in account. Confirm the original address cannot verify, the application remains intact, and a new code can be sent after any displayed cooldown.
4. Resend to the authorized inbox, confirm SMTP acceptance and check that the actual message arrived. Try an incorrect code, an expired code and a used code. Check the five failed-attempt limit, the 60-second cooldown and the four-send rolling hourly limit.
5. Verify the received code and confirm the workspace remains blocked until super-admin approval. Approve the application and confirm the notice arrives and the workspace opens. For a branch, verify the main administrator and branch administrator email steps before approval.
6. In a separately provisioned production test service, register with a controlled, legitimate inbox that is absent from every staging list. Confirm delivery, verification and approval. Record inbox delivery separately from SMTP acceptance.

The isolated backend run passed 69 tests. The loopback SMTP test sent an actual message over STARTTLS, verified the code read from the captured message, received the approval email, and signed in. It used disposable SQLite. The configured local SMTP credential matched the historical exposure fingerprint and was rejected before connection. External inbox verification requires a rotated deployment secret and an authorized test inbox.

