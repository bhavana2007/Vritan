"""Applicant-facing copy shared by email previews, email delivery and Account."""

from dataclasses import dataclass
from datetime import timedelta, timezone
from html import escape
import os
import re
from urllib.parse import urlencode

from settings import hosted, https_origin


IST = timezone(timedelta(hours=5, minutes=30))
ROLES = {
    "patient": "Patient", "doctor": "Doctor", "hospital_admin": "Hospital representative",
    "branch_admin": "Branch administrator", "pharmacist": "Pharmacist",
    "lab_tech": "Laboratory representative", "government_authority": "Government authority",
}
SIGN_IN = {
    "patient": "/login/patient", "doctor": "/login/doctor", "hospital_admin": "/login/hospital",
    "branch_admin": "/login/branch-admin", "pharmacist": "/login/pharmacy",
    "lab_tech": "/login/lab", "government_authority": "/login/government",
}


@dataclass(frozen=True)
class NoticeCopy:
    title: str
    status: str
    steps: str
    action: str = "Open your VRITAN account"


COPY = {
    "submitted": NoticeCopy("Application received", "Submitted",
                            "Open your account to see any remaining contact verification or application requirements."),
    "email_verified": NoticeCopy("Email verified", "Email verified",
                                  "Track your application in Account and complete any remaining requirements."),
    "under_review": NoticeCopy("Application under review", "Under review",
                                "A reviewer is checking your application. Check Account for updates."),
    "approved": NoticeCopy("Application approved", "Approved",
                           "Sign in to access the workspace for this role.", "Sign in to VRITAN"),
    "rejected": NoticeCopy("Application rejected", "Rejected",
                           "Review the reason below. Contact support if you believe a correction or eligibility review is needed."),
    "resubmission_requested": NoticeCopy("Corrections requested", "Resubmission requested",
                                         "Open this role in Account and submit the requested corrections. Your application will return to review.",
                                         "Open your application"),
    "resubmission_received": NoticeCopy("Corrections received", "Resubmitted",
                                        "Your updated application is ready for review. Track the outcome in Account."),
    "suspended": NoticeCopy("Access suspended", "Suspended",
                            "Access for this role has been paused. Contact support for help with the next steps."),
    "reinstated": NoticeCopy("Access reinstated", "Reinstated",
                             "Sign in again to check your current access for this role.", "Sign in to VRITAN"),
    "revoked": NoticeCopy("Access revoked", "Revoked",
                          "Contact support with your VRITAN ID if you have questions about this role’s revoked access."),
}

# Deliberately limited to structured decision reasons. Confidential reviewer notes are never read here.
PUBLIC_REASONS = {
    ("rejected", "eligibility_failed"): "The submitted information did not establish eligibility for this role.",
    ("rejected", "documents_invalid"): "The reviewer could not verify the supporting documents submitted for this role.",
    ("resubmission_requested", "documents_missing"): "Submit the missing supporting evidence for the role, such as a current professional licence or institutional authorization where applicable.",
    ("resubmission_requested", "documents_need_correction"): "Replace incomplete, outdated, or unreadable evidence with clear, current documents that match the application details.",
    ("resubmission_requested", "professional_licence_required"): "Submit a current professional or establishment licence that shows the licence number, issuing body, and expiry date if one applies.",
    ("resubmission_requested", "authorization_letter_required"): "Submit a current letter from your organization that identifies you and confirms your authority to act for it.",
    ("resubmission_requested", "identity_evidence_needs_correction"): "Replace the identity evidence with a clear, complete document that matches the applicant name on your registration.",
    ("resubmission_requested", "registration_details_need_correction"): "Review the registered name, organization, and credentials. Correct any details that differ from the supporting evidence.",
    ("suspended", "policy_violation"): "Access was paused following an account policy review.",
    ("suspended", "account_security"): "Access was paused for account security.",
    ("suspended", "credential_expired"): "A credential required for this role has expired.",
    ("reinstated", "issue_resolved"): "The issue that caused the suspension has been resolved.",
    ("reinstated", "credential_reverified"): "The credentials required for reinstatement were reverified.",
    ("revoked", "eligibility_lost"): "A required eligibility condition for this role is no longer satisfied.",
    ("revoked", "credential_revoked"): "A credential required for this role has been revoked.",
}
DEFAULT_REASONS = {
    "rejected": "The application did not meet the reviewed eligibility requirements.",
    "resubmission_requested": "Review the requirements for this role and submit updated information or supporting evidence.",
    "suspended": "Access was paused following an administrative account review.",
    "reinstated": "The issue that caused the suspension has been resolved.",
    "revoked": "A required eligibility condition for this role is no longer satisfied.",
}


def public_reason(event, reason_code):
    return PUBLIC_REASONS.get((event, reason_code), DEFAULT_REASONS.get(event))


