"""Read-only projections and scoped history for the Super Admin registration directory."""

import json
import re
from datetime import datetime, time, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import DateTime, String, and_, case, cast, exists, func, literal, or_, select, union_all
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import aliased

from identity_models import Identity, IdentityCredential, IdentityRole, RoleDraft, RoleEvidence
from models import Admin, Doctor, EmailVerificationToken, GovernmentAuthority, Laboratory, LabTechnician, Patient, User
from org_models import AuditLog, Branch, BranchDocument, HospitalDocument, Organization, OrganizationMembership
from pharmacy_models import Pharmacy
from services.governance import VERIFICATION_TARGETS, verification_choices


ROLES = {
    "patient": "patient", "doctor": "doctor", "hospital": "hospital_admin", "branch": "branch_admin",
    "pharmacy": "pharmacist", "lab": "lab_tech", "government": "government_authority",
}
METHODS = ("google", "phone", "conventional")
INITIAL_EVENTS = ("REGISTRATION_STARTED", "registration_submitted", *(f"registration_submitted_{method}" for method in METHODS))
PENDING_CHECKS = {"DRAFT", "SUBMITTED", "PENDING_EMAIL_VERIFICATION", "PENDING_PHONE_VERIFICATION"}
IST = timezone(timedelta(hours=5, minutes=30))

DOCUMENTS = {
    "doctor": ("verification_document_url", "identity_proof_url", "degree_certificates_url"),
    "hospital": ("reg_cert_url", "nabh_cert_url", "gst_doc_url", "pan_doc_url", "hospital_license_url"),
    "pharmacy": ("drug_license_doc_url", "gst_doc_url", "owner_id_doc_url", "pharmacist_license_doc_url"),
    "lab": ("verification_document_url",),
    "government": ("gov_id_card_url", "gov_authorization_letter_url", "digital_signature_cert_url"),
}

DETAIL_FIELDS = {
    "patient": ("date_of_birth", "gender", "blood_group", "country", "state", "district", "mandal", "city",
                "municipality", "pin_code", "urban_rural", "consent_terms", "consent_privacy",
                "consent_medical_storage", "consent_analytics", "consent_research", "consent_marketing"),
    "doctor": ("medical_license_number", "registration_council", "qualification", "specialization",
               "secondary_specialization", "years_of_experience", "languages_spoken", "consultation_modes",
               "practice_type", "clinic_name", "hospital", "hospital_vritan_id", "unregistered_hospital_name",
               "unregistered_hospital_address", "clinic_address", "clinic_city", "clinic_state", "clinic_district",
               "clinic_mandal", "clinic_pin_code", "clinic_landmark"),
    "hospital": ("legal_name", "registration_number", "organization_type", "representative_designation",
                 "gst_number", "year_established", "nabh_status", "nabl_status", "address", "city", "district",
                 "state", "country", "pincode", "website"),
    "branch": ("name", "address", "city", "district", "state", "pincode", "landmark"),
    "pharmacy": ("owner_name", "registered_pharmacist_name", "registered_pharmacist_license",
                 "drug_license_number", "license_number", "gst_number", "address", "city", "district",
                 "state", "pincode", "landmark", "store_type", "operating_hours"),
    "lab": ("license_number", "address", "city", "district", "state", "pincode", "landmark"),
    "government": ("authority_level", "jurisdiction_level", "jurisdiction_region", "country", "state", "district",
                   "office_address", "department_head", "designation", "gov_employee_id"),
}

DELIVERY_CODES = {
    "accepted", "captured", "reserved_recipient", "unauthorized_recipient", "policy_unavailable",
    "transport_unavailable", "authentication_failed", "provider_rejection", "network_failure",
    "smtp_protocol_failure", "recipient_rate_limited", "email_budget_exhausted", "quota_unavailable",
    "smtp_outcome_unknown",
}
DELIVERY_PURPOSES = {
    "registration_verification", "branch_owner_verification", "branch_applicant_verification",
    "approval", "rejection", "application_status",
}


