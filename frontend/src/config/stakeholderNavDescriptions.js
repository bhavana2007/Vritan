export const STAKEHOLDER_NAV_DESCRIPTIONS = {
  patient: {
    dashboard: {
      title: "Dashboard",
      description:
        "See your upcoming appointments, recent prescriptions, and health updates in one place.",
    },
    appointments: {
      title: "Appointments",
      description:
        "Book a new doctor visit or view, reschedule, and cancel your upcoming appointments.",
    },
    locations: {
      title: "Care Locations",
      description:
        "Find verified hospitals, clinics, labs, and pharmacies nearby when you need care.",
    },
    records: {
      title: "Medical Records",
      description:
        "Keep your prescriptions and medical reports together so you can find and share them easily.",
    },
    prescriptions: {
      title: "Prescriptions",
      description:
        "View your digital prescriptions, show QR codes at pharmacies, and check affordable medicine options.",
    },
    diagnostics: {
      title: "Diagnostic Tests",
      description:
        "Follow the progress of your lab tests and read completed results without extra trips.",
    },
    profile: {
      title: "Profile",
      description:
        "Keep your personal details, blood group, and emergency contact up to date for your doctors.",
    },
    settings: {
      title: "Settings",
      description:
        "Update your password and account preferences to keep your health information safe.",
    },
    account: {
      title: "Account & Roles",
      description:
        "Switch between linked family profiles or other healthcare roles on Vritan.",
    },
  },
  doctor: {
    dashboard: {
      title: "Dashboard",
      description:
        "See today's patient queue, upcoming visits, and record access requests at a glance.",
    },
    schedule: {
      title: "My Schedule",
      description:
        "Set your clinic hours and days off so patients only book when you are available.",
    },
    appointments: {
      title: "Appointments",
      description:
        "Start scheduled consultations, review visit details, and complete patient checkups.",
    },
    patients: {
      title: "Patients",
      description:
        "Review medical histories and reports for patients who have shared access with you.",
    },
    prescriptions: {
      title: "Prescriptions",
      description:
        "Write and sign clear digital prescriptions that patients can take to any pharmacy.",
    },
    analytics: {
      title: "Analytics",
      description:
        "See simple trends of your consultations, common diagnoses, and follow-up visits.",
    },
    profile: {
      title: "Profile",
      description:
        "Keep your medical qualifications, specialty, and clinic details accurate for patients.",
    },
    settings: {
      title: "Settings",
      description:
        "Manage your account password and notification preferences.",
    },
    account: {
      title: "Account & Roles",
      description:
        "Switch between your doctor portal and any other Vritan roles you use.",
    },
  },
  hospital_admin: {
    dashboard: {
      title: "Dashboard",
      description:
        "See a quick summary of hospital visits, departments, and staff activity in one place.",
    },
    doctors: {
      title: "Doctors",
      description:
        "View affiliated doctors, assign them to departments, and check their clinic schedules.",
    },
    departments: {
      title: "Departments",
      description:
        "Organize medical specialties so patients can book visits with the right department.",
    },
    branches: {
      title: "Branches",
      description:
        "Keep your hospital locations and branch details accurate for patients and staff.",
    },
    appointments: {
      title: "Appointments",
      description:
        "Track scheduled and completed visits across hospital branches to manage daily flow.",
    },
    patients: {
      title: "Patients",
      description:
        "View patient visit summaries across your hospital while keeping medical records private.",
    },
    laboratories: {
      title: "Laboratories",
      description:
        "See connected diagnostic labs and track how many tests are ordered.",
    },
    pharmacy: {
      title: "Pharmacy",
      description:
        "View connected pharmacies helping patients fill their prescriptions after visits.",
    },
    "medical-records": {
      title: "Medical Records",
      description:
        "Check overall record counts and patient sharing status across the hospital.",
    },
    analytics: {
      title: "Analytics",
      description:
        "Review visit trends and department workload to help plan hospital staffing.",
    },
    settings: {
      title: "Settings",
      description:
        "Update hospital administration preferences and account security settings.",
    },
    account: {
      title: "Account & Roles",
      description:
        "Switch between hospital management and other Vritan roles linked to your account.",
    },
  },
  lab_tech: {
    dashboard: {
      title: "Laboratory Analytics",
      description:
        "See how many lab reports have been uploaded and processed recently.",
    },
    queue: {
      title: "Diagnostic Order Queue",
      description:
        "Accept new lab test orders, update sample status, and send finished reports to patients.",
    },
    patients: {
      title: "Legacy Report Upload",
      description:
        "Find a patient and upload older lab PDFs or scans so their history stays complete.",
    },
    history: {
      title: "Completed Reports",
      description:
        "Look back at finished lab reports that have already been shared with patients.",
    },
    profile: {
      title: "Profile",
      description:
        "Keep your laboratory license and facility address up to date.",
    },
    settings: {
      title: "Settings",
      description:
        "Update your lab account password and preference settings.",
    },
    account: {
      title: "Account & Roles",
      description:
        "Switch between your laboratory portal and any other Vritan roles you hold.",
    },
  },
  pharmacist: {
    dashboard: {
      title: "Queue & Dispensing",
      description:
        "Scan prescription QR codes, prepare medicines, and keep clear dispensing records.",
    },
    alternatives: {
      title: "Substitution Requests",
      description:
        "Review patient requests for equivalent medicine brands and approve or decline them safely.",
    },
    inventory: {
      title: "Inventory Batches",
      description:
        "Check available medicines, monitor stock levels, and record new batches with expiry dates.",
    },
    manual: {
      title: "Manual Prescription",
      description:
        "Enter paper prescriptions from outside clinics so walk-in orders stay tracked.",
    },
    account: {
      title: "Account & Roles",
      description:
        "Switch between your pharmacy portal and other Vritan roles linked to your account.",
    },
  },
  government_authority: {
    dashboard: {
      title: "Overview",
      description:
        "See summary disease numbers, switch sample datasets, and download anonymized health reports.",
    },
    surveillance: {
      title: "Geo Surveillance",
      description:
        "See which areas are reporting more cases of a disease while protecting patient privacy.",
    },
    trends: {
      title: "Trends & Forecasts",
      description:
        "Follow case changes over time and view short-term projections separately from confirmed counts.",
    },
    outbreaks: {
      title: "Outbreak Response",
      description:
        "Review health alerts, assign response officers, and verify clusters before issuing notices.",
    },
    resources: {
      title: "Resources & Facilities",
      description:
        "Check active hospital branches, doctors, lab demand, and pharmacy stock by region.",
    },
    account: {
      title: "Account & Roles",
      description:
        "Switch between your public health portal and other Vritan roles on your account.",
    },
  },
  admin: {
    dashboard: {
      title: "Overview",
      description:
        "See total users, hospitals, pending approvals, and recent activity across Vritan.",
    },
    verification: {
      title: "Verification",
      description:
        "Check and approve applications from doctors, hospitals, labs, pharmacies, and health officials.",
    },
    accounts: {
      title: "Stakeholders",
      description:
        "Search user accounts and pause or restore access when needed to keep Vritan safe.",
    },
    organizations: {
      title: "Organizations",
      description:
        "Review verified hospitals, branches, labs, and pharmacies in the healthcare network.",
    },
    audit: {
      title: "Audit log",
      description:
        "Read a clear history of important account and verification actions for safety reviews.",
    },
    integrity: {
      title: "Data integrity",
      description:
        "Check that records and digital signatures match properly with no missing links.",
    },
    health: {
      title: "System health",
      description:
        "Confirm that core Vritan services are running smoothly.",
    },
    settings: {
      title: "Settings",
      description:
        "Manage administrator security and platform review preferences.",
    },
  },
};

export function getNavDescription(role, itemId) {
  return STAKEHOLDER_NAV_DESCRIPTIONS[role]?.[itemId] || null;
}
