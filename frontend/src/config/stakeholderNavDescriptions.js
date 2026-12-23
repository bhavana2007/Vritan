export const STAKEHOLDER_NAV_DESCRIPTIONS = {
  patient: {
    dashboard: {
      title: "Dashboard",
      description:
        "Your personal healthcare overview, bringing appointments, recent medical activity, and important updates together for easier care management.",
    },
    appointments: {
      title: "Appointments",
      description:
        "Book and manage healthcare appointments in one place, reducing scheduling difficulties and unnecessary hospital visits.",
    },
    locations: {
      title: "Care Locations",
      description:
        "Browse verified hospitals, clinics, laboratories, and pharmacies across the network to find trusted care nearby.",
    },
    records: {
      title: "Medical Records",
      description:
        "Access prescriptions, reports, and medical history securely, making health information easier to organize and share with authorized doctors.",
    },
    prescriptions: {
      title: "Prescriptions",
      description:
        "View active digital prescriptions, verify QR codes, and explore equivalent medicine alternatives to support safe, affordable treatment.",
    },
    diagnostics: {
      title: "Diagnostic Tests",
      description:
        "Track ordered laboratory tests and review completed diagnostic reports without needing repeated follow-up trips.",
    },
    profile: {
      title: "Profile",
      description:
        "Manage your personal health profile, emergency contacts, and demographic details so clinicians have accurate baseline information.",
    },
    settings: {
      title: "Settings",
      description:
        "Control account preferences, password security, and workspace access to keep your health portal safe and personalized.",
    },
    account: {
      title: "Account & Workspaces",
      description:
        "Switch between linked family profiles or stakeholder workspaces and manage your unified Vritan account.",
    },
  },
  doctor: {
    dashboard: {
      title: "Dashboard",
      description:
        "Track today's appointments, waiting queue, and pending consent requests at a glance to keep clinical workflows moving smoothly.",
    },
    schedule: {
      title: "My Schedule",
      description:
        "Configure weekly consultation hours, branch availability, and leave exceptions so patients only book valid open slots.",
    },
    appointments: {
      title: "Appointments",
      description:
        "Review scheduled visits, start active consultations, and complete encounters with structured clinical documentation.",
    },
    patients: {
      title: "Patients",
      description:
        "Search patients, request chart access, and review authorized medical histories to support informed decisions while maintaining patient consent.",
    },
    prescriptions: {
      title: "Prescriptions",
      description:
        "Create, sign, and manage digital prescriptions with structured dosages and QR verification for safer pharmacy fulfillment.",
    },
    analytics: {
      title: "Analytics",
      description:
        "Monitor consultation trends, common diagnoses, and follow-up completion rates to evaluate practice workload and outcomes.",
    },
    profile: {
      title: "Profile",
      description:
        "Maintain your verified clinician credentials, specialization, and clinic details shown to patients during discovery.",
    },
    settings: {
      title: "Settings",
      description:
        "Update account preferences and security settings to protect clinical access across your practice.",
    },
    account: {
      title: "Account & Workspaces",
      description:
        "Manage your Vritan identity and switch between authorized clinical, hospital, or administrative workspaces seamlessly.",
    },
  },
  hospital_admin: {
    dashboard: {
      title: "Dashboard",
      description:
        "Monitor hospital-wide activity, branch metrics, and operational summaries in one central command view for faster leadership decisions.",
    },
    doctors: {
      title: "Doctors",
      description:
        "Review affiliated clinicians, assign departments, and inspect schedules to maintain balanced specialty coverage across branches.",
    },
    departments: {
      title: "Departments",
      description:
        "Create and organize clinical departments so patients and staff can route appointments to the right specialty.",
    },
    branches: {
      title: "Branches",
      description:
        "Manage hospital locations and branch status to keep multi-site clinical operations structured and up to date.",
    },
    appointments: {
      title: "Appointments",
      description:
        "Oversee scheduled, confirmed, and completed visits across branches to identify bottlenecks and improve patient flow.",
    },
    patients: {
      title: "Patients",
      description:
        "View registered patient encounters across your organization while respecting role-based access and privacy boundaries.",
    },
    laboratories: {
      title: "Laboratories",
      description:
        "Track affiliated diagnostic laboratories and order activity to coordinate timely test turnaround across departments.",
    },
    pharmacy: {
      title: "Pharmacy",
      description:
        "Monitor connected pharmacies and prescription fulfillment activity to support seamless post-consultation medication access.",
    },
    "medical-records": {
      title: "Medical Records",
      description:
        "Review organization-level record counts and sharing status to verify clinical documentation completeness.",
    },
    analytics: {
      title: "Analytics",
      description:
        "Analyze appointment trends and department workload distribution to guide staffing and operational planning.",
    },
    settings: {
      title: "Settings",
      description:
        "Configure organization preferences, access policies, and administrative controls for your hospital management workspace.",
    },
    account: {
      title: "Account & Workspaces",
      description:
        "Switch between organization administration and other authorized Vritan workspaces using a single verified account.",
    },
  },
  lab_tech: {
    dashboard: {
      title: "Laboratory Analytics",
      description:
        "Monitor upload volumes, processing status, and recent diagnostic activity to keep laboratory turnaround times on track.",
    },
    queue: {
      title: "Diagnostic Order Queue",
      description:
        "Accept incoming test orders, update sample collection status, and release finalized results directly to patient and doctor charts.",
    },
    patients: {
      title: "Legacy Report Upload",
      description:
        "Search patients and upload existing diagnostic PDFs or scans so historical lab results are preserved in their records.",
    },
    history: {
      title: "Completed Reports",
      description:
        "Review previously finalized and released laboratory reports to maintain a clear audit trail of diagnostic outputs.",
    },
    profile: {
      title: "Profile",
      description:
        "Maintain your verified laboratory credentials and facility details for accurate diagnostic attribution.",
    },
    settings: {
      title: "Settings",
      description:
        "Manage laboratory account preferences, workflow defaults, and security settings for authorized technician access.",
    },
    account: {
      title: "Account & Workspaces",
      description:
        "Manage your Vritan account and switch between authorized laboratory diagnostics or personal workspaces.",
    },
  },
  pharmacist: {
    dashboard: {
      title: "Queue & Dispensing",
      description:
        "Verify prescriptions, manage dispensing progress, and maintain fulfillment records to improve medication safety and traceability.",
    },
    alternatives: {
      title: "Substitution Requests",
      description:
        "Review and approve or reject patient-consented brand substitution requests to ensure safe, affordable dispensing.",
    },
    inventory: {
      title: "Inventory Batches",
      description:
        "Record incoming medicine lots with batch numbers and expiry dates to track unexpired stock before dispensing.",
    },
    manual: {
      title: "Manual Prescription",
      description:
        "Log external paper or clinic prescriptions for pharmacist review so walk-in orders remain tracked and auditable.",
    },
    account: {
      title: "Account & Workspaces",
      description:
        "Manage your Vritan account and switch between pharmacy fulfillment and other authorized workspaces seamlessly.",
    },
  },
  government_authority: {
    dashboard: {
      title: "Overview",
      description:
        "View anonymized public health KPIs, switch datasets, and export aggregate reports for rapid situational awareness.",
    },
    surveillance: {
      title: "Geo Surveillance",
      description:
        "Explore aggregated regional health trends to identify potential disease clusters while protecting individual patient privacy.",
    },
    trends: {
      title: "Trends & Forecasts",
      description:
        "Analyze temporal disease progression, threshold rules, and statistical projections separately from confirmed case counts.",
    },
    outbreaks: {
      title: "Outbreak Response",
      description:
        "Investigate threshold alerts, assign response officers, and record human verification before any outbreak declaration.",
    },
    resources: {
      title: "Resources & Facilities",
      description:
        "Monitor verified branches, clinicians, diagnostic lab demand, and pharmacy stock to assess regional healthcare capacity.",
    },
    account: {
      title: "Account & Workspaces",
      description:
        "Manage your verified authority identity and switch between authorized public health or personal workspaces.",
    },
  },
  admin: {
    dashboard: {
      title: "Overview",
      description:
        "Inspect platform-wide stakeholder counts, pending verifications, and recent governance activity in one administrative summary.",
    },
    verification: {
      title: "Verification",
      description:
        "Review pending clinician, hospital, lab, pharmacy, and authority applications to ensure only verified entities operate.",
    },
    accounts: {
      title: "Stakeholders",
      description:
        "Search stakeholder accounts and manage suspension or reactivation actions to maintain platform trust and safety.",
    },
    organizations: {
      title: "Organizations",
      description:
        "Verify registered hospitals, branches, laboratories, and pharmacies across the Vritan healthcare network.",
    },
    audit: {
      title: "Audit log",
      description:
        "Inspect immutable governance and security event logs to support compliance reviews and incident investigations.",
    },
    integrity: {
      title: "Data integrity",
      description:
        "Check system-wide reference consistency and document signature health to catch anomalies early.",
    },
    health: {
      title: "System health",
      description:
        "Monitor core service readiness, database connectivity, and operational diagnostics to confirm overall platform stability.",
    },
    settings: {
      title: "Settings",
      description:
        "Manage administrator account security, access policies, and governance configuration settings across the platform.",
    },
  },
};

export function getNavDescription(role, itemId) {
  return STAKEHOLDER_NAV_DESCRIPTIONS[role]?.[itemId] || null;
}