def record_mail(db, *, recipient, result, purpose, attempted_at=None, user_id=None, kind=None, target_id=None):
    """Write structured metadata only. The email and its secrets never enter the audit log as content."""
    code = getattr(result, "code", None)
    if code not in DELIVERY_CODES:
        code = "outcome_unrecorded"
    if not recipient or purpose not in DELIVERY_PURPOSES:
        return
    # Ordinary audit projections never serialize action JSON. The registration view parses only these keys.
    if not re.fullmatch(r"[^\s@]+@[^\s@]+", recipient):
        return
    try:
        with db.begin_nested():
            db.add(AuditLog(
                event_type="registration_email_delivery",
                entity_type=f"registration_{kind}" if kind in ROLES else "registration_email",
                entity_id=str(target_id or user_id), user_id=user_id,
                action=json.dumps({"recipient": recipient, "result": code, "purpose": purpose}),
                created_at=attempted_at,
                status="SUCCESS" if code in {"accepted", "captured"} else "FAILED",
            ))
    except SQLAlchemyError:
        # The history projection must not undo an accepted email or an already-recorded decision.
        import logging

        logging.getLogger(__name__).warning("Could not record registration email delivery history")


def _latest(first, second):
    return case((and_(first.is_not(None), or_(second.is_(None), first >= second)), first), else_=second)


def _audit_field(db, column, name):
    safe = case((func.json_valid(column) == 1, column), else_="{}")
    value = func.json_extract(safe, f"$.{name}")
    if db.get_bind().dialect.name != "sqlite":
        return func.nullif(func.json_unquote(value), "null")
    return value


def _account_events(db):
    event = AuditLog.event_type
    timestamp = AuditLog.created_at
    return select(
        AuditLog.user_id,
        func.min(case((event.in_(INITIAL_EVENTS), timestamp))).label("initial"),
        func.max(case((event == "application_resubmitted", timestamp))).label("resubmitted"),
        func.max(case((event.in_(("OTP_VERIFIED", "verification_email_corrected")), timestamp))).label("verified_update"),
        func.max(case((event == "OTP_VERIFIED", timestamp))).label("email_proof"),
        func.max(case((AuditLog.entity_type == "registration_account", timestamp))).label("tracked"),
        func.max(case(*[(event == f"registration_submitted_{method}", method) for method in METHODS])).label("method"),
        func.max(case((AuditLog.entity_type == "registration_account", _audit_field(db, AuditLog.action, "applicant")))).label("applicant"),
    ).where(
        AuditLog.user_id.is_not(None), AuditLog.status == "SUCCESS",
        event.in_((*INITIAL_EVENTS, "application_resubmitted", "OTP_VERIFIED", "verification_email_corrected")),
    ).group_by(AuditLog.user_id).cte("registration_account_events")


def _decisions():
    return union_all(*[
        select(literal(kind).label("kind"), AuditLog.entity_id.label("target"), func.max(AuditLog.created_at).label("changed"))
        .where(AuditLog.entity_type == "stakeholder_verification", AuditLog.status == "SUCCESS",
               AuditLog.event_type.startswith(f"verification_{kind}_", autoescape=True))
        .group_by(AuditLog.entity_id)
        for kind in VERIFICATION_TARGETS
    ]).cte("registration_decisions")


def _member_id(organization, role, *, branch=None):
    scope = OrganizationMembership.branch_id == branch if branch is not None else OrganizationMembership.branch_id.is_(None)
    expected_role = "hospital_admin" if role == "admin" else "branch_admin"
    return (
        select(func.min(OrganizationMembership.user_id))
        .join(User, User.id == OrganizationMembership.user_id)
        .where(OrganizationMembership.organization_id == organization, scope, User.role == expected_role,
               func.lower(OrganizationMembership.role) == role, OrganizationMembership.is_deleted.is_(False))
        .correlate(Organization, Branch).scalar_subquery()
    )


def _draft_field(db, *names):
    return func.coalesce(*[_audit_field(db, RoleDraft.fields, name) for name in names], literal(None, type_=String))


