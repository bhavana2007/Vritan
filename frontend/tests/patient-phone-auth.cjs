const assert = require("node:assert/strict");
const fs = require("node:fs");
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || "playwright");

const web = process.env.VRITAN_BROWSER_WEB_ORIGIN || "http://127.0.0.1:5173";
const api = process.env.VRITAN_BROWSER_API_ORIGIN || "http://127.0.0.1:8000";
const genuine = process.argv.includes("--firebase");

function fixture() {
  if (genuine || process.argv.includes("--offline-fixture")) return JSON.parse(fs.readFileSync(0, "utf8"));
  const config = JSON.parse(fs.readFileSync(process.env.VRITAN_BROWSER_PATIENT_CONFIG, "utf8").replace(/^\uFEFF/, ""));
  return { mobile: process.env.VRITAN_BROWSER_PATIENT_PHONE, verificationCode: config.offlineCode };
}

async function run() {
  for (const origin of [web, api]) {
    assert.equal(new URL(origin).hostname, "127.0.0.1");
  }
  const { mobile, verificationCode } = fixture();
  const supportedPhone = /^120255501\d{2}$/.test(mobile) || (genuine && /^[6-9]\d{9}$/.test(mobile));
  if (!supportedPhone || !/^\d{6}$/.test(verificationCode)) {
    throw new Error("Invalid synthetic fixture");
  }
  const expectedPhone = mobile.length === 10 ? `+91${mobile}` : `+${mobile}`;
  const browser = await chromium.launch({ executablePath: process.env.CHROME_EXECUTABLE, headless: true });
  let step = "initialization";
  try {
    const viewport = process.env.VRITAN_BROWSER_VIEWPORT === "mobile" ? { width: 390, height: 844 } : undefined;
    const context = await browser.newContext({ viewport });
    await context.route("**/*", (route) => {
      const url = new URL(route.request().url());
      if ([web, api].includes(url.origin)) return route.continue();
      if (genuine && url.origin === "https://identitytoolkit.googleapis.com") {
        if (url.pathname === "/v1/accounts:sendVerificationCode") {
          return route.request().postDataJSON()?.phoneNumber === expectedPhone ? route.continue() : route.abort();
        }
        if (/^\/v[12]\/(?:accounts:(?:signInWithPhoneNumber|lookup)|projects|recaptchaConfig)$/.test(url.pathname)) {
          return route.continue();
        }
      }
      if (genuine && url.origin === "https://securetoken.googleapis.com" && url.pathname === "/v1/token") {
        return route.continue();
      }
      if (url.hostname === "api.postalpincode.in") {
        return route.fulfill({ headers: { "access-control-allow-origin": "*" }, json: [{ Status: "Success", PostOffice: [
          { Name: "Synthetic office", State: "Telangana", District: "Synthetic district", Block: "Synthetic block" },
        ] }] });
      }
      return route.abort();
    });
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    const phone = page.getByPlaceholder("Mobile number", { exact: true });
    const code = page.getByPlaceholder("Enter 6-digit OTP");
    const request = page.getByRole("button", { name: "Request verification code" });
    const verify = page.getByRole("button", { name: "Verify OTP & Sign In" });
    step = "provider preflight and invalid code";
    await page.goto(`${web}/login/patient`);
    await phone.fill(mobile);
    await request.click();
    await page.getByText(genuine ? "Firebase test mode. Enter the code configured in Firebase. No SMS was sent."
      : "Offline test mode. Enter the configured test code. No SMS was sent.").waitFor();
    await code.fill(verificationCode === "000000" ? "000001" : "000000");
    await verify.click();
    await page.getByText(genuine ? "The verification code is incorrect." : "Invalid synthetic phone or verification code").waitFor();

    step = "phone verification and registration handoff";
    await code.fill(verificationCode);
    await verify.click();
    await page.waitForURL("**/register/patient");
    assert(!JSON.stringify(await page.evaluate(() => window.history.state)).includes("firebaseIdToken"));
    await page.getByText("✓ Verified").waitFor();
    step = "registration identity and region form";
    await page.getByPlaceholder("Enter your full legal name").fill("Synthetic Browser Patient");
    await page.locator('input[type="date"]').fill("1995-01-01");
    await page.locator("select").first().selectOption({ label: "Female" });
    await page.getByRole("button", { name: /Next/ }).click();
    step = "registration consent and session issuance";
    await page.getByPlaceholder(/Enter 6-digit PIN code/).fill("500001");
    await page.getByRole("button", { name: /This is my location/ }).click();
    await page.getByRole("button", { name: /Next/ }).click();
    for (const checkbox of (await page.getByRole("checkbox").all()).slice(0, 4)) await checkbox.check();
    await page.getByRole("button", { name: "Complete Onboarding" }).click();
    await page.waitForURL((url) => url.pathname.startsWith("/dashboard"));
    const firstSession = await page.evaluate(() => localStorage.getItem("medilocker_token"));
    assert(firstSession);

    step = "persisted app session and existing patient login";
    await page.reload();
    assert.equal(await page.evaluate(() => localStorage.getItem("medilocker_token")), firstSession);
    if (viewport) await page.getByRole("button", { name: "Open sidebar" }).click();
    await page.getByRole("button", { name: "Logout" }).click();
    await page.goto(`${web}/login/patient`);
    await phone.fill(mobile);
    await request.click();
    await code.fill(verificationCode);
    const proofRequest = page.waitForRequest((entry) => entry.url() === `${api}/login/patient-firebase` && entry.method() === "POST");
    await verify.click();
    const { firebase_id_token: proof } = (await proofRequest).postDataJSON();
    await page.waitForURL((url) => url.pathname.startsWith("/dashboard"));

    step = "one-time proof replay";
    const replay = await page.request.post(`${api}/login/patient-firebase`, { data: { mobile, firebase_id_token: proof } });
    assert.equal(replay.status(), 409);
    assert(!(await replay.json()).access_token);
    console.log(`Chrome passed ${genuine ? "genuine Firebase" : "offline"} preflight, invalid code, registration, session reload, existing login and replay denial.`);
  } catch (error) {
    console.error(`Patient authentication browser check failed during ${step} (${error.name}).`);
    process.exitCode = 1;
  } finally {
    await browser.close();
  }
}

run().catch(() => { console.error("Chrome could not start."); process.exitCode = 1; });
