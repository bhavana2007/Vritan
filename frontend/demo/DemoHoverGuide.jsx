import { useEffect, useState } from "react";
import { Info } from "lucide-react";

const TOOLTIP_EVENT = "vritan-nav-tooltip-open";
const GUIDE_TOOLTIP_ID = "demo-hover-guide";

const RULES = [
  // Appointment slots (e.g. 09:30 AM, 04:30 PM)
  {
    test: (el, label) => /\b\d{1,2}:\d{2}\s*(AM|PM)\b/i.test(label) && el.matches("button"),
    describe: (el, label) => ({
      title: `Time Slot · ${label}`,
      text: el.disabled
        ? "This time slot is already taken. Please pick another open time."
        : "Choose this time to book your sample appointment.",
    }),
  },
  // Hospital navigation & directions
  {
    test: (_el, label) => /navigate to hospital/i.test(label),
    describe: () => ({
      title: "Navigate to Hospital",
      text: "Open step-by-step directions to the hospital or clinic for this appointment.",
    }),
  },
  {
    test: (_el, label) => /get directions|view location/i.test(label),
    describe: (_el, label) => ({
      title: /directions/i.test(label) ? "Get Directions" : "View Location",
      text: "See the hospital or clinic address on the map before your visit.",
    }),
  },
  // Patient appointment actions
  {
    test: (_el, label) => /^reschedule$/i.test(label),
    describe: () => ({
      title: "Reschedule Appointment",
      text: "Pick a different date or time if your plans have changed.",
    }),
  },
  {
    test: (_el, label) => /^cancel$/i.test(label),
    describe: () => ({
      title: "Cancel Appointment",
      text: "Cancel this sample appointment so the time slot opens up again.",
    }),
  },
  {
    test: (_el, label) => /book appointment|confirm.*book|confirm appointment/i.test(label),
    describe: () => ({
      title: "Book Appointment",
      text: "Confirm your chosen doctor, date, and time in this sample schedule.",
    }),
  },
  // Prescriptions, QR & Uploads
  {
    test: (_el, label) => /upload|process a sample image/i.test(label),
    describe: () => ({
      title: "Upload Document",
      text: "Upload a sample prescription or report to save it securely and read its details.",
    }),
  },
  {
    test: (el, label) => el.matches("input") && /vritan-rx-|qr token|verification link/i.test(label),
    describe: () => ({
      title: "QR Code or Link",
      text: "Paste a sample prescription QR code or link here to check its details.",
    }),
  },
  {
    test: (_el, label) => /qr|verify a prescription|^verify$/i.test(label),
    describe: () => ({
      title: "QR Verification",
      text: "Check the prescription QR code details before preparing any medicines.",
    }),
  },
  {
    test: (_el, label) => /opd.*queue|order queue|patient directory|view application|^refresh$/i.test(label),
    describe: (_el, label) => {
      if (/refresh/i.test(label)) {
        return { title: "Refresh", text: "Reload the latest sample items in this list." };
      }
      if (/view application/i.test(label)) {
        return { title: "View Application", text: "Open this applicant's details and documents for review." };
      }
      if (/directory/i.test(label)) {
        return { title: "Patient Directory", text: "Browse patients who have shared their records with you." };
      }
      return { title: label, text: "Open the active queue to review and process waiting items." };
    },
  },
  {
    test: (_el, label) => /add to pharmacy queue|open in pharmacy queue/i.test(label),
    describe: (el) => ({
      title: "Add to Queue",
      text: el.disabled
        ? "Verify a valid digital prescription QR code first to add it here."
        : "Move this verified prescription into your list to prepare medicines.",
    }),
  },
  {
    test: (_el, label) => /confirm dispensing/i.test(label),
    describe: () => ({
      title: "Confirm Dispensing",
      text: "Record how many units were prepared from your sample stock.",
    }),
  },
  {
    test: (_el, label) => /receive batch/i.test(label),
    describe: () => ({
      title: "Record Stock Batch",
      text: "Add a new medicine lot with its batch number and expiry date.",
    }),
  },
  {
    test: (_el, label) => /^approve$|^reject$/i.test(label),
    describe: (_el, label) => ({
      title: `${label} Substitution`,
      text: `${label} the patient's request to use an equivalent medicine brand.`,
    }),
  },
  {
    test: (_el, label) => /cheaper|alternative|savings/i.test(label),
    describe: () => ({
      title: "Medicine Alternatives",
      text: "Compare equivalent medicine brands and prices with your pharmacist's review.",
    }),
  },
  // Doctor actions
  {
    test: (_el, label) => /request.*access|approve|revoke/i.test(label),
    describe: (_el, label) => ({
      title: label,
      text: "Control whether a doctor can view your shared medical records.",
    }),
  },
  {
    test: (_el, label) => /ai summary|demo summary/i.test(label),
    describe: () => ({
      title: "Health Summary",
      text: "Create a quick summary of the patient's shared prescriptions and lab reports.",
    }),
  },
  // Government actions
  {
    test: (_el, label) => /export csv|json/i.test(label),
    describe: () => ({
      title: "Download Report",
      text: "Save a copy of these anonymized sample health numbers to your device.",
    }),
  },
  {
    test: (_el, label) => /apply filters/i.test(label),
    describe: () => ({
      title: "Apply Filters",
      text: "Update the map and tables using the disease, area, or date filters you chose.",
    }),
  },
  {
    test: (_el, label) => /play timeline|pause/i.test(label),
    describe: () => ({
      title: "Timeline Playback",
      text: "Watch how reported sample cases change across dates.",
    }),
  },
  {
    test: (_el, label) => /human verify/i.test(label),
    describe: () => ({
      title: "Official Review",
      text: "Confirm that a health official has checked this alert before further action.",
    }),
  },
  {
    test: (_el, label) => /declare outbreak/i.test(label),
    describe: (el) => ({
      title: "Declare Outbreak",
      text: el.disabled
        ? "Requires official review first, and is disabled for fictional sample datasets."
        : "Issue a formal public health notice after official review.",
    }),
  },
];