def projection(db):
    accounts, decisions = _account_events(db), _decisions()
    branch_submission = select(AuditLog.entity_id, func.min(AuditLog.created_at).label("submitted")).where(
        AuditLog.entity_type == "registration_branch", AuditLog.event_type == "branch_registration_submitted",
    ).group_by(AuditLog.entity_id).cte("branch_registration_submissions")
    google, phone = aliased(IdentityCredential), aliased(IdentityCredential)
    null_date = literal(None, type_=DateTime)
    hospital_member = _member_id(Organization.id, "admin")
    branch_member = _member_id(Branch.organization_id, "branch_admin", branch=Branch.id)
    lab_tech = select(func.min(LabTechnician.id)).where(
        LabTechnician.laboratory_id == Laboratory.id,
    ).correlate(Laboratory).scalar_subquery()

    # A laboratory or hospital has one submitting representative. Later staff affiliations do not create applications.
    roles = [
        ("patient", Patient, Patient.id, Patient.user_id, Patient.full_name, literal(None), literal(None),
         Patient.patient_uid, Patient.email, Patient.mobile, null_date,
         select().select_from(Patient).where(Patient.is_primary.is_(True))),
        ("doctor", Doctor, Doctor.user_id, Doctor.user_id, Doctor.full_name,
         func.coalesce(Doctor.hospital, Doctor.unregistered_hospital_name, Doctor.clinic_name), literal(None),
         Doctor.vritan_id, Doctor.email, Doctor.phone, null_date, select().select_from(Doctor)),
        ("hospital", Organization, Organization.id, hospital_member, Organization.representative_name,
         Organization.name, Organization.id, Organization.vritan_id,
         func.coalesce(Organization.representative_email, Organization.official_email, Organization.email),
         func.coalesce(Organization.representative_mobile, Organization.official_phone, Organization.phone),
         null_date, select().select_from(Organization).where(Organization.is_deleted.is_(False))),
        ("branch", Branch, Branch.id, branch_member, Branch.admin_name, Organization.name, Organization.id,
         Branch.branch_uid, Branch.admin_email, Branch.admin_mobile, Branch.submitted_for_review_at,
         select().select_from(Branch).join(Organization, Organization.id == Branch.organization_id).where(
             Branch.is_deleted.is_(False), Organization.is_deleted.is_(False),
             or_(Branch.is_default.is_(False), Branch.admin_email.is_not(None), branch_member.is_not(None)),
         )),
        ("pharmacy", Pharmacy, Pharmacy.id, Pharmacy.user_id,
         func.coalesce(Pharmacy.registered_pharmacist_name, Pharmacy.owner_name), Pharmacy.name, literal(None),
         Pharmacy.vritan_id, Pharmacy.official_email, Pharmacy.phone, null_date,
         select().select_from(Pharmacy).where(Pharmacy.is_deleted.is_(False))),
        ("lab", Laboratory, Laboratory.id, LabTechnician.user_id, LabTechnician.full_name, Laboratory.name, literal(None),
         Laboratory.vritan_id, LabTechnician.email, LabTechnician.phone, null_date,
         select().select_from(Laboratory).outerjoin(LabTechnician, LabTechnician.id == lab_tech)),
        ("government", GovernmentAuthority, GovernmentAuthority.id, GovernmentAuthority.user_id,
         func.coalesce(GovernmentAuthority.authorized_officer_name, GovernmentAuthority.officer_name),
         GovernmentAuthority.agency_name, literal(None), GovernmentAuthority.vritan_id,
         GovernmentAuthority.official_email, GovernmentAuthority.official_phone, null_date,
         select().select_from(GovernmentAuthority)),
    ]
    views = []
    for kind, model, key, owner, name, org, org_id, public_id, contact, mobile, submitted, statement in roles:
        status = func.upper(func.coalesce(User.verification_status if kind == "patient" else model.verification_status, ""))
        user_state = func.upper(func.coalesce(User.verification_status, ""))
        email = func.coalesce(func.nullif(User.email, ""), func.nullif(contact, ""))
        if kind == "patient":
            email = func.coalesce(email, google.address)
        elif kind == "branch":
            email = func.coalesce(func.nullif(contact, ""), func.nullif(User.email, ""))
        mobile = func.coalesce(func.nullif(mobile, ""), func.nullif(User.phone_number, ""), phone.address)
        same_phone = or_(mobile == phone.address, and_(func.length(mobile) == 10,
                        phone.address.startswith("+91"), mobile == func.substr(phone.address, 4)))
        email_status = case(
            (status == "PENDING_EMAIL_VERIFICATION", "pending"),
            (and_(User.id.is_not(None), user_state == "PENDING_EMAIL_VERIFICATION", literal(kind != "branch")), "pending"),
            (and_(literal(kind not in {"patient", "branch"}), accounts.c.tracked.is_not(None),
                  accounts.c.email_proof.is_(None)), "pending"),
            (and_(literal(kind == "patient"), email.is_(None)), "not_required"),
            (and_(literal(kind == "patient"), func.lower(email) == func.lower(google.address)), "verified"),
            (and_(literal(kind not in {"patient", "branch"}), status.in_(
                ("PENDING_ADMIN_APPROVAL", "PENDING_ADMIN_VERIFICATION", "PENDING_APPROVAL")
            ), email.is_not(None)), "verified"),
            (and_(accounts.c.email_proof.is_not(None), literal(kind not in {"patient", "branch"})), "verified"),
            *(([(Branch.email_verified.is_(True), "verified")] if kind == "branch" else [])),
            else_="not_recorded",
        )
        phone_status = case((or_(status == "PENDING_PHONE_VERIFICATION", user_state == "PENDING_PHONE_VERIFICATION"), "pending"),
                            (and_(phone.address.is_not(None), same_phone), "verified"), else_="not_recorded")
        state = case(
            (or_(status == "SUSPENDED", user_state == "SUSPENDED"), "SUSPENDED"),
            (status.in_(("PENDING_EMAIL_VERIFICATION", "PENDING_PHONE_VERIFICATION")), status),
            (and_(literal(kind != "branch"), user_state.in_(("PENDING_EMAIL_VERIFICATION", "PENDING_PHONE_VERIFICATION"))), user_state),
            (status.in_(("PENDING", "PENDING_ADMIN_VERIFICATION", "PENDING_APPROVAL")), "PENDING_ADMIN_APPROVAL"),
            (status == "VERIFIED", "APPROVED"), else_=status,
        )
        approval = literal("NOT_REQUIRED") if kind == "patient" else case(
            (state.in_(("DRAFT", "SUBMITTED", "PENDING_EMAIL_VERIFICATION", "PENDING_PHONE_VERIFICATION")), "AWAITING_VERIFICATION"),
            else_=state,
        )
        timestamps = func.coalesce(submitted, accounts.c.resubmitted, accounts.c.initial)
        if kind == "branch":
            timestamps = func.coalesce(branch_submission.c.submitted, submitted)
            statement = statement.outerjoin(branch_submission, branch_submission.c.entity_id == cast(key, String))
        updated = _latest(_latest(getattr(model, "updated_at", null_date),
                                   _latest(accounts.c.verified_update, accounts.c.resubmitted)), decisions.c.changed)
        evidence = exists(select(RoleEvidence.id).where(
            RoleEvidence.identity_id == IdentityRole.identity_id, RoleEvidence.role == ROLES[kind],
        ))
        docs = [getattr(model, col).is_not(None) for col in DOCUMENTS.get(kind, ())]
        if kind == "branch":
            docs.append(exists(select(BranchDocument.id).where(BranchDocument.branch_id == key, BranchDocument.is_deleted.is_(False))))
        if kind == "hospital":
            docs.append(exists(select(HospitalDocument.id).where(HospitalDocument.organization_id == key, HospitalDocument.is_deleted.is_(False))))
        cols = (
            literal(kind).label("kind"), key.label("id"), literal(ROLES[kind]).label("role"), User.id.label("user_id"),
            func.coalesce(name, accounts.c.applicant).label("applicant"),
            org.label("organization"), org_id.label("organization_id"), public_id.label("public_id"),
            email.label("email"), mobile.label("phone"), model.created_at.label("registered_at"),
            timestamps.label("submitted_at"), func.coalesce(updated, accounts.c.resubmitted).label("updated_at"),
            state.label("state"), approval.label("approval"), email_status.label("email_status"), phone_status.label("phone_status"),
            (case((branch_submission.c.submitted.is_not(None), "conventional")) if kind == "branch" else accounts.c.method).label("method"),
            or_(evidence, *docs).label("has_documents"),
            IdentityRole.identity_id.label("identity_id"),
        )
        views.append(statement.add_columns(*cols)
                     .outerjoin(User, User.id == owner)
                     .outerjoin(IdentityRole, IdentityRole.user_id == User.id)
                     .outerjoin(google, and_(google.identity_id == IdentityRole.identity_id, google.provider == "google"))
                     .outerjoin(phone, and_(phone.identity_id == IdentityRole.identity_id, phone.provider == "phone"))
                     .outerjoin(accounts, accounts.c.user_id == User.id)
                     .outerjoin(decisions, and_(decisions.c.kind == kind, decisions.c.target == cast(key, String))))
    draft_changes = select(
        AuditLog.entity_id, AuditLog.event_type, func.max(AuditLog.created_at).label("changed"),
    ).where(AuditLog.entity_type == "registration_draft").group_by(AuditLog.entity_id, AuditLog.event_type).subquery()
    role_event = ("registration_draft_saved_" + RoleDraft.role)
    views.append(select(
        literal("draft"), RoleDraft.identity_id, RoleDraft.role, literal(None),
        func.coalesce(_draft_field(db, "name", "fullName", "adminName", "officerName", "techName"), Identity.name),
        _draft_field(db, "agencyName", "hospital", "pharmacyName", "labName", "legalName"), literal(None), literal(None),
        func.coalesce(_draft_field(db, "email", "adminEmail"), google.address),
        func.coalesce(_draft_field(db, "phone", "adminPhone", "mobile"), phone.address),
        null_date, null_date, draft_changes.c.changed, literal("DRAFT"), literal("NOT_SUBMITTED"),
        literal("not_recorded"), literal("not_recorded"), literal(None),
        exists(select(RoleEvidence.id).where(RoleEvidence.identity_id == RoleDraft.identity_id, RoleEvidence.role == RoleDraft.role)),
        RoleDraft.identity_id,
    ).select_from(RoleDraft).join(Identity, Identity.id == RoleDraft.identity_id)
        .outerjoin(google, and_(google.identity_id == Identity.id, google.provider == "google"))
        .outerjoin(phone, and_(phone.identity_id == Identity.id, phone.provider == "phone"))
        .outerjoin(draft_changes, and_(draft_changes.c.entity_id == cast(RoleDraft.identity_id, String), draft_changes.c.event_type == role_event))
        .where(RoleDraft.role.in_(tuple(ROLES.values()))))
    return union_all(*views).subquery("registrations")


