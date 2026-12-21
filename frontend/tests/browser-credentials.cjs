// Automated browser checks. Values are filled through the DOM to exercise autofill-compatible submission.
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || "playwright");

const origin = new URL(process.env.CREDENTIAL_TEST_ORIGIN || "http://127.0.0.1:28121");
assert.equal(origin.hostname, "127.0.0.1");
const email = "fixture@sample.test";
const password = "Synthetic-Password-89+";
const setupPassword = "Browser-Generated-Fixture-92!!";
const dist = path.resolve(process.env.CREDENTIAL_TEST_DIST || "dist");

async function field(page, id, autocomplete) {
  const input = page.locator("#" + id);
  await input.waitFor();
  assert.equal(await input.getAttribute("autocomplete"), autocomplete);
  assert(await input.getAttribute("name"));
  assert(await input.evaluate((element) => element.labels.length > 0 && element.form !== null));
  return input;
}

async function fillAsAutofill(input, value) {
  await input.evaluate((element, supplied) => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(element, supplied);
  }, value);
}

async function run(executablePath) {
  const browser = await chromium.launch({ executablePath });
  const page = await browser.newPage();
  const requests = {};
  const account = { user: { id: -1, role: "account", name: "Fixture" }, account_token: "test-session", access_token: "test-session" };
  const fixtures = {
    "/account/password": account,
    "/account/roles": { roles: [], drafts: [] },
    "/account/password-details": { identifier: email },
    "/account/logout": null,
    "/account/change-password": { message: "Password changed successfully." },
    "/validate-setup-token": { valid: true, email },
    "/complete-setup-password": { message: "Password set." },
    "/doctor/send-reset-otp": { email_sent: true },
    "/doctor/verify-reset-otp": { message: "Verified" },
    "/doctor/reset-password": { message: "Password updated" },
    "/register-pharmacy": { status: "PENDING_EMAIL_VERIFICATION", email_sent: false, email_error: "Email delivery failed." },
    "/correct-verification-email": { email: "corrected@sample.test", email_sent: true },
  };
  await page.route("**/*", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin !== origin.origin) return route.abort();
    if (!request.isNavigationRequest() && url.pathname in fixtures) {
      requests[url.pathname] = request.postDataJSON();
      if (fixtures[url.pathname] === null) return route.fulfill({ status: 204 });
      return route.fulfill({ json: fixtures[url.pathname] });
    }
    const asset = path.resolve(dist, request.isNavigationRequest() ? "index.html" : "." + url.pathname);
    if (!asset.startsWith(dist + path.sep)) return route.abort();
    try {
      await fs.access(asset);
    } catch {
      return route.fulfill({ status: 404, body: "" });
    }
    return route.fulfill({ path: asset });
  });
  const visit = (path) => page.goto(new URL(path, origin).href);
  try {
    for (const role of ["doctor", "hospital", "branch_admin", "pharmacy", "government", "lab_tech"]) {
      await visit("/login/" + role);
      await field(page, "login-identifier", "username");
      await field(page, "login-password", "current-password");
    }
    await visit("/admin/login");
    await field(page, "admin-identifier", "username");
    await field(page, "admin-password", "current-password");
    await visit("/register/patient");
    await field(page, "patient-registration-mobile", "tel");
    await visit("/register/doctor");
    await field(page, "doctor-email", "email");
    await field(page, "doctor-password", "new-password");
    for (const role of ["pharmacy", "government", "laboratory"]) {
      await visit("/register/" + role);
      await field(page, "stakeholder-email", "email");
      await field(page, "stakeholder-password", "new-password");
    }

    await visit("/account");
    await fillAsAutofill(await field(page, "account-identifier", "username"), email);
    const accountPassword = await field(page, "account-password", "current-password");
    await fillAsAutofill(accountPassword, password);
    await page.getByRole("button", { name: "Show", exact: true }).click();
    assert.equal(await accountPassword.getAttribute("type"), "text");
    assert.equal(await accountPassword.inputValue(), password);
    await accountPassword.press("Enter");
    await page.getByText("Account password", { exact: true }).waitFor();
    assert.deepEqual(requests["/account/password"], { identifier: email, password });
    await page.reload();
    await page.getByRole("button", { name: "Sign out" }).waitFor();
    await fillAsAutofill(page.getByLabel("Current password", { exact: true }), password);
    await fillAsAutofill(page.getByLabel("New password", { exact: true }), setupPassword);
    await fillAsAutofill(page.getByLabel("Confirm new password"), setupPassword);
    await page.getByRole("button", { name: "Update password" }).click();
    await page.getByText("Password changed successfully.", { exact: true }).waitFor();
    assert.deepEqual(requests["/account/change-password"], { current_password: password, new_password: setupPassword });
    const stored = await page.evaluate(async () => JSON.stringify({
      local: Object.entries(localStorage), session: Object.entries(sessionStorage),
      cookies: document.cookie, indexedDb: await indexedDB.databases(),
    }));
    assert(!stored.includes(password) && !stored.includes(setupPassword) && !stored.includes("current_password"));
    await page.getByRole("button", { name: "Sign out" }).click();
    await page.waitForURL((url) => url.pathname === "/login");
    assert.equal(await page.evaluate(() => localStorage.getItem("vritan_account_token")), null);

    await visit("/login/doctor");
    await page.getByRole("button", { name: "Forgot Password?" }).click();
    await fillAsAutofill(await field(page, "reset-email", "email"), email);
    await page.getByRole("button", { name: "Send Reset OTP" }).click();
    const otp = await field(page, "reset-code", "one-time-code");
    await fillAsAutofill(otp, "013729");
    await otp.press("Enter");
    await fillAsAutofill(await field(page, "reset-password", "new-password"), setupPassword);
    await fillAsAutofill(await field(page, "reset-confirm-password", "new-password"), setupPassword);
    await page.getByRole("button", { name: "Reset Password", exact: true }).click();
    await page.getByText("Password updated successfully. You can sign in now.").waitFor();
    assert.deepEqual(requests["/doctor/reset-password"], { email, otp: "013729", new_password: setupPassword });

    await visit("/setup-password?token=test-setup");
    await fillAsAutofill(await field(page, "setup-newPassword", "new-password"), setupPassword);
    const confirmation = await field(page, "setup-confirmPassword", "new-password");
    await fillAsAutofill(confirmation, setupPassword);
    const setupRequest = page.waitForRequest((request) => new URL(request.url()).pathname === "/complete-setup-password");
    await confirmation.press("Enter");
    await setupRequest;
    assert.deepEqual(requests["/complete-setup-password"], { token: "test-setup", new_password: setupPassword });

    await visit("/register/pharmacy");
    await page.locator("#stakeholder-pharmacyName").fill("Synthetic pharmacy");
    await page.locator("#stakeholder-pharmacyLicense").fill("QA-1234");
    await fillAsAutofill(await field(page, "stakeholder-email", "email"), email);
    const generated = await field(page, "stakeholder-password", "new-password");
    await fillAsAutofill(generated, setupPassword);
    await generated.press("Enter");
    await page.getByText("Email delivery failed.", { exact: true }).waitFor();
    assert.equal(requests["/register-pharmacy"].password, setupPassword);
    await field(page, "stakeholder-verification-code", "one-time-code");
    assert.equal(await page.getByText("A verification code was sent to", { exact: false }).count(), 0);
    await page.getByRole("button", { name: "Correct email address" }).click();
    await page.getByLabel("Corrected email address").fill("corrected@sample.test");
    await page.getByLabel("Registration password").fill(setupPassword);
    await page.getByRole("button", { name: "Update email and request code" }).click();
    await page.getByText("A verification code was sent to corrected@sample.test.", { exact: false }).waitFor();
    await page.getByRole("status").filter({ hasText: "A verification code was sent to your updated email." }).waitFor();
    assert.equal(requests["/correct-verification-email"].new_email, "corrected@sample.test");
    console.log("Browser credential forms passed [" + (executablePath || "bundled Chromium") + "]");
  } finally {
    await browser.close();
  }
}

(async () => {
  for (const executable of (process.env.CREDENTIAL_BROWSER_EXECUTABLES || "").split(";")) {
    await run(executable || undefined);
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
