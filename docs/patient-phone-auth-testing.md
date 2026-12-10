# Patient phone sign-in in the isolated manual test app

The launcher uses the existing SQLite database and synthetic uploads in `E:\Vritan-Manual-Test-20261126-214845`. It binds the application to loopback and keeps its local signing keys and verification configuration in a restricted directory outside Git.

## Offline testing

Use the Windows PowerShell included with Windows. These commands also work when PowerShell 7 is unavailable.

```powershell
$launcher = 'D:\Vritan\scripts\Start-VritanPatientTest.ps1'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File $launcher -Action Start
powershell.exe -NoProfile -ExecutionPolicy Bypass -File $launcher -Action Status
powershell.exe -NoProfile -ExecutionPolicy Bypass -File $launcher -Action Restart -Mode Offline
powershell.exe -NoProfile -ExecutionPolicy Bypass -File $launcher -Action Stop
```

Run the command for the action you want. Start leaves a running pair in place. Restart gracefully stops the managed backend and frontend, then checks frontend availability and the backend `/health` and `/ready` endpoints. The older `-Mode Offline -Restart` form remains supported. If a port has an unverified listener, inspect it separately. The launcher leaves that listener running.

Open [patient sign-in](http://127.0.0.1:5173/login/patient). Use an unused fictional number from the `+1 202-555-0100` through `+1 202-555-0199` block. The verification code is the `offlineCode` field in the private `.patient-test-private\local.json` file inside the sandbox. View it privately. Keep that file and its values out of terminal output, screenshots, and Git. The same code remains available after restart. Offline requests send no SMS.

## Online Firebase testing

1. Use a dedicated Firebase test project and web app. Enable Phone sign-in and register fictional test phone numbers and private test codes in the Console. Pick fictional numbers from the block above that have not been registered in offline mode. Firebase processes those configured numbers without sending SMS. [Firebase fictional-number testing](https://firebase.google.com/docs/auth/web/phone-auth#test-with-fictional-phone-numbers)
2. Put a current service-account JSON for that same project in `.patient-test-private\firebase-admin-test.json`. The credential needs permission to verify user state for revoked and disabled-account checks. Keep it outside Git. [Firebase Admin token verification](https://firebase.google.com/docs/auth/admin/verify-id-tokens) and [session revocation](https://firebase.google.com/docs/auth/admin/manage-sessions)
3. Put the matching web app settings in `.patient-test-private\firebase-test.json`. Use `projectId`, `authDomain`, `apiKey`, and `appId` from the test web app and `testPhones` as an array of the configured fictional E.164 numbers. The launcher rejects the existing workspace web project as an online test target.
4. Restart in Firebase mode. Use the configured fictional test code. Only the loopback test build uses Firebase's fictional-number testing setting. The backend verifies the real Firebase ID token, its project, the phone identity and revocation status.

The dedicated staging project is `vritan-staging`. Keep the launcher in Offline mode until at least one number is configured in Firebase and present in `testPhones`. The local genuine Firebase flow accepts approved `+91` fixtures as well as the reserved block above. It checks the number against the current Firebase test settings before a code request and again during exchange. Offline and hosted staging retain the reserved-block requirement. The private list contains only E.164 numbers. Verification codes stay in Firebase or the owner's secret store. If Firebase requires billing, pause the walkthrough.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File 'D:\Vritan\scripts\Start-VritanPatientTest.ps1' -Action Restart -Mode Firebase
```

Production runs use strict Firebase verification with explicit credentials. The patient client checks backend availability and same-project configuration before requesting a code. A completed exchange uses one verification proof and returns the normal VRITAN session. An unregistered patient can carry the same proof into registration in the current tab. Refreshing the unfinished registration requires a new verification. A completed registration signs the patient in automatically.

### If Firebase rejects the code request

In the Firebase Console, sign in with the account that owns **VRITAN-Staging**, confirm the project ID is `vritan-staging`, then open **Authentication → Sign-in method → Phone → Phone numbers for testing**. Add an unused reserved number such as `+1 202-555-0154` with a private six-digit code. This same number can be used for the local Firebase walkthrough and later hosted staging. Share only which fixture was added. Enter its code directly in the local browser after Firebase accepts the request. Keep the SMS region policy unchanged during fictional-number testing. A provider rejection before the code-entry screen means the browser has no challenge to complete. [Firebase fictional-number testing](https://firebase.google.com/docs/auth/web/phone-auth#test-with-fictional-phone-numbers)

Firebase previously rejected code requests with `auth/operation-not-allowed`. After the project owner reviewed SMS and domain settings, a saved reserved fixture completed Firebase sign-in. Google confirmed that `127.0.0.1` is authorized and the Firebase user is linked to the isolated SQLite patient account. The browser check subsequently confirmed returning login, rejection of an incorrect code, and rejection of a reused genuine Firebase proof. Check that each requested number is still configured before using it. Keep test codes, key files, and browser network exports private.

After registering a synthetic patient, the [returning-patient check](http://127.0.0.1:5173/tests/firebase-returning-check.html) accepts a private code directly in the browser. First submit a deliberately incorrect code to verify Firebase rejects it. Then submit the configured code. The check uses the genuine proof for the returning login, retries that same proof once to verify HTTP 409, and displays the result without showing or storing the token. The test page is outside the staging deployment export.

For an approved hosted staging deployment, set Railway's `FIREBASE_PROJECT_ID` to `vritan-staging` and provision its matching `FIREBASE_SERVICE_ACCOUNT_JSON` in the Railway secret store. Put only the matching Firebase web app values in Vercel. Add the approved Vercel hostname to **Authentication → Settings → Authorized domains** and use the same origin for backend CORS. Hosted builds keep app verification enabled. Keep both local configuration files out of deployment artifacts. [Hosted staging setup](staging-firebase-setup.md)

## External providers in the isolated app

Both launcher modes strip inherited Gemini, OCR.Space, email, and object-storage credentials. Firebase mode only connects the dedicated Firebase project by default. Email is disabled, and medical files remain on private local disk. Valid uploads can be saved for manual review when extraction is unavailable.

For an explicitly authorized synthetic-only provider session, place `providers-test.json` in the restricted `.patient-test-private` directory outside the repository. Keep separate staging credentials there using `geminiApiKey` and/or `ocrSpaceApiKey`. Set `geminiModel` if the project's model differs from `gemini-3.1-flash-lite`. List the lowercase SHA-256 digests of generated synthetic documents in the optional `documentSha256` array. Hash the exact original file you will select. Only matching documents may be sent to an OCR or classification provider. Doctor patient-history AI summaries are disabled in both isolated and hosted staging. Use only synthetic speech inputs. The browser may use its own speech service for recognition or synthesis. [Gemini model availability and pricing](https://ai.google.dev/gemini-api/docs/pricing) · [OCR.Space language support](https://ocr.space/ocrapi)

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File 'D:\Vritan\scripts\Start-VritanPatientTest.ps1' -Action Restart -Mode Firebase -EnableSyntheticProviders
```

Omit `-EnableSyntheticProviders` to return to the Firebase-only environment. Offline mode always keeps all external providers disabled.