def serialize(row):
    data = dict(row)
    phone = re.sub(r"\D", "", str(data.pop("phone") or ""))
    data.pop("identity_id")
    data.pop("user_id")
    data["masked_phone"] = "•••• " + phone[-4:] if phone and len(phone) > 4 else None
    for key in ("registered_at", "submitted_at", "updated_at"):
        value = data[key]
        if value:
            # SQLite can return a textual aggregate when a UNION starts with a nullable source.
            if isinstance(value, str):
                value = datetime.fromisoformat(value)
            data[key] = value.replace(tzinfo=timezone.utc).isoformat()
    kind, state = data["kind"], data["state"]
    data["actions"] = verification_choices(state) if kind in VERIFICATION_TARGETS else {}
    if data["email_status"] == "pending" or data["phone_status"] == "pending":
        data["actions"].pop("APPROVE", None)
        data["actions"].pop("REACTIVATE", None)
    data["can_resend"] = bool(data["email"] and state == "PENDING_EMAIL_VERIFICATION" and kind in VERIFICATION_TARGETS)
    return data


def _reviewer(db, row):
    if row["state"] != "UNDER_REVIEW":
        return None
    action = db.scalar(select(AuditLog.action).where(
        AuditLog.entity_type == "stakeholder_verification", AuditLog.entity_id == str(row["id"]),
        AuditLog.event_type == f"verification_{row['kind']}_start_review", AuditLog.status == "SUCCESS",
    ).order_by(AuditLog.id.desc()).limit(1))
    try:
        details = json.loads(action)
        if details["actor_role"] == "admin" and type(details["actor_id"]) is int:
            admin = db.get(Admin, details["actor_id"])
            return admin.email if admin else None
    except (TypeError, ValueError, KeyError):
        pass
    return None


