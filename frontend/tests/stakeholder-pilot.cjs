// Local pilot. Synthetic credentials are supplied by the isolated pytest fixture on stdin.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || "playwright");

async function run() {
  const fixture = JSON.parse(fs.readFileSync(0, "utf8"));
  const origin = new URL(fixture.url);
  assert.equal(origin.hostname, "127.0.0.1");
  assert(Number(origin.port) >= 20000);
  const browser = await chromium.launch({ executablePath: process.env.CHROME_EXECUTABLE, headless: true });
  const viewport = process.env.VRITAN_BROWSER_VIEWPORT === "mobile"
    ? { width: 390, height: 844 }
    : { width: 1440, height: 900 };
  let step = "initialize pilot";

  async function session(patient) {
    const context = await browser.newContext({ viewport });
    await context.route("**/*", (route) => new URL(route.request().url()).origin === origin.origin ? route.continue() : route.abort());
    if (patient) await context.addInitScript(({ token, user }) => {
      localStorage.setItem("medilocker_token", token);
      localStorage.setItem("medilocker_user", JSON.stringify(user));
    }, fixture.accounts.patient);
    const page = await context.newPage();
    page.setDefaultTimeout(12000);
    return page;
  }

  async function headers(page) {
    const token = await page.evaluate(() => localStorage.getItem("medilocker_token"));
    assert(token);
    return { Authorization: "Bearer " + token };
  }

  async function api(page, path, options = {}, expected = 200) {
    const response = await page.request.fetch(origin.origin + path, { ...options, headers: await headers(page) });
    assert.equal(response.status(), expected, `${options.method || "GET"} ${path.split("?")[0]} returned ${response.status()}`);
    return response;
  }

  async function login(role, loginRole, destination) {
    const page = await session();
    const account = fixture.credentials[role];
    await page.goto(origin + "login/" + loginRole);
    await page.locator('form input[type="text"]').first().fill(account.email);
    await page.getByPlaceholder("Account Password").fill(account.password);
    await page.getByRole("button", { name: /Sign In to/ }).click();
    await page.waitForURL((url) => url.pathname === destination);
    return page;
  }

  try {
    step = "super-admin sign-in";
    const admin = await session();
    await admin.goto(origin + "admin/login");
    await admin.getByPlaceholder("Admin email").fill(fixture.credentials.admin.email);
    await admin.getByPlaceholder("Password", { exact: true }).fill(fixture.credentials.admin.password);
    await admin.getByRole("button", { name: "Login", exact: true }).click();
    await admin.waitForURL((url) => ["/admin", "/admin/verification"].includes(url.pathname));
    step = "governance overview";
    await admin.getByRole("heading", { name: "Governance overview" }).waitFor();
    const governance = await (await api(admin, "/admin/governance/dashboard")).json();
    assert(governance.statistics.doctors > 0);
    step = "governance stakeholder navigation";
    await admin.getByRole("button", { name: "Stakeholders", exact: true }).click();
    await admin.getByRole("heading", { name: "Stakeholder accounts" }).waitFor();
    step = "governance stakeholder role filter";
    const [filteredAccounts] = await Promise.all([
      admin.waitForResponse((response) => {
        const url = new URL(response.url());
        return url.pathname === "/admin/governance/accounts" && url.searchParams.get("role") === "doctor";
      }),
      admin.getByRole("combobox", { name: "Role", exact: true }).selectOption("doctor"),
    ]);
    assert.equal(filteredAccounts.status(), 200);
    assert((await filteredAccounts.json()).items.some((entry) => entry.role === "doctor"));
    step = "filtered stakeholder results";
    await admin.getByRole("table").waitFor();
    step = "governance system health";
    await admin.getByRole("button", { name: "System health", exact: true }).click();
    await admin.getByRole("heading", { name: "Integration Health & Staging Controls" }).waitFor();
    assert.deepEqual(await (await api(admin, "/admin/governance/health")).json(), { api: "healthy", database: "healthy" });
    step = "doctor and laboratory approval";
    const awaitingDoctor = await admin.request.post(origin + "login", {
      data: { identifier: fixture.credentials.doctor.email, password: fixture.credentials.doctor.password },
    });
    assert.equal(awaitingDoctor.status(), 403);
    const awaitingLab = await admin.request.post(origin + "lab/login", {
      data: { email: fixture.credentials.lab_tech.email, password: fixture.credentials.lab_tech.password },
    });
    assert.equal(awaitingLab.status(), 403);
    await admin.getByRole("button", { name: "Verification", exact: true }).click();
    const candidate = (await (await api(admin, "/admin/governance/verification?kind=doctor")).json()).items
      .find((item) => item.id === fixture.credentials.doctor.id);
    assert(candidate?.name);
    step = "locate the pending doctor by unique registration email";
    await admin.getByLabel("Search registrations").fill(fixture.credentials.doctor.email);
    await admin.getByRole("button", { name: "Search", exact: true }).click();
    const doctorRow = admin.getByRole("listitem").filter({
      has: admin.getByText(fixture.credentials.doctor.email, { exact: true }),
    });
    await doctorRow.getByText(candidate.name, { exact: true }).waitFor();
    step = "open the pending doctor application";
    const [details] = await Promise.all([
      admin.waitForResponse((response) => new URL(response.url()).pathname
        === "/admin/governance/registrations/doctor/" + fixture.credentials.doctor.id),
      doctorRow.getByRole("button", { name: "View application", exact: true }).click(),
    ]);
    assert.equal(details.status(), 200);
    assert((await details.json()).application.actions.APPROVE.includes("eligibility_verified"));
    const application = admin.getByRole("dialog");
    await application.getByRole("combobox", { name: /^Review decision\b/ }).selectOption("APPROVE");
    await application.getByRole("combobox", { name: /^Reason\b/ }).selectOption("eligibility_verified");
    step = "record the synthetic doctor approval";
    const [decision] = await Promise.all([
      admin.waitForResponse((response) => {
        const endpoint = new URL(response.url());
        return endpoint.pathname === "/admin/organizations/doctor/" + fixture.credentials.doctor.id + "/action"
          && response.request().method() === "POST";
      }),
      application.getByRole("button", { name: "Record decision", exact: true }).click(),
    ]);
    assert.equal(decision.status(), 200);
    await application.getByText(/^Decision saved\./).waitFor();
    await admin.keyboard.press("Escape");
    await application.waitFor({ state: "hidden" });
    await api(admin, `/admin/organizations/lab/${fixture.laboratoryId}/action`, { method: "POST", data: { action: "APPROVE", reason: "eligibility_verified" } });
    await api(admin, "/admin/audit-logs");
    await admin.getByRole("button", { name: "Audit log", exact: true }).click();
    await admin.getByLabel("Category", { exact: true }).selectOption("verification");
    await admin.getByText("Verification doctor approve", { exact: true }).waitFor();

    step = "doctor navigation and approved API access";
    const doctor = await login("doctor", "doctor", "/doctor");
    await api(doctor, "/doctor/me");
    step = "laboratory navigation and approved API access";
    const lab = await login("lab_tech", "lab_tech", "/lab/dashboard");
    await api(lab, "/lab/me");
    step = "pharmacy navigation and authorized queue";
    const pharmacy = await login("pharmacy", "pharmacy", "/pharmacy/dashboard");
    await api(pharmacy, "/api/v1/pharmacy/queue");
    step = "hospital representative sign-in and legacy dashboard redirect";
    const hospital = await login("hospital", "hospital", "/hospital/dashboard");
    await hospital.goto(origin + "org-admin/dashboard");
    await hospital.waitForURL((url) => url.pathname === "/hospital/dashboard");
    await hospital.getByRole("heading", { name: "Hospital Portal" }).waitFor();
    const organizationId = await hospital.evaluate(() => JSON.parse(localStorage.getItem("medilocker_user")).organization_id);
    assert.equal(organizationId, fixture.accounts.hospital.user.organization_id);
    await api(hospital, `/api/v1/organizations/${organizationId}/diagnostic-overview`);
    step = "branch administrator sign-in to Hospital Portal";
    const branch = await login("branch", "hospital", "/hospital/dashboard");
    await branch.getByRole("heading", { name: "Hospital Portal" }).waitFor();
    step = "opening Hospital Portal navigation on mobile";
    await branch.setViewportSize({ width: 390, height: 844 });
    await branch.getByRole("button", { name: "Hospital menu" }).click();
    await branch.getByRole("button", { name: "Branches", exact: true }).click();
    step = "displaying only the assigned branch and its actions";
    await branch.getByRole("heading", { name: "Branch Management" }).waitFor();
    await branch.getByRole("button", { name: "Edit Location" }).waitFor();
    assert.equal(await branch.getByRole("button", { name: /Create Branch/ }).count(), 0);
    assert.equal(await branch.getByRole("button", { name: "Edit Location" }).count(), 1);
    await api(branch, "/api/v1/organizations/my/branch-operations");
    await api(branch, "/admin/audit-logs", {}, 403);
    console.log("Passed Hospital Portal sign-in, legacy redirect, and branch-scoped mobile navigation.");
    step = "government navigation and medical record denial";
    const government = await login("government", "government", "/government/dashboard");
    await government.getByRole("heading", { name: "Public Health Overview" }).waitFor();
    await government.getByText(/NOT A REAL OUTBREAK/).first().waitFor();
    await government.getByRole("link", { name: /Geographical Surveillance/ }).click();
    await government.waitForURL((url) => url.pathname === "/government/surveillance");
    step = "government treatment filter and synthetic warning";
    const [treatment] = await Promise.all([
      government.waitForResponse((response) => {
        const url = new URL(response.url());
        return url.pathname === "/api/v1/government/surveillance/overview"
          && url.searchParams.get("dimension") === "treatment";
      }),
      government.getByRole("button", { name: /Treatment Facility/ }).click(),
    ]);
    assert.equal(treatment.status(), 200);
    const treatmentData = await treatment.json();
    assert.equal(treatmentData.synthetic_warning, "SYNTHETIC DEMONSTRATION — NOT A REAL OUTBREAK");
    assert(treatmentData.minimum_cohort >= 5);
    assert.equal(await government.getByRole("button", { name: "Load 449 Nipah" }).count(), 0);
    console.log("Passed government treatment filter, aggregate response and synthetic reporting warning.");

    step = "patient document upload, private delivery, and authorized doctor access";
    const patient = await session(true);
    await patient.goto(origin + "dashboard/records");
    const patientPdf = Buffer.from(fixture.patientPdf, "base64");
    const record = await (await api(patient, "/records/upload", {
      method: "POST", multipart: {
        record_type: "report",
        file: { name: "synthetic-pilot.pdf", mimeType: "application/pdf", buffer: patientPdf },
      },
    })).json();
    assert(record.file_url.startsWith("/records/"));
    const privateFile = await api(patient, record.file_url);
    assert.match(privateFile.headers()["cache-control"], /private.*no-store/);
    assert.deepEqual(await privateFile.body(), patientPdf);
    assert.equal((await patient.request.get(origin.origin + record.file_url)).status(), 401);
    assert.equal((await patient.request.get(origin + "uploads/" + encodeURIComponent(record.original_filename))).status(), 404);
    await api(government, record.file_url, {}, 403);
    await api(admin, record.file_url, {}, 403);
    await api(doctor, record.file_url);
    await api(doctor, `/records/${record.id}/extraction-review`, {
      method: "PUT", data: { revision: 0, fields: [{ key: "lab.hemoglobin.value", value: "13.4" }] },
    }, 403);
    step = "uploaded patient evidence payload";
    const extracted = record.ai_structured_data?.extraction_evidence?.fields;
    assert(extracted?.some((field) => field.key === "lab.hemoglobin.value" && field.value === "13.4"));
    step = "open the uploaded patient evidence panel";
    await patient.reload();
    await patient.getByRole("button", { name: /reports/i }).click();
    const card = patient.locator(`article[data-record-reference="${record.file_url}"]`);
    const panel = card.getByText("How is confidence calculated?", { exact: true });
    await panel.click();
    await card.getByText("Extracted value · 13.4", { exact: false }).waitFor();
    step = "edit the extracted field";
    await card.getByRole("button", { name: "Edit and confirm fields" }).click();
    await card.getByRole("textbox", { name: "Confirm or correct Hemoglobin / Value" }).fill("13.40");
    step = "save the audited extraction correction";
    const [submitted] = await Promise.all([
      patient.waitForResponse((response) => response.url().endsWith(`/records/${record.id}/extraction-review`)
        && response.request().method() === "PUT"),
      card.getByRole("button", { name: "Save patient review", exact: true }).click(),
    ]);
    assert.equal(submitted.status(), 200);
    const records = await (await api(patient, "/patient/records")).json();
    const reviewed = records.find((entry) => entry.id === record.id).ai_structured_data.extraction_evidence;
    assert.equal(reviewed.review_status, "patient_confirmed");
    const hemoglobin = reviewed.fields.find((field) => field.key === "lab.hemoglobin.value");
    assert.equal(hemoglobin.value, "13.4");
    assert.equal(hemoglobin.reviewed_value, "13.40");
    assert.equal(await patient.getByText("VRITAN Staging — Demonstration & Manual QA Environment").count(), 0);
    if (process.env.VRITAN_EVIDENCE_SCREENSHOT) await patient.screenshot({ path: process.env.VRITAN_EVIDENCE_SCREENSHOT });
    const logs = await (await api(admin, "/admin/audit-logs")).json();
    assert(logs.some((entry) => entry.event_type === "document_upload" && entry.entity_id === String(record.id)),
      "The upload must be associated with its medical record in the audit log.");
    assert(logs.some((entry) => entry.event_type === "verification_doctor_approve"),
      "The doctor approval must be audited.");
    assert(logs.some((entry) => entry.event_type === "verification_lab_approve"),
      "The laboratory approval must be audited.");
    step = "check approval notice and synthetic recipient policy";
    const noticeUrl = "/admin/governance/registrations/doctor/" + fixture.credentials.doctor.id + "/notices";
    const notices = (await (await api(admin, noticeUrl)).json()).notices;
    const approvalNotice = notices.find((notice) => notice.event === "approved");
    assert(approvalNotice, "The approval must create a durable notice.");
    assert.equal(approvalNotice.email_status, "blocked");
    assert(approvalNotice.attempts.some((attempt) => attempt.recipient_policy === "blocked"
      && attempt.failure_reason === "reserved_recipient" && attempt.smtp_status === "not_attempted"
      && !attempt.inbox_confirmed_at), "The synthetic recipient must be blocked before transport.");

    step = "prescription finalization, scanned QR verification, and pharmacy dispensing";
    const rx = await (await api(doctor, "/prescriptions/finalize", {
      method: "POST", data: {
        appointment_id: fixture.appointment, diagnosis: "Synthetic pilot condition", request_id: crypto.randomUUID(),
        medicines: [{ name: "Pilot Medicine", dosage: "10 mg", quantity: 4, frequency: "Once daily", duration: "4 days" }],
      },
    })).json();
    const verification = rx.verification.verification_id;
    const qrImage = await api(doctor, "/prescriptions/verify/image?prescription_id=" + rx.id);
    assert.match(qrImage.headers()["content-type"], /image\/png/);
    assert.match(qrImage.headers()["cache-control"], /private.*no-store/);
    step = "pharmacy QR verification form";
    await pharmacy.getByLabel("QR token or verification link").fill(verification);
    const [verificationResponse] = await Promise.all([
      pharmacy.waitForResponse((response) => new URL(response.url()).pathname === "/prescriptions/verify/" + verification),
      pharmacy.getByRole("button", { name: "Verify", exact: true }).click(),
    ]);
    assert.equal(verificationResponse.status(), 200);
    assert.equal((await verificationResponse.json()).valid, true);
    await pharmacy.getByText("Prescription verified", { exact: true }).waitFor();
    step = "pharmacy prescription claim form";
    await api(pharmacy, "/api/v1/pharmacy/inventory/batches", {
      method: "POST", data: { medicine_name: "Pilot Medicine", strength: "10 mg", batch_number: "STAGE-1",
        expires_on: new Date(Date.now() + 10 * 86400000).toISOString().slice(0, 10), quantity: 4 },
    });
    const [claimResponse] = await Promise.all([
      pharmacy.waitForResponse((response) => new URL(response.url()).pathname === "/api/v1/pharmacy/orders/claim"
        && response.request().method() === "POST"),
      pharmacy.getByRole("button", { name: "Add to pharmacy queue", exact: true }).click(),
    ]);
    assert.equal(claimResponse.status(), 200);
    const order = await claimResponse.json();
    const dispense = `/api/v1/pharmacy/orders/${order.data.order_uid}/dispense`;
    step = "pharmacy dispensing form";
    await pharmacy.getByLabel("Quantity to confirm").fill("4");
    const [dispenseResponse] = await Promise.all([
      pharmacy.waitForResponse((response) => new URL(response.url()).pathname === dispense
        && response.request().method() === "POST"),
      pharmacy.getByRole("button", { name: "Confirm dispensing", exact: true }).click(),
    ]);
    assert.equal(dispenseResponse.status(), 200);
    const confirm = dispenseResponse.request().postDataJSON();
    assert.equal(confirm.quantities[order.data.items[0].id], 4);
    const receipt = await dispenseResponse.json();
    step = "pharmacy dispensed state and replay";
    await pharmacy.getByText(/^4 \/ 4 dispensed\b/).waitFor();
    const replay = await (await api(pharmacy, dispense, { method: "POST", data: confirm })).json();
    assert.deepEqual(receipt.data, replay.data);
    await api(pharmacy, dispense, { method: "POST", data: { ...confirm, request_id: crypto.randomUUID() } }, 409);
    console.log("Passed pharmacy QR form, claim and dispense controls, stock-backed state and idempotency.");

    step = "WebSocket authentication and protocol echo";
    const checkSockets = await patient.evaluate(async () => {
      const url = new URL("/voice/ws", location.href);
      url.protocol = "ws:";
      const token = localStorage.getItem("medilocker_token");
      function connect(protocols) {
        return new Promise((resolve) => {
          const socket = new WebSocket(url, protocols);
          let opened = false;
          const timer = setTimeout(() => { socket.close(); resolve({ type: "timeout", opened }); }, 5000);
          socket.onopen = () => { opened = true; };
          socket.onmessage = (event) => {
            clearTimeout(timer);
            resolve({ protocol: socket.protocol, type: JSON.parse(event.data).type });
            socket.close();
          };
          socket.onclose = () => { clearTimeout(timer); resolve({ type: "closed", opened }); };
        });
      }
      return [await connect(["vritan.voice", token]), await connect(["vritan.voice", "invalid"]), await connect([])];
    });
    const [validSocket, invalidSocket, missingSocket] = checkSockets;
    assert.equal(validSocket?.type, "SPEAKING", `Authenticated WebSocket returned ${validSocket?.type ?? "no message"}`);
    assert.equal(validSocket.protocol === "vritan.voice", true, "Authenticated WebSocket selected an unexpected protocol");
    assert.equal(invalidSocket?.type, "ERROR", `Invalid WebSocket token returned ${invalidSocket?.type ?? "no message"}`);
    assert.equal(invalidSocket.protocol === "vritan.voice", true, "Rejected WebSocket selected an unexpected protocol");
    assert.deepEqual(missingSocket, { type: "closed", opened: false }, "WebSocket accepted a request without a token");

    step = "patient consent revocation and renewed document denial";
    const requests = await (await api(patient, "/patient/access-requests")).json();
    const consent = requests.find((entry) => entry.id === fixture.consent);
    assert.equal(consent?.status, "approved");
    await patient.goto(origin + "dashboard");
    const grant = patient.locator("div").filter({ has: patient.getByText(consent.doctor_name, { exact: true }),
      hasText: "Revoke access" });
    const revoke = grant.last().getByRole("button", { name: "Revoke access" });
    await revoke.click();
    await patient.getByText("Access revoked.", { exact: true }).waitFor();
    await api(doctor, record.file_url, {}, 403);
    const refreshed = await (await api(patient, "/patient/access-requests")).json();
    assert.equal(refreshed.find((entry) => entry.id === fixture.consent)?.status, "revoked");
    step = "doctor creates independent and branch schedules";
    const [scopesResponse] = await Promise.all([
      doctor.waitForResponse(response => new URL(response.url()).pathname === "/api/v1/doctor-schedule/scopes"),
      doctor.goto(origin + "doctor/schedule"),
    ]);
    assert.equal(scopesResponse.status(), 200);
    const validScopes = await scopesResponse.json();
    assert.equal(validScopes.independent, true);
    assert(validScopes.branches.some(entry => entry.id === fixture.branchId), "Primary branch required in clinician scope options");
    assert(validScopes.branches.some(entry => entry.id === fixture.siblingBranchId), "Sibling branch required in clinician scope options");
    const scope = doctor.getByLabel("Schedule location");
    const monday = doctor.getByRole("group", { name: "Monday" });
    const saveSchedule = (expected) => Promise.all([
      doctor.waitForResponse((response) =>
        new URL(response.url()).pathname === "/api/v1/doctor-schedule/availability"
        && response.request().method() === "PUT"),
      doctor.getByRole("button", { name: "Save Weekly Schedule" }).click(),
    ]).then(async ([response]) => {
      assert.equal(response.status(), expected);
      await doctor.getByRole(expected === 200 ? "status" : "alert").waitFor();
    });
    const addHours = async (location, start, end) => {
      step = "doctor selects a practice for a new schedule";
      await scope.selectOption(location);
      step = "doctor adds and fills a period";
      await monday.getByRole("button", { name: "Add Period" }).click();
      await monday.getByLabel("Start time 1").fill(start);
      await monday.getByLabel("End time 1").fill(end);
      step = "doctor submits a new weekly schedule";
      await saveSchedule(200);
    };
    await addHours("independent", "07:00", "08:00");
    await addHours(String(fixture.branchId), "09:00", "10:00");
    await addHours(String(fixture.siblingBranchId), "13:00", "14:00");

    step = "doctor edits one branch and rejects an invalid interval";
    await scope.selectOption(String(fixture.branchId));
    await monday.getByLabel("Start time 1").fill("12:00");
    await saveSchedule(422);
    const readHours = async (location, page = doctor, extra = "") => {
      const suffix = location ? "?branch_id=" + location + extra : "";
      return (await (await api(page, "/api/v1/doctor-schedule/availability" + suffix)).json()).availability;
    };
    assert.equal((await readHours(fixture.branchId))[0].start_time, "09:00");
    await monday.getByLabel("Start time 1").fill("11:00");
    await monday.getByLabel("End time 1").fill("12:00");
    await saveSchedule(200);
    assert.equal((await readHours(fixture.siblingBranchId))[0].start_time, "13:00");
    assert.equal((await readHours(null))[0].start_time, "07:00");

    step = "reload one branch, delete another and check branch permissions";
    await doctor.reload();
    await scope.selectOption(String(fixture.branchId));
    const loadedPeriod = monday.getByLabel("Start time 1");
    await loadedPeriod.waitFor();
    assert.equal(await loadedPeriod.inputValue(), "11:00");
    await scope.selectOption(String(fixture.siblingBranchId));
    await monday.getByRole("button", { name: "Remove Period" }).click();
    await saveSchedule(200);
    assert.deepEqual(await readHours(fixture.siblingBranchId), []);
    const clinicianQuery = "&doctor_id=" + fixture.credentials.doctor.id;
    assert.equal((await readHours(fixture.branchId, branch, clinicianQuery))[0].start_time, "11:00");
    await api(branch, "/api/v1/doctor-schedule/availability?branch_id=" + fixture.siblingBranchId + clinicianQuery, {}, 403);
    console.log("Passed clinician schedule creation, branch-scoped editing, invalid-interval feedback, reload, deletion and permission checks.");

    step = "patient notification preferences persist through reload";
    await patient.goto(origin + "dashboard/settings");
    const settings = patient.locator("#patient-main-content");
    const openNotifications = async () => {
      await settings.getByRole("button", { name: "Notifications", exact: true }).click();
      // Before the initial GET resolves, both boxes appear unchecked. Waiting
      // for the enabled form prevents uncheck() from succeeding prematurely.
      await settings.locator("fieldset:enabled").getByRole("button", {
        name: "Save Preferences", exact: true,
      }).waitFor();
    };
    await openNotifications();
    await settings.getByLabel("In-App Notifications").uncheck();
    await settings.getByLabel("Email Notifications").check();
    const [preferenceSave] = await Promise.all([
      patient.waitForResponse((response) => new URL(response.url()).pathname === "/api/v1/notification-preferences"
        && response.request().method() === "PATCH"),
      settings.getByRole("button", { name: "Save Preferences", exact: true }).click(),
    ]);
    assert.equal(preferenceSave.status(), 200, "Saving notification preferences failed");
    assert.deepEqual(preferenceSave.request().postDataJSON(), { channel_in_app: false, channel_email: true });
    await settings.getByRole("status").filter({ hasText: "Notification preferences saved." }).waitFor();
    await patient.reload();
    await openNotifications();
    const emailPreference = settings.getByLabel("Email Notifications");
    await emailPreference.waitFor({ state: "visible" });
    assert.equal(await emailPreference.isChecked(), true, "Email selection did not persist");
    assert.equal(await settings.getByLabel("In-App Notifications").isChecked(), false, "In-app selection did not persist");
    step = "patient preference failure and unavailable privacy controls";
    await patient.route("**/api/v1/notification-preferences", async route => {
      if (route.request().method() === "PATCH") {
        await route.fulfill({ status: 503, json: { detail: "Synthetic preference save failure" } });
      } else {
        await route.continue();
      }
    });
    await emailPreference.uncheck();
    await settings.getByRole("button", { name: "Save Preferences", exact: true }).click();
    await settings.getByRole("alert").filter({ hasText: "Synthetic preference save failure" }).waitFor();
    assert.equal((await (await api(patient, "/api/v1/notification-preferences")).json()).data.channel_email, true);
    await settings.getByRole("button", { name: "Privacy & Security", exact: true }).click();
    await settings.getByText("Profile visibility and analytics choices are unavailable.").waitFor();
    console.log("Passed notification preferences save, reload and failed-write handling. Privacy remains unavailable.");

    console.log("Pilot passed: seven password role sign-ins, seeded patient session, approvals and audit, private upload/download, QR dispensing and replay, WebSocket authentication, and consent revocation.");
  } catch (error) {
    const detail = error.code === "ERR_ASSERTION" || error.name === "TimeoutError"
      ? error.message.split(/\r?\n/)[0].replace(/vritan-rx-[\w-]+/g, "[redacted]")
      : error.name;
    console.error(`Stakeholder pilot failed during ${step} (${detail}).`);
    process.exitCode = 1;
  } finally {
    await browser.close();
  }
}

run().catch((error) => {
  console.error(`Stakeholder pilot could not start (${error.name}).`);
  process.exitCode = 1;
});
