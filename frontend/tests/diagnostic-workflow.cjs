// Run against a disposable FastAPI fixture. Fixture settings arrive on stdin.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || "playwright");

async function walkthrough() {
  const fixture = JSON.parse(fs.readFileSync(0, "utf8"));
  const origin = new URL(fixture.url);
  assert.equal(origin.hostname, "127.0.0.1");
  assert.equal(origin.protocol, "http:");
  assert(Number(origin.port) >= 20000);
  const browser = await chromium.launch({
    executablePath: process.env.CHROME_EXECUTABLE,
    headless: true,
  });
  let step = "open browser";
  try {
    async function pageFor(role) {
      const context = await browser.newContext({ acceptDownloads: true });
      await context.route("**/*", (route) => {
        const url = new URL(route.request().url());
        return url.origin === origin.origin ? route.continue() : route.abort();
      });
      await context.addInitScript(({ token, user }) => {
        localStorage.setItem("medilocker_token", token);
        localStorage.setItem("medilocker_user", JSON.stringify(user));
      }, fixture.accounts[role]);
      const page = await context.newPage();
      page.setDefaultTimeout(10000);
      return page;
    }

    step = "branch request and laboratory affiliation acceptance";
    const branch = await pageFor("branch");
    await branch.goto(origin + "branch-admin/dashboard");
    await branch.waitForURL((url) => url.pathname === "/hospital/dashboard");
    await branch.getByRole("heading", { name: "Hospital Portal" }).waitFor();
    const affiliations = branch.getByRole("region", { name: "Branch laboratory affiliations" });
    await affiliations.getByRole("button", { name: "Manage branch affiliations" }).click();
    await affiliations.getByLabel("Laboratory for affiliation").selectOption(String(fixture.foreignLaboratory));
    await affiliations.getByRole("button", { name: "Request affiliation" }).click();
    await affiliations.getByText(/· Pending$/).waitFor();
    const other = await pageFor("otherLab");
    await other.goto(origin + "lab/queue");
    const otherAffiliations = other.getByRole("region", { name: "Laboratory affiliation requests" });
    await otherAffiliations.getByRole("button", { name: "View affiliation requests" }).click();
    await otherAffiliations.getByRole("button", { name: "Accept affiliation" }).click();
    await otherAffiliations.getByText(/· Active$/).waitFor();

    step = "doctor can select the newly affiliated laboratory";
    const doctor = await pageFor("doctor");
    await doctor.goto(origin + "doctor/consultation/" + fixture.appointment);
    const diagnostic = doctor.getByRole("region", { name: "Consultation diagnostics" });
    await diagnostic.getByLabel("Laboratory").selectOption(String(fixture.foreignLaboratory));
    step = "doctor submits a diagnostic order";
    await diagnostic.getByLabel("Laboratory").selectOption({ label: "Synthetic laboratory" });
    await diagnostic.getByLabel("Test names, one per line").fill("Browser test panel");
    await diagnostic.getByRole("button", { name: "Send diagnostic order" }).click();
    await diagnostic.getByText("Browser test panel").waitFor();

    step = "other laboratory queue isolation";
    await other.getByText("No diagnostic orders in this view.").waitFor();
    assert.equal(await other.getByText("Browser test panel").count(), 0);

    step = "sample collection, processing and private report upload";
    const lab = await pageFor("lab");
    await lab.goto(origin + "lab/queue");
    const labOrder = lab.getByRole("article").filter({ hasText: "Browser test panel" });
    await labOrder.getByRole("button", { name: "Accept order" }).click();
    await labOrder.getByLabel("Sample type").fill("Blood");
    await labOrder.getByRole("button", { name: "Record collection" }).click();
    await labOrder.getByRole("button", { name: "Start processing" }).click();
    await labOrder.getByLabel("Completed report").setInputFiles({
      name: "synthetic-report.pdf", mimeType: "application/pdf",
      buffer: Buffer.from("%PDF-1.4\n% Synthetic browser report\n"),
    });
    await labOrder.getByRole("button", { name: "Upload completed report" }).click();
    await labOrder.getByText("Completed", { exact: true }).waitFor();

    step = "structured draft and laboratory review";
    await labOrder.getByRole("button", { name: "Open structured results" }).click();
    await labOrder.getByLabel("Parameter name").fill("Browser concentration");
    await labOrder.getByLabel("Result value").fill("4.125");
    await labOrder.getByLabel("Unit", { exact: true }).fill("synthetic units");
    await labOrder.getByLabel("Reference low").fill("1");
    await labOrder.getByLabel("Reference high").fill("4");
    await labOrder.getByLabel("Value source").selectOption("ai_extracted");
    await labOrder.getByLabel("Uncertain extraction").check();
    await labOrder.getByRole("button", { name: "Save result draft" }).click();
    await labOrder.getByLabel("I reviewed all AI-extracted values against the original report").waitFor();
    assert(await labOrder.getByRole("button", { name: "Finalize results" }).isDisabled());

    step = "patient draft isolation and finalized result access";
    const patient = await pageFor("patient");
    await patient.goto(origin + "dashboard/diagnostics");
    const patientOrder = patient.getByRole("article").filter({ hasText: "Browser test panel" });
    await patientOrder.getByText("Completed", { exact: true }).waitFor();
    await patientOrder.getByRole("button", { name: "View structured results" }).click();
    await patientOrder.getByText("No structured results have been finalized yet.").waitFor();
    await labOrder.getByLabel("I reviewed all AI-extracted values against the original report").check();
    await labOrder.getByRole("button", { name: "Finalize results" }).click();
    await labOrder.getByText(/Finalized · Version 1/).waitFor();
    await patientOrder.getByRole("button", { name: "Refresh results" }).click();
    await patientOrder.getByText("High", { exact: true }).waitFor();
    await patientOrder.getByText("AI-extracted · initially uncertain", { exact: true }).waitFor();

    step = "structured correction, version history and original download";
    await labOrder.getByRole("button", { name: "Start correction" }).click();
    await labOrder.getByLabel(/Correction reason/).fill("Confirmed the original report value.");
    await labOrder.getByLabel("Result value").fill("3.5");
    await labOrder.getByRole("button", { name: "Save result draft" }).click();
    await labOrder.getByLabel("I reviewed all AI-extracted values against the original report").check();
    await labOrder.getByRole("button", { name: "Finalize results" }).click();
    await labOrder.getByText(/Finalized · Version 2/).waitFor();
    await patientOrder.getByRole("button", { name: "Refresh results" }).click();
    await patientOrder.getByText("Previous version 1", { exact: true }).click();
    await patientOrder.getByText("4.125 synthetic units", { exact: true }).waitFor();
    await patientOrder.getByText("3.5 synthetic units", { exact: true }).waitFor();
    const download = patient.waitForEvent("download", { timeout: 10000 });
    await patientOrder.getByRole("button", { name: "Download report" }).click();
    const report = await download;
    assert.equal(report.suggestedFilename(), "diagnostic-report.pdf");
    assert((await fs.promises.readFile(await report.path())).toString().includes("Synthetic browser report"));
    await diagnostic.getByRole("button", { name: "Compare results over time" }).click();
    await diagnostic.getByText("3.5 synthetic units", { exact: true }).waitFor();
    await patient.goto(origin + "dashboard/prescriptions");
    await patient.getByText("No prescriptions found yet.").waitFor();
    await lab.goto(origin + "lab/dashboard");
    await lab.getByText("Completed 1", { exact: true }).waitFor();

    step = "laboratory queue refresh";
    await lab.goto(origin + "lab/queue");
    await labOrder.waitFor();
    const [queueResponse] = await Promise.all([
      lab.waitForResponse((response) => new URL(response.url()).pathname === "/api/v1/laboratory/queue"),
      lab.getByRole("button", { name: "Refresh", exact: true }).click(),
    ]);
    assert.equal(queueResponse.status(), 200);
    const queue = await queueResponse.json();
    assert.equal(queue.counts.Completed, 1);
    step = "laboratory queue status filter";
    const statuses = lab.getByLabel("Order statuses");
    await statuses.getByRole("button", { name: /^Ordered \(/ }).click();
    await lab.getByText("No diagnostic orders in this view.").waitFor();
    await statuses.getByRole("button", { name: /^Completed \(/ }).click();
    await labOrder.waitFor();
    console.log("Passed laboratory queue refresh and status filters against the completed order.");

    step = "hospital and branch operations";
    const hospital = await pageFor("hospital");
    await hospital.goto(origin + "org-admin/laboratories");
    await hospital.getByRole("cell", { name: "Synthetic laboratory" }).waitFor();
    await hospital.getByText("Completed 1", { exact: true }).waitFor();
    await branch.reload();
    await branch.getByText("Active affiliated doctors").waitFor();
    await branch.getByText("Completed 1", { exact: true }).waitFor();
    console.log("Passed branch affiliation acceptance, doctor ordering, lab review and correction, patient result history, original downloads, and doctor comparison.");
  } catch (error) {
    console.error(`Browser verification failed during ${step} (${error.name}).`);
    process.exitCode = 1;
  } finally {
    await browser.close();
  }
}

walkthrough().catch((error) => {
  console.error(`Browser fixture could not start (${error.name}).`);
  process.exitCode = 1;
});