def registration_list(db, *, role=None, email_status=None, approval=None, state=None, search="",
                      start=None, end=None, order="newest", page=1, size=25):
    records = projection(db)
    c = records.c
    query = select(records)
    for column, value in ((c.role, role), (c.email_status, email_status), (c.approval, approval), (c.state, state)):
        if value:
            query = query.where(column == value)
    if search.strip():
        query = query.where(or_(*(col.icontains(search.strip(), autoescape=True)
                                  for col in (c.email, c.applicant, c.organization, c.public_id))))
    if start and end and start > end:
        raise HTTPException(422, "Start date must be on or before end date.")
    if start:
        query = query.where(c.registered_at >= datetime.combine(start, time.min, IST).astimezone(timezone.utc).replace(tzinfo=None))
    if end:
        # Inclusive calendar dates in IST, compared to UTC storage.
        query = query.where(c.registered_at <= datetime.combine(end, time.max, IST).astimezone(timezone.utc).replace(tzinfo=None))
    direction = c.submitted_at.asc() if order == "oldest" else c.submitted_at.desc()
    ordered = query.order_by(c.submitted_at.is_(None), direction, c.kind, c.id, c.role)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.execute(ordered.offset((page - 1) * size).limit(size)).mappings()
    return {"items": [{**serialize(row), "reviewer": _reviewer(db, row)} for row in rows],
            "page": page, "size": size, "total": total}


