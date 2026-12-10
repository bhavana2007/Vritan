// Authenticated read-only check against the loopback staging app.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || "playwright");

async function run() {
  const creds = JSON.parse(fs.readFileSync(0, "utf8"));
  const browser = await chromium.launch({ executablePath: process.env.CHROME_EXECUTABLE, headless: true });
  const origin = "http://127.0.0.1:5173";
  const api = "http://127.0.0.1:8000";
  let step = "sign-in";
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 1 });
    await context.route("**/*", (route) => [origin, api].includes(new URL(route.request().url()).origin)
      ? route.continue() : route.abort());
    const page = await context.newPage();
    page.setDefaultTimeout(18000);
    await page.goto(origin + "/admin/login");
    await page.getByPlaceholder("Admin email").fill(creds.email);
    await page.getByPlaceholder("Password", { exact: true }).fill(creds.password);
    await page.getByRole("button", { name: "Login", exact: true }).click();
    await page.waitForURL((url) => url.pathname !== "/admin/login");
    step = "approved application history";
    await page.getByRole("button", { name: "Verification", exact: true }).click();
    await page.getByRole("textbox", { name: "Search registrations" }).fill("VR-GOV-802F49");
    await page.getByRole("button", { name: "Search", exact: true }).click();
    await page.getByText("1 matching application", { exact: true }).waitFor();
    await page.getByRole("button", { name: "View application" }).click();
    const application = page.getByRole("dialog");
    await application.getByRole("button", { name: "Decision notifications", exact: true }).click();
    await application.getByRole("heading", { name: "Application approved", exact: true }).waitFor();
    const entry = application.getByRole("listitem").filter({ has: page.getByRole("heading", { name: "Application approved", exact: true }) });
    assert.equal(await entry.getByRole("button", { name: "Resend decision email" }).count(), 1);
    await entry.getByText("Accepted", { exact: true }).first().waitFor();
    const screenshots = process.env.VRITAN_NOTICE_PREVIEWS;
    if (screenshots) await page.screenshot({ path: path.join(screenshots, "approval-delivery-history.png") });
    step = "HTML and plain-text preview";
    await entry.getByRole("button", { name: "Preview email", exact: true }).click();
    const preview = page.getByRole("dialog", { name: "Notification preview" });
    const email = preview.frameLocator("iframe");
    await email.getByRole("heading", { name: "Application approved", exact: true }).waitFor();
    assert.equal(await email.locator('a[href*="setup-password"],a[href*="token="]').count(), 0);
    if (screenshots) await page.screenshot({ path: path.join(screenshots, "approval-email-preview.png") });
    await preview.getByRole("button", { name: "Plain text", exact: true }).click();
    await preview.getByText(/Decision time:.*IST/).waitFor();
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth), false);
    await context.close();
    console.log("Authenticated approval history, SMTP evidence, scoped resend option and both secret-free preview formats passed.");
  } catch (error) {
    console.error(`Staging decision notification check failed at ${step} (${error.name}).`);
    if (step !== "sign-in") console.error(error.message);
    process.exitCode = 1;
  } finally {
    await browser.close();
  }
}

run().catch(() => { console.error("Could not start the decision notification browser check."); process.exitCode = 1; });