def utc_iso(value):
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc).isoformat()


def notice_summary(notice):
    copy = COPY[notice.event]
    steps = copy.steps
    if notice.stakeholder_role == "branch_admin" and notice.event == "resubmission_requested":
        steps = "Ask the hospital representative who submitted your branch application to coordinate the corrections through the Hospital Portal."
    return {"id": notice.id, "event": notice.event, "title": copy.title, "status": copy.status,
            "role": notice.stakeholder_role, "role_label": ROLES.get(notice.stakeholder_role, "Stakeholder"),
            "application_id": notice.application_id, "public_id": notice.public_id,
            "decision_at": utc_iso(notice.decision_at), "reason": public_reason(notice.event, notice.reason_code),
            "next_steps": steps}


def render_notice(notice, *, setup_token=None):
    info = notice_summary(notice)
    copy = COPY[notice.event]
    origin = os.getenv("FRONTEND_URL", "").strip().rstrip("/")
    if hosted() and not https_origin(origin):
        raise ValueError("A configured HTTPS application origin is required")
    if not origin.startswith(("https://", "http://")):
        origin = ""
    route = SIGN_IN.get(notice.stakeholder_role, "/account") if notice.event in {"approved", "reinstated"} else "/account"
    action = copy.action
    if setup_token and notice.event == "approved":
        route = "/setup-password?" + urlencode({"token": setup_token})
        action = "Set up your VRITAN sign-in"
    link = origin + route if origin else None
    support_email = os.getenv("VRITAN_SUPPORT_EMAIL", "").strip()
    if not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", support_email):
        support_email = None
    support = f"Email {support_email} for VRITAN support." if support_email else "Contact your VRITAN support administrator for assistance."
    date = notice.decision_at.replace(tzinfo=timezone.utc).astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")
    data = {
        "Applicant": notice.applicant_name or "Applicant",
        "Stakeholder role": info["role_label"],
        "VRITAN ID": notice.public_id or "Not assigned",
        "Status": copy.status,
        "Decision time": date,
    }
    test_note = "Staging delivery test. This email contains sample data only." if notice.is_test else ""
    subject = (f"VRITAN TEST {notice.public_id} | {copy.title}" if notice.is_test else f"VRITAN | {copy.title}")
    intro = f"Hello {data['Applicant']},"
    reason = info["reason"]
    plain = "\n\n".join(part for part in (
        intro, copy.title, test_note, "\n".join(f"{key}: {value}" for key, value in data.items()),
        f"Reason: {reason}" if reason else "", info["next_steps"],
        f"{action}: {link}" if link else "Open your VRITAN account to continue.", support,
    ) if part)
    tr = "".join(
        f'<tr><th scope="row" align="left" style="font-size:13px;padding:9px;color:#40516a">'
        f'{escape(key)}</th><td style="padding:9px;font-size:14px;color:#14233c;word-break:break-word">{escape(value)}</td></tr>'
        for key, value in data.items()
    )
    logo = f'<img src="{escape(origin + "/logo.png", quote=True)}" width="36" height="36" alt="" style="vertical-align:middle;margin-right:10px">' if origin else ""
    reason_html = f'<p><strong>Reason</strong><br>{escape(reason)}</p>' if reason else ""
    test_html = f'<p style="color:#573707;padding:12px;background:#fef3c7">{escape(test_note)}</p>' if test_note else ""
    button = (f'<p style="margin:24px 0"><a href="{escape(link, quote=True)}" '
              f'style="background:#126360;color:#ffffff;text-decoration:none;padding:12px 18px;border-radius:7px;display:inline-block">'
              f'{escape(action)}</a></p>') if link else ""
    html = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"></head>
<body style="margin:0;background:#edf5f4;font-family:Arial,sans-serif;color:#182b42">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0"><tr><td align="center" style="padding:16px">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:600px;background:#ffffff;border:1px solid #cadae3;border-radius:12px">
<tr><td style="background:#10354b;color:#ffffff;padding:18px 22px;font-size:22px;font-weight:bold;border-radius:11px 11px 0 0">{logo}VRITAN</td></tr>
<tr><td style="padding:24px;font-size:15px;line-height:1.6">
<h1 style="color:#10354b;margin:0 0 14px;font-size:25px">{escape(copy.title)}</h1>
<p>{escape(intro)}</p>{test_html}
<table width="100%" cellspacing="0" cellpadding="0" style="background:#f2f7f9;border-radius:8px">{tr}</table>
{reason_html}<p><strong>Next steps</strong><br>{escape(info["next_steps"])}</p>{button}
<p style="border-top:1px solid #cadae3;padding-top:16px;color:#40516a;font-size:13px">{escape(support)}</p>
</td></tr></table></td></tr></table></body></html>"""
    return {"subject": subject, "plain_text": plain, "html": html}