def registration_row(db, kind, target_id, role=None):
    records = projection(db)
    query = select(records).where(records.c.kind == kind, records.c.id == target_id)
    if kind == "draft":
        query = query.where(records.c.role == role)
    row = db.execute(query).mappings().first()
    if row is None:
        raise HTTPException(404, "Registration not found.")
    return row


def _recorded_mail(row):
    try:
        value = json.loads(row.action)
        recipient, result, purpose = value["recipient"], value["result"], value["purpose"]
    except (TypeError, ValueError, KeyError):
        return None
    if not isinstance(recipient, str) or not isinstance(purpose, str) or purpose not in DELIVERY_PURPOSES:
        return None
    if not isinstance(result, str) or result not in DELIVERY_CODES:
        result = "outcome_unrecorded"
    denied = {"reserved_recipient", "unauthorized_recipient"}
    unknown = {"policy_unavailable", "outcome_unrecorded", "captured"}
    return {
        "recipient": recipient, "purpose": purpose, "attempted_at": row.created_at,
        "authorization": "blocked" if result in denied else "not_recorded" if result in unknown else "authorized",
        "smtp": "accepted" if result == "accepted" else "captured" if result == "captured"
        else "not_accepted" if result not in unknown else "not_recorded",
        "failure_reason": result if result not in {"accepted", "captured", "outcome_unrecorded"} else None,
        "inbox_receipt": "not_recorded",
    }


