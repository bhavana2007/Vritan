// Run against loopback staging. The authorized QA credential is supplied through stdin.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || "playwright");

const web = "http://127.0.0.1:5173";
const api = "http://127.0.0.1:8000";
const email = process.env.VRITAN_QUEUE_EMAIL || "gov-applicant@sample.org";
const id = process.env.VRITAN_QUEUE_ID || "VR-GOV-SAMPLE";

async function run() {
  const credentials = JSON.parse(fs.readFileSync(0, "utf8"));
  const browser = await chromium.launch({ executablePath: process.env.CHROME_EXECUTABLE, headless: true });
  const screenshots = process.env.VRITAN_QUEUE_SCREENSHOTS;
  if (screenshots) fs.mkdirSync(screenshots, { recursive: true });
  let step = "sign-in";
  try {
    for (const [layout, width, height] of [["desktop", 1440, 1000], ["mobile", 390, 844]]) {
      step = `${layout} sign-in`;
      const context = await browser.newContext({ viewport: { width, height }, isMobile: layout === "mobile",
        hasTouch: layout === "mobile", deviceScaleFactor: 1 });
      await context.route("**/*", (route) => [web, api].includes(new URL(route.request().url()).origin) ? route.continue() : route.abort());
      const page = await context.newPage();
      page.setDefaultTimeout(15000);
      await page.goto(web + "/admin/login");
      await page.getByPlaceholder("Admin email").fill(credentials.email);
      await page.getByPlaceholder("Password", { exact: true }).fill(credentials.password);
      await page.getByRole("button", { name: "Login", exact: true }).click();
      await page.waitForURL((url) => url.pathname !== "/admin/login");

      step = `${layout} all-stakeholder queue`;
      await page.getByRole("button", { name: "Verification", exact: true }).click();
      await page.getByRole("heading", { name: "Registration & verification" }).waitFor();
      if (layout === "desktop") {
        const next = page.getByRole("button", { name: "Next", exact: true });
        await next.click();
        await page.getByText(/^Page 2 of/).waitFor();
        await page.getByRole("button", { name: "Previous", exact: true }).click();
        await page.getByText(/^Page 1 of/).waitFor();
      }

      step = `${layout} email search`;
      await page.getByRole("textbox", { name: "Search registrations" }).fill(email);
      await page.getByRole("button", { name: "Search", exact: true }).click();
      await page.getByText("1 matching application", { exact: true }).waitFor();
      await page.getByText(id, { exact: true }).waitFor();
      await page.getByRole("listitem").filter({ hasText: id }).getByText("Pending admin approval", { exact: true }).waitFor();
      assert.equal(await page.getByRole("button", { name: "View application" }).count(), 1);
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1));
      if (screenshots) await page.screenshot({ path: path.join(screenshots, `registration-queue-${layout}.png`), fullPage: true });

      step = `${layout} detail and email history`;
      await page.getByRole("button", { name: "View application" }).click();
      const dialog = page.getByRole("dialog");
      await dialog.getByRole("navigation", { name: "Application details sections" }).waitFor();
      await dialog.getByText("Latest submission", { exact: true }).waitFor();
      await dialog.getByText("Last updated", { exact: true }).waitFor();
      await dialog.getByText("2 Dec 2026, 7:51 pm IST", { exact: true }).first().waitFor();
      if (screenshots && layout === "desktop") {
        await dialog.screenshot({ path: path.join(screenshots, "registration-application-details.png") });
      }
      await dialog.getByRole("button", { name: "Timeline", exact: true }).click();
      await dialog.getByText("Otp verified", { exact: true }).waitFor();
      await dialog.getByRole("button", { name: "Email delivery", exact: true }).click();
      await dialog.getByText("Accepted (historical)", { exact: true }).first().waitFor();
      assert.equal(await dialog.getByRole("button", { name: "Resend verification email" }).count(), 0);
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1));
      if (screenshots && layout === "desktop") {
        await page.screenshot({ path: path.join(screenshots, "registration-email-history.png"), fullPage: true });
      }
      await context.close();
      console.log(`${layout}: authenticated queue, exact email result, registration timeline, email history and viewport passed.`);
    }
  } catch (error) {
    console.error(`Registration queue browser check failed during ${step} (${error.name}).`);
    if (!step.includes("sign-in")) console.error(error.message);
    process.exitCode = 1;
  } finally {
    await browser.close();
  }
}

run().catch(() => { console.error("Could not start the registration queue browser check."); process.exitCode = 1; });
