const assert = require("node:assert/strict");
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || "playwright");

async function main() {
  const origin = process.env.VRITAN_IDENTITY_WEB;
  if (!origin?.startsWith("http://127.0.0.1:")) throw new Error("Use the isolated loopback frontend.");
  const browser = await chromium.launch({ executablePath: process.env.CHROME_EXECUTABLE, headless: true,
    args: ["--disable-background-networking"] });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    await page.route("**/*", (route) => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
    await page.goto(`${origin}/account`);
    await page.getByLabel("Email or Vritan ID", { exact: true }).fill("identity-browser@example.com");
    await page.getByLabel("Password", { exact: true }).fill(process.env.VRITAN_IDENTITY_BROWSER_PASSWORD);
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await page.getByRole("heading", { name: "Doctor", exact: true }).waitFor();
    await page.getByLabel("Add a stakeholder role").selectOption("patient");
    await page.getByRole("button", { name: "Continue", exact: true }).click();
    await page.getByRole("heading", { name: "Patient application" }).waitFor();
    await page.getByLabel("Full name").fill("Browser Fixture Patient");
    await page.getByRole("button", { name: "Save draft" }).click();
    await page.getByText("Details saved.", { exact: false }).waitFor();
    await page.getByRole("link", { name: "Back to your account" }).click();
    await page.getByRole("link", { name: "Resume Patient application" }).click();
    await page.getByLabel("Date of birth").waitFor();
    assert.equal(await page.getByLabel("Full name").inputValue(), "Browser Fixture Patient");
    await page.getByLabel("Mobile number").fill("12025550163");
    await page.getByRole("button", { name: "Send verification code" }).click();
    await page.getByLabel("SMS verification code").fill(process.env.VRITAN_OFFLINE_PATIENT_CODE);
    await page.getByRole("button", { name: "Verify phone" }).click();
    await page.getByText("Phone verified.", { exact: true }).waitFor();
    await page.getByLabel("Date of birth").fill("1991-03-22");
    await page.getByLabel("Gender", { exact: true }).selectOption("Other");
    await page.getByLabel("PIN code").fill("500001");
    await page.getByLabel("State", { exact: true }).fill("Telangana");
    await page.getByLabel("District", { exact: true }).fill("Hyderabad");
    await page.getByLabel("City or village").fill("Hyderabad");
    await page.getByLabel("I accept the terms of service").check();
    await page.getByLabel("I accept the privacy policy").check();
    await page.getByLabel("I consent to medical record storage").check();
    await page.getByRole("button", { name: "Submit application" }).click();
    await page.waitForURL("**/account");
    await page.getByRole("heading", { name: "Patient", exact: true }).waitFor();
    await page.getByRole("article").filter({ has: page.getByRole("heading", { name: "Doctor", exact: true }) })
      .getByRole("button", { name: "Open workspace" }).click();
    await page.waitForURL(/\/doctor(?:\/|$)/);
    await page.goto(`${origin}/account`);
    await page.getByRole("article").filter({ has: page.getByRole("heading", { name: "Patient", exact: true }) })
      .getByRole("button", { name: "Open workspace" }).click();
    await page.waitForURL(/\/dashboard(?:\/|$)/);
    await page.reload();
    assert.equal(await page.evaluate(() => JSON.parse(localStorage.getItem("medilocker_user")).role), "patient");
    await page.goto(`${origin}/account`);
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByRole("heading", { name: "Roles and applications" }).waitFor();
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    await Promise.all([
      page.waitForResponse((response) => response.url().endsWith("/account/logout") && response.status() === 204),
      page.getByRole("button", { name: "Sign out" }).click(),
    ]);
    await page.waitForURL("**/login");
    assert.equal(await page.evaluate(() => localStorage.getItem("vritan_account_token")), null);
    console.log("Chrome verified password sign-in, draft resume, offline phone proof, patient enrollment, workspace switching, reload, responsive layout and logout.");
  } finally {
    await browser.close();
  }
}

main().catch((error) => { console.error(error.message); process.exitCode = 1; });