def registration_details(db, kind, target_id, role, project_audit):
    row = registration_row(db, kind, target_id, role)
    summary = serialize(row)
    details, documents = {}, []
    if kind in VERIFICATION_TARGETS or kind == "patient":
        model, key = (Patient, Patient.id) if kind == "patient" else VERIFICATION_TARGETS[kind][:2]
        record = db.scalar(select(model).where(key == target_id))
        details = {key: getattr(record, key) for key in DETAIL_FIELDS.get(kind, ()) if hasattr(record, key)}
        if kind == "lab" and row["user_id"]:
            tech = db.scalar(select(LabTechnician).where(LabTechnician.user_id == row["user_id"]))
            if tech:
                details["employee_id"] = tech.employee_id
        for field in DOCUMENTS.get(kind, ()):
            reference = getattr(record, field)
            if reference:
                prefix = "hospital_documents" if kind == "hospital" else "verification_documents"
                preview = {"type": f"registration:{kind}:{field}", "id": target_id} if _private_reference(reference, prefix) else None
                documents.append({"name": field.removesuffix("_url"), "preview": preview})
        if kind in {"hospital", "branch"}:
            doc = HospitalDocument if kind == "hospital" else BranchDocument
            scope = doc.organization_id if kind == "hospital" else doc.branch_id
            state = doc.status if kind == "hospital" else doc.verification_status
            documents.extend({"name": name, "status": status, "preview": {"type": f"registration:{kind}:evidence_{doc_id}",
                                                                                 "id": target_id}} for doc_id, name, status in db.execute(
                select(doc.id, doc.document_type, state).where(scope == target_id, doc.is_deleted.is_(False)),
            ))
    elif kind == "draft":
        from routers.account import DRAFT_FIELDS

        draft = db.get(RoleDraft, (target_id, role))
        try:
            saved_fields = json.loads(draft.fields)
        except (TypeError, ValueError):
            saved_fields = {}
        details = {key: value for key, value in (saved_fields.items() if isinstance(saved_fields, dict) else ())
                   if key in DRAFT_FIELDS[role] and key not in {
                       "email", "adminEmail", "phone", "adminPhone", "mobile",
                   } and isinstance(value, (str, bool, int, float))}
    if row["identity_id"] and db.scalar(select(RoleEvidence.id).where(
        RoleEvidence.identity_id == row["identity_id"], RoleEvidence.role == row["role"],
    ).limit(1)):
        documents.append({"name": "professional_application_evidence",
                          "preview": {"type": f"account_{kind}", "id": target_id} if kind in VERIFICATION_TARGETS else None})
        summary["has_application_evidence"] = kind in VERIFICATION_TARGETS
    summary["has_verification_document"] = kind in {"doctor", "lab"} and any(
        doc["name"] == "verification_document" for doc in documents
    )

    user_id = row["user_id"]
    events = [
        and_(AuditLog.entity_type == "stakeholder_verification", AuditLog.entity_id == str(target_id),
             AuditLog.event_type.startswith(f"verification_{kind}_", autoescape=True)),
        and_(AuditLog.entity_type == f"registration_{kind}", AuditLog.entity_id == str(target_id),
             AuditLog.event_type == "registration_email_delivery"),
    ]
    if user_id is not None:
        events.append(and_(AuditLog.user_id == user_id, AuditLog.event_type.in_(
            (*INITIAL_EVENTS, "application_resubmitted", "OTP_GENERATED", "OTP_EMAIL_SENT", "OTP_VERIFIED",
             "verification_email_corrected", "governance_account_suspended", "governance_account_reactivated"),
        )))
        events.append(and_(AuditLog.user_id == user_id, AuditLog.entity_type == "registration_email",
                           AuditLog.event_type == "registration_email_delivery"))
    if kind == "draft":
        events.append(and_(AuditLog.entity_type == "registration_draft", AuditLog.entity_id == str(target_id),
                           AuditLog.event_type == f"registration_draft_saved_{role}"))
    if kind == "branch":
        events.append(and_(AuditLog.entity_type == "registration_branch", AuditLog.entity_id == str(target_id),
                           AuditLog.event_type.in_(("branch_registration_submitted", "verification_resend_requested"))))
    history = db.scalars(select(AuditLog).where(or_(*events)).order_by(AuditLog.id.desc()).limit(150)).all()
    relevant = [project_audit(item) for item in history if item.event_type != "registration_email_delivery"]
    summary["reviewer"] = _reviewer(db, row)
    delivery = [item for entry in history if entry.event_type == "registration_email_delivery"
                if (item := _recorded_mail(entry))]
    if kind == "branch":
        token_purposes = {f"BRANCH_OTP:{target_id}": "branch_owner_verification",
                          f"BRANCH_ADMIN_OTP:{target_id}": "branch_applicant_verification"}
        attempts = db.execute(select(EmailVerificationToken.email, EmailVerificationToken.created_at, EmailVerificationToken.token_type)
                              .where(EmailVerificationToken.token_type.in_(token_purposes))
                              .order_by(EmailVerificationToken.created_at.desc()).limit(30)).all()
        recorded = {(item["recipient"], item["attempted_at"], item["purpose"]) for item in delivery}
        for recipient, attempted, token_purpose in attempts:
            purpose = token_purposes[token_purpose]
            if (recipient, attempted, purpose) not in recorded:
                delivery.append({"recipient": recipient, "purpose": purpose, "attempted_at": attempted,
                                 "authorization": "not_recorded", "smtp": "not_recorded",
                                 "failure_reason": None, "inbox_receipt": "not_recorded"})
    elif kind not in {"patient", "draft"} and user_id is not None:
        tokens = db.execute(select(EmailVerificationToken.email, EmailVerificationToken.created_at)
                            .where(EmailVerificationToken.user_id == user_id,
                                   or_(EmailVerificationToken.token_type == "OTP",
                                       EmailVerificationToken.token_type.startswith("OTP:")))
                            .order_by(EmailVerificationToken.created_at.desc()).limit(30)).all()
        legacy_audit = [entry for entry in history if entry.event_type == "OTP_EMAIL_SENT"]
        next_attempt = datetime.max
        for recipient, attempted in tokens:
            next_attempt, upper = attempted, next_attempt
            if any(item["purpose"] == "registration_verification" and item["recipient"] == recipient
                   and attempted.replace(microsecond=0) <= item["attempted_at"] < upper for item in delivery):
                continue
            evidence = [entry for entry in legacy_audit if attempted.replace(microsecond=0) <= entry.created_at < upper]
            entry = evidence[0] if len(evidence) == 1 else None
            delivery.append({"recipient": recipient, "purpose": "registration_verification", "attempted_at": attempted,
                             "authorization": "not_recorded",
                             "smtp": "reported_accepted" if entry and entry.status == "SUCCESS" else "not_recorded",
                             "failure_reason": None, "inbox_receipt": "not_recorded"})
    return {"application": summary, "details": details, "documents": documents, "timeline": relevant,
            "email_delivery": sorted(delivery, key=lambda item: item["attempted_at"], reverse=True)}


