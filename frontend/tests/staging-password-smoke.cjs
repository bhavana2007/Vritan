// Run against loopback staging. The caller supplies private credentials through stdin.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || "playwright");

const web = "http://127.0.0.1:5173";
const api = "http://127.0.0.1:8000";
const roles = [
  ["doctor", "/login/doctor", "/doctor"],
  ["hospital_admin", "/login/hospital", "/hospital/dashboard"],
  ["branch_admin", "/login/branch-admin", "/hospital/dashboard"],
  ["pharmacist", "/login/pharmacy", "/pharmacy/dashboard"],
  ["lab_tech", "/login/lab", "/lab/dashboard"],
  ["government_authority", "/login/government", "/government/dashboard"],
  ["admin", "/admin/login", "/admin"],
];

async function run() {
  const fixture = JSON.parse(fs.readFileSync(0, "utf8"));
  const browser = await chromium.launch({ executablePath: process.env.CHROME_EXECUTABLE, headless: true });
  let step = "staging startup";
  try {
    async function openSession() {
      const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
      await context.route("**/*", (route) => [web, api].includes(new URL(route.request().url()).origin) ? route.continue() : route.abort());
      const page = await context.newPage();
      page.setDefaultTimeout(15000);
      return page;
    }
    const landing = await openSession();
    await landing.goto(web, { waitUntil: "networkidle" });
    await landing.locator("body").waitFor();
    const banner = "VRITAN Staging — Demonstration & Manual QA Environment";
    assert.equal(await landing.getByText(banner).count(), 0);
    if (process.env.VRITAN_LANDING_SCREENSHOT) await landing.screenshot({ path: process.env.VRITAN_LANDING_SCREENSHOT });
    const capabilities = await (await landing.request.get(api + "/public/staging-capabilities")).json();
    assert.equal(capabilities.firebase_mode, "firebase");
    assert.equal(capabilities.email_configured, true);
    assert.equal(capabilities.ocr_configured, true);
    assert.equal(capabilities.ai_configured, true);
    assert.equal(capabilities.voice_configured, true);
    await landing.context().close();
    console.log("Landing screen and all staging capability flags passed.");

    for (const [role, start, destination] of roles) {
      step = role;
      const page = await openSession();
      const account = fixture[role];
      await page.goto(web + start);
      if (role === "admin") {
        await page.getByPlaceholder("Admin email").fill(account.email);
        await page.getByPlaceholder("Password", { exact: true }).fill(account.password);
        await page.getByRole("button", { name: "Login", exact: true }).click();
      } else {
        await page.locator('form input[type="text"]').first().fill(account.email);
        await page.getByPlaceholder("Account Password").fill(account.password);
        await page.getByRole("button", { name: /Sign In to/ }).click();
      }
      await page.waitForURL((url) => url.pathname === destination || (role === "admin" && url.pathname === "/admin/verification"));
      assert.equal(await page.getByText(banner).count(), 0);
      assert.equal(await page.evaluate(() => JSON.parse(localStorage.getItem("medilocker_user")).role), role);
      await page.context().close();
      console.log(`${role} password sign-in and portal redirect passed.`);
    }
    step = "patient sign-in form";
    const patient = await openSession();
    await patient.goto(web + "/login/patient");
    await patient.getByPlaceholder("Mobile number", { exact: true }).waitFor();
    assert.equal(await patient.getByText(banner).count(), 0);
    await patient.context().close();
    console.log("Patient phone sign-in form passed.");
  } catch (error) {
    console.error(`Staging browser verification failed during ${step} (${error.name}).`);
    process.exitCode = 1;
  } finally {
    await browser.close();
  }
}

run().catch(() => { console.error("Could not start staging browser verification."); process.exitCode = 1; });