function extractLabel(el) {
  const heading = el.matches("h1,h2,h3,button,a,select,input")
    ? null
    : el.querySelector("h1,h2,h3,legend");
  const raw =
    el.getAttribute("aria-label") ||
    heading?.textContent ||
    el.getAttribute("placeholder") ||
    el.textContent ||
    "";
  return raw.replace(/\s+/g, " ").trim().slice(0, 72);
}

function describeElement(el) {
  const label = extractLabel(el);
  if (!label) return null;

  for (const rule of RULES) {
    if (rule.test(el, label)) {
      return rule.describe(el, label);
    }
  }

  if (el.matches("button")) {
    if (el.disabled) {
      return {
        title: label,
        text: el.getAttribute("title") || "Complete the required step first to use this option.",
      };
    }
    return {
      title: label,
      text: `Click "${label}" to complete this step in the sample portal.`,
    };
  }

  if (el.matches("a")) {
    return {
      title: label,
      text: `Open "${label}" to view more details.`,
    };
  }

  if (el.matches("select")) {
    return {
      title: label,
      text: "Choose an option from the list to update what is shown on this page.",
    };
  }

  if (el.matches("input")) {
    const type = el.getAttribute("type") || "text";
    if (type === "date") {
      return { title: label, text: "Pick a date to check availability or filter records." };
    }
    if (type === "search" || /search|filter/i.test(label)) {
      return { title: "Search", text: "Type a name, medicine, or keyword to narrow down the list." };
    }
    return {
      title: label,
      text: `Enter ${label.toLowerCase()} here before saving or searching.`,
    };
  }

  if (el.matches("table")) {
    return {
      title: "Summary Table",
      text: "Shows organized sample details you can review or click to inspect.",
    };
  }

  return {
    title: label,
    text: `View and manage ${label.toLowerCase()} details here.`,
  };
}

export default function DemoHoverGuide({ roleId, enabled }) {
  const [tip, setTip] = useState(null);

  useEffect(() => {
    const handleOtherTooltip = (event) => {
      if (event.detail !== GUIDE_TOOLTIP_ID) {
        setTip(null);
      }
    };
    window.addEventListener(TOOLTIP_EVENT, handleOtherTooltip);
    return () => window.removeEventListener(TOOLTIP_EVENT, handleOtherTooltip);
  }, []);

  useEffect(() => {
    if (!enabled) {
      return undefined;
    }

    const portal = document.querySelector(".portal");
    if (!portal) return undefined;

    let raf = 0;

    const updateFromTarget = (target) => {
      if (!(target instanceof Element)) {
        setTip(null);
        return;
      }
      const candidate = target.closest(
        "main button, main a, main select, main input, main section, main header, main form, main table"
      );
      if (!candidate || !portal.contains(candidate) || candidate.closest("aside")) {
        setTip(null);
        return;
      }
      const info = describeElement(candidate);
      if (!info) {
        setTip(null);
        return;
      }

      const rect = candidate.getBoundingClientRect();
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      const width = Math.min(276, vw - 24);
      const left = Math.max(12, Math.min(rect.left, vw - width - 12));
      const showBelow = rect.bottom + 110 < vh;
      const top = showBelow
        ? Math.min(rect.bottom + 8, vh - 110)
        : Math.max(56, rect.top - 96);

      window.dispatchEvent(new CustomEvent(TOOLTIP_EVENT, { detail: GUIDE_TOOLTIP_ID }));
      setTip({ ...info, left, top, width });
    };

    const onOver = (e) => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => updateFromTarget(e.target));
    };
    const onLeave = () => {
      cancelAnimationFrame(raf);
      setTip(null);
    };
    const onKeyDown = (e) => {
      if (e.key === "Escape") onLeave();
    };
    const onPointerDown = (e) => {
      if (!(e.target instanceof Element) || !portal.contains(e.target)) {
        onLeave();
      }
    };

    portal.addEventListener("mouseover", onOver);
    portal.addEventListener("focusin", onOver);
    portal.addEventListener("mouseleave", onLeave);
    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("pointerdown", onPointerDown);
    window.addEventListener("scroll", onLeave, true);

    return () => {
      cancelAnimationFrame(raf);
      portal.removeEventListener("mouseover", onOver);
      portal.removeEventListener("focusin", onOver);
      portal.removeEventListener("mouseleave", onLeave);
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("pointerdown", onPointerDown);
      window.removeEventListener("scroll", onLeave, true);
    };
  }, [roleId, enabled]);

  if (!enabled || !tip) return null;

  return (
    <div
      role="tooltip"
      className="demo-hover-tip"
      style={{ left: `${tip.left}px`, top: `${tip.top}px`, width: `${tip.width}px` }}
    >
      <div className="demo-hover-tip-head">
        <Info className="demo-hover-tip-icon" aria-hidden="true" />
        <strong>{tip.title}</strong>
      </div>
      <p>{tip.text}</p>
    </div>
  );
}