def _private_reference(reference, directory):
    return isinstance(reference, str) and reference.removeprefix("/uploads/").startswith(directory + "/")


def evidence_reference(db, kind, target_id, field):
    if kind not in VERIFICATION_TARGETS:
        return None, None
    registration_row(db, kind, target_id)
    match = re.fullmatch(r"evidence_(\d{1,12})", field)
    if match and kind in {"branch", "hospital"}:
        doc = BranchDocument if kind == "branch" else HospitalDocument
        scope = doc.branch_id if kind == "branch" else doc.organization_id
        reference = doc.file_path if kind == "branch" else doc.document_url
        directory = "branch-document-v1" if kind == "branch" else "hospital_documents"
        return db.scalar(select(reference).where(doc.id == int(match[1]), scope == target_id,
                                                 doc.is_deleted.is_(False))), directory
    if field in DOCUMENTS.get(kind, ()):
        model, key = VERIFICATION_TARGETS[kind][:2]
        directory = "hospital_documents" if kind == "hospital" else "verification_documents"
        reference = db.scalar(select(getattr(model, field)).where(key == target_id))
        return (reference, directory) if _private_reference(reference, directory) else (None, None)
    return None, None


def applicant_verification_pending(db, user):
    if (user.verification_status or "").upper() in PENDING_CHECKS:
        return True
    tracked, verified = db.execute(select(
        exists(select(AuditLog.id).where(AuditLog.user_id == user.id, AuditLog.entity_type == "registration_account",
                                         AuditLog.event_type.in_(INITIAL_EVENTS))),
        exists(select(AuditLog.id).where(AuditLog.user_id == user.id, AuditLog.event_type == "OTP_VERIFIED",
                                         AuditLog.status == "SUCCESS")),
    )).one()
    return tracked and not verified
