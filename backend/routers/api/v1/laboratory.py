from collections import Counter
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID
from io import BytesIO

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import and_, false, inspect, or_
from sqlalchemy.orm import Session, joinedload, selectinload

from appointment_models import Appointment
from database import get_db
from dependencies.patient_profile import get_active_patient
from lab_models import BranchLaboratoryAffiliation, DIAGNOSTIC_REPORT_TYPE, DiagnosticAssignment, LabOrder, LabOrderItem, SampleCollection
from models import Doctor, Laboratory, LabTechnician, MedicalRecord, Patient, User
from notification_models import Notification
from org_models import Branch, BranchDoctorAffiliation, Department, Organization, OrganizationLab
from routers.lab import _current_user_from_token as authenticated_technician
from security import get_current_user
from services import private_files
from services.audit_service import log_privacy_event
from services.consent import active_consent, require_record_consent, utc_now

router = APIRouter(prefix="/api/v1/laboratory", tags=["Diagnostic Orders"])
APPROVED = ("APPROVED", "VERIFIED")
CONSULTATION_STATUSES = ("In Progress", "Consultation Started", "Lab Tests Ordered", "Prescription Generated")
TRANSITIONS = {
    "Ordered": {"Accepted", "Rejected"},
    "Accepted": {"Collected"},
    "Collected": {"Processing"},
}
MAX_REPORT_BYTES = 10 * 1024 * 1024
ReportExtension = Literal[".pdf", ".png", ".jpg", ".jpeg"]
REPORT_SIGNATURES: dict[ReportExtension, bytes] = {
    ".pdf": b"%PDF-", ".png": b"\x89PNG\r\n\x1a\n", ".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff",
}


class OrderItemRequest(BaseModel):
    category: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    test_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class OrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    appointment_id: Annotated[str, StringConstraints(min_length=1, max_length=36)]
    laboratory_id: int = Field(gt=0)
    request_id: UUID
    priority: Literal["Routine", "Urgent", "STAT"] = "Routine"
    items: list[OrderItemRequest] = Field(min_length=1, max_length=20)


class StatusRequest(BaseModel):
    status: Literal["Accepted", "Rejected", "Collected", "Processing"]
    sample_type: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)] | None = None


def diagnostic_schema_ready(db: Session = Depends(get_db)):
    if not inspect(db.connection()).has_table(DiagnosticAssignment.__tablename__):
        raise HTTPException(status_code=503, detail="Diagnostic order workflow is awaiting its database migration")


router.dependencies.append(Depends(diagnostic_schema_ready))


def _verified_doctor(db: Session, user: User, *, lock: bool = False) -> Doctor:
    if user.role != "doctor" or (user.verification_status or "").upper() not in APPROVED:
        raise HTTPException(status_code=403, detail="An approved doctor account is required")
    query = db.query(Doctor).filter(Doctor.user_id == user.id, Doctor.is_verified.is_(True),
                                    Doctor.verification_status.in_(APPROVED))
    doctor = (query.with_for_update() if lock else query).first()
    if not doctor:
        raise HTTPException(status_code=403, detail="A verified doctor profile is required")
    return doctor


def _appointment(db: Session, reference: str, actor: User, *, lock: bool = False) -> Appointment:
    _verified_doctor(db, actor, lock=lock)
    field = Appointment.id == int(reference) if reference.isdecimal() and len(reference) <= 10 else Appointment.appointment_uid == reference
    query = db.query(Appointment).filter(field, Appointment.doctor_id == actor.id, Appointment.is_deleted.is_(False))
    appointment = (query.with_for_update() if lock else query).first()
    if not appointment:
        raise HTTPException(status_code=404, detail="Assigned appointment not found")
    return appointment


def _lab_choices(db: Session, appointment: Appointment, *, laboratory_id: int | None = None):
    labs = db.query(Laboratory).filter(Laboratory.is_active.is_(True), Laboratory.verification_status.in_(APPROVED))
    active_link = db.query(OrganizationLab.id).filter(
        OrganizationLab.laboratory_id == Laboratory.id, OrganizationLab.is_deleted.is_(False),
    )
    branch_schema = inspect(db.connection()).has_table(BranchLaboratoryAffiliation.__tablename__)
    branch_links = db.query(BranchLaboratoryAffiliation).filter(
        BranchLaboratoryAffiliation.laboratory_id == Laboratory.id,
    )
    if appointment.branch_id is None:
        if appointment.department_id is not None:
            raise HTTPException(status_code=403, detail="Appointment department has no assigned branch")
        branch = None
    else:
        branch = _eligible_branch(db, appointment, lock=laboratory_id is not None)

    organization_id = branch.organization_id if branch else None
    if laboratory_id is not None:
        # Branch affiliation edits lock the same branch and laboratory rows in this order.
        labs = labs.filter(Laboratory.id == laboratory_id)
        if labs.with_for_update().first() is None:
            return organization_id, labs.filter(false())
        legacy = db.query(OrganizationLab.id).filter_by(laboratory_id=laboratory_id, is_deleted=False)
        links = db.query(BranchLaboratoryAffiliation).filter_by(laboratory_id=laboratory_id)
        if branch is None:
            linked = legacy.with_for_update().first() or (
                branch_schema and links.filter_by(status="Active").with_for_update().first()
            )
            return None, labs.filter(false()) if linked else labs
        explicit = links.filter_by(branch_id=branch.id).with_for_update().first() if branch_schema else None
        eligible = explicit.status == "Active" if explicit else legacy.filter_by(
            organization_id=branch.organization_id,
        ).with_for_update().first() is not None
        return organization_id, labs if eligible else labs.filter(false())

    if branch is None:
        labs = labs.filter(~active_link.exists())
        if branch_schema:
            labs = labs.filter(~branch_links.filter_by(status="Active").exists())
        return None, labs
    inherited = active_link.filter(OrganizationLab.organization_id == branch.organization_id).exists()
    if branch_schema:
        explicit = branch_links.filter_by(branch_id=branch.id)
        return organization_id, labs.filter(or_(explicit.filter_by(status="Active").exists(), and_(~explicit.exists(), inherited)))
    return organization_id, labs.filter(inherited)


def _eligible_branch(db: Session, appointment: Appointment, *, lock: bool):
    query = db.query(Branch).join(Organization).filter(
        Branch.id == appointment.branch_id, Branch.status == "ACTIVE", Branch.is_deleted.is_(False),
        Organization.status == "ACTIVE", Organization.is_deleted.is_(False),
        Organization.verification_status.in_(APPROVED),
    )
    branch = (query.with_for_update() if lock else query).first()
    if not branch:
        raise HTTPException(status_code=403, detail="The appointment branch is unavailable")
    affiliation = db.query(BranchDoctorAffiliation.id).filter(
        BranchDoctorAffiliation.branch_id == branch.id,
        BranchDoctorAffiliation.doctor_id == appointment.doctor_id, BranchDoctorAffiliation.status == "ACTIVE",
        BranchDoctorAffiliation.is_deleted.is_(False),
    )
    if appointment.department_id is not None:
        department = db.get(Department, appointment.department_id)
        if not department or department.branch_id != branch.id or department.is_deleted or not department.is_active:
            raise HTTPException(status_code=403, detail="The appointment department is unavailable")
        affiliation = affiliation.filter(BranchDoctorAffiliation.department_id == department.id)
    if not affiliation.first():
        raise HTTPException(status_code=403, detail="An active doctor affiliation is required for this appointment")
    return branch


def _assignments(db: Session):
    return db.query(DiagnosticAssignment).join(LabOrder).filter(LabOrder.is_deleted.is_(False))


def _assignment_list(query):
    order = joinedload(DiagnosticAssignment.order)
    return query.options(
        joinedload(DiagnosticAssignment.laboratory),
        order.selectinload(LabOrder.items),
        order.joinedload(LabOrder.collection),
    ).order_by(LabOrder.id.desc())


def _data(entry: DiagnosticAssignment, *, expose_report: bool = True) -> dict:
    order = entry.order
    return {
        "order_uid": order.order_uid, "status": order.status, "priority": order.priority,
        "laboratory": entry.laboratory.name, "created_at": order.created_at,
        "items": [{"test_name": item.test_name, "category": item.category} for item in order.items if not item.is_deleted],
        "sample_type": order.collection.sample_type if order.collection else None,
        "sample_collected_at": order.collection.collection_time if order.collection else None,
        "report_url": f"/api/v1/laboratory/orders/{order.order_uid}/report" if expose_report and entry.report_id else None,
    }


def _event(db: Session, actor: User, entry: DiagnosticAssignment, event: str, *, consent_id: int | None = None):
    log_privacy_event(
        db, actor_id=actor.id, actor_role=actor.role, resource="diagnostic_order",
        resource_id=entry.order_id, action=event, organization_id=entry.organization_id,
        consent_id=consent_id, commit=False,
    )


def _notify_patient(db: Session, entry: DiagnosticAssignment, title: str):
    patient = db.get(Patient, entry.order.patient_id)
    db.add(Notification(
        user_id=patient.user_id, recipient_role="patient", title=title,
        message="View the update in your diagnostic orders.", category="Laboratory",
        source_module="diagnostics", entity_uid=entry.order.order_uid, action_url="/dashboard/diagnostics",
    ))


def _approved_lab(tech: LabTechnician = Depends(authenticated_technician)) -> LabTechnician:
    if (tech.laboratory.verification_status or "").upper() not in APPROVED:
        raise HTTPException(status_code=403, detail="An approved laboratory is required")
    return tech


def _lab_order_for_update(db: Session, uid: str, laboratory_id: int) -> DiagnosticAssignment:
    order = joinedload(DiagnosticAssignment.order)
    assignment = _assignments(db).filter(
        LabOrder.order_uid == uid, DiagnosticAssignment.laboratory_id == laboratory_id,
    ).options(order.joinedload(LabOrder.items), order.joinedload(LabOrder.collection)).with_for_update().one_or_none()
    if not assignment:
        raise HTTPException(status_code=404, detail="Diagnostic order not found")
    return assignment


@router.get("/appointments/{reference}/laboratories")
def available_labs(reference: str, db: Session = Depends(get_db), actor: User = Depends(get_current_user)):
    appointment = _appointment(db, reference, actor)
    require_record_consent(db, patient_id=appointment.patient_id, doctor_id=actor.id, action="diagnostic_order_access")
    if appointment.status not in CONSULTATION_STATUSES:
        return {"items": []}
    _, labs = _lab_choices(db, appointment)
    return {"items": [{"id": row.id, "name": row.name} for row in labs.order_by(Laboratory.name).all()]}


@router.post("/orders")
def create_order(request: OrderRequest, db: Session = Depends(get_db), actor: User = Depends(get_current_user)):
    appointment = _appointment(db, request.appointment_id, actor, lock=True)
    db.query(Patient.id).filter_by(id=appointment.patient_id).with_for_update().one()
    consent_id = require_record_consent(db, patient_id=appointment.patient_id, doctor_id=actor.id,
                                        action="diagnostic_order_create", lock=True)
    payload = request.model_copy(update={"appointment_id": str(appointment.id)})
    fingerprint = sha256(payload.model_dump_json().encode("utf-8")).hexdigest()
    order_data = joinedload(DiagnosticAssignment.order)
    existing = db.query(DiagnosticAssignment).filter_by(
        doctor_id=actor.id, request_id=str(request.request_id),
    ).options(
        order_data.joinedload(LabOrder.items), order_data.joinedload(LabOrder.collection),
    ).with_for_update().one_or_none()
    if existing:
        if existing.request_fingerprint != fingerprint:
            raise HTTPException(status_code=409, detail="This request ID was already used for a different order")
        return _data(existing)
    if appointment.status not in CONSULTATION_STATUSES:
        raise HTTPException(status_code=409, detail="Diagnostic orders require an in-progress consultation")
    organization_id, labs = _lab_choices(db, appointment, laboratory_id=request.laboratory_id)
    laboratory = labs.with_for_update().first()
    if not laboratory:
        raise HTTPException(status_code=403, detail="The laboratory is unavailable for this appointment")
    order = LabOrder(
        appointment_id=appointment.id, doctor_id=actor.id, patient_id=appointment.patient_id,
        status="Ordered", priority=request.priority, created_by=actor.id,
        items=[LabOrderItem(**item.model_dump(), status="Ordered", created_by=actor.id) for item in request.items],
    )
    assignment = DiagnosticAssignment(
        order=order, laboratory=laboratory, doctor_id=actor.id, organization_id=organization_id,
        branch_id=appointment.branch_id, request_id=str(request.request_id), request_fingerprint=fingerprint,
    )
    db.add(assignment)
    db.flush()
    _event(db, actor, assignment, "diagnostic_order_created", consent_id=consent_id)
    _notify_patient(db, assignment, "Diagnostic tests ordered")
    response = _data(assignment)
    db.commit()
    return response


@router.get("/appointments/{reference}/orders")
def consultation_orders(reference: str, db: Session = Depends(get_db), actor: User = Depends(get_current_user)):
    appointment = _appointment(db, reference, actor)
    consent_id = require_record_consent(db, patient_id=appointment.patient_id, doctor_id=actor.id, action="diagnostic_order_read")
    entries = _assignment_list(_assignments(db).filter(LabOrder.appointment_id == appointment.id,
                                                      DiagnosticAssignment.doctor_id == actor.id)).all()
    result = [_data(entry) for entry in entries]
    for entry in entries:
        _event(db, actor, entry, "diagnostic_order_read", consent_id=consent_id)
    if entries:
        db.commit()
    return {"items": result}


@router.get("/patient/orders")
def patient_orders(patient: Patient = Depends(get_active_patient), db: Session = Depends(get_db)):
    entries = _assignment_list(_assignments(db).filter(LabOrder.patient_id == patient.id)).all()
    result = [_data(entry) for entry in entries]
    log_privacy_event(db, actor_id=patient.user_id, actor_role="patient", resource="patient",
                      resource_id=patient.id, action="diagnostic_order_read")
    return {"items": result}


@router.get("/queue")
def lab_queue(tech: LabTechnician = Depends(_approved_lab), db: Session = Depends(get_db)):
    entries = _assignment_list(_assignments(db).filter(DiagnosticAssignment.laboratory_id == tech.laboratory_id)).all()
    patients = {
        patient.id: patient for patient in db.query(Patient).filter(
            Patient.id.in_({entry.order.patient_id for entry in entries})
        )
    }
    result = [
        {
            **_data(entry, expose_report=False),
            "patient_reference": patients[entry.order.patient_id].patient_uid,
            "patient_name": patients[entry.order.patient_id].full_name,
            "report_url": f"/lab/reports/{entry.report_id}/file" if entry.report_id else None,
        }
        for entry in entries
    ]
    counts = Counter(entry.order.status for entry in entries)
    log_privacy_event(db, actor_id=tech.user_id, actor_role="lab_tech", resource="laboratory",
                      resource_id=tech.laboratory_id, action="diagnostic_queue_read")
    return {"items": result, "counts": dict(counts)}


@router.patch("/orders/{uid}/status")
def change_status(uid: str, request: StatusRequest, tech: LabTechnician = Depends(_approved_lab), db: Session = Depends(get_db)):
    entry = _lab_order_for_update(db, uid, tech.laboratory_id)
    order = entry.order
    if order.status == request.status:
        if request.status == "Collected" and (not order.collection or order.collection.sample_type != request.sample_type):
            raise HTTPException(status_code=409, detail="The saved sample type differs from this request")
        return _data(entry)
    if request.status not in TRANSITIONS.get(order.status, set()):
        raise HTTPException(status_code=409, detail=f"Cannot move from {order.status} to {request.status}")
    if request.status == "Collected":
        if not request.sample_type:
            raise HTTPException(status_code=422, detail="Sample type is required")
        order.collection = SampleCollection(
            sample_type=request.sample_type, technician_id=tech.user_id, collection_time=utc_now(),
            status="Collected", created_by=tech.user_id,
        )
    order.status = request.status
    order.updated_by = tech.user_id
    for item in order.items:
        item.status = order.status
    _event(db, tech.user, entry, f"diagnostic_order_{order.status.lower()}")
    _notify_patient(db, entry, f"Diagnostic order: {order.status.lower()}")
    result = _data(entry)
    db.commit()
    return result


@router.post("/orders/{uid}/report")
def upload_report(
    uid: str, file: UploadFile = File(...), tech: LabTechnician = Depends(_approved_lab), db: Session = Depends(get_db),
):
    entry = _lab_order_for_update(db, uid, tech.laboratory_id)
    filename = Path((file.filename or "").replace("\\", "/")).name
    extension = Path(filename).suffix.lower()
    content = file.file.read(MAX_REPORT_BYTES + 1)
    if len(content) > MAX_REPORT_BYTES:
        raise HTTPException(status_code=413, detail="Diagnostic reports must be at most 10 MB")
    signature = REPORT_SIGNATURES.get(extension)
    if not signature or not content.startswith(signature):
        raise HTTPException(status_code=415, detail="Upload a PDF, PNG or JPEG diagnostic report")
    if entry.report_id:
        report = db.get(MedicalRecord, entry.report_id, with_for_update=True)
        if sha256(private_files.resolve_upload(report.file_url).read_bytes()).digest() != sha256(content).digest():
            raise HTTPException(status_code=409, detail="This order already has a completed report")
        return _data(entry)
    if entry.order.status != "Processing":
        raise HTTPException(status_code=409, detail="Only an order in processing can receive a completed report")

    reference = private_files.store_upload(BytesIO(content), extension)
    try:
        record = MedicalRecord(
            patient_id=entry.order.patient_id, uploaded_by=tech.user_id,
            laboratory_id=tech.laboratory_id, technician_id=tech.id, record_type="report",
            document_type=DIAGNOSTIC_REPORT_TYPE, document_title="Diagnostic report",
            verification_status="verified", original_filename=private_files.safe_filename(filename), file_url=reference,
        )
        db.add(record)
        db.flush()
        entry.report_id = record.id
        entry.order.status = "Completed"
        entry.order.updated_by = tech.user_id
        for item in entry.order.items:
            item.status = "Completed"
        _event(db, tech.user, entry, "diagnostic_report_uploaded")
        _notify_patient(db, entry, "Diagnostic report ready")
        if active_consent(db, patient_id=entry.order.patient_id, doctor_id=entry.doctor_id):
            appointment = db.get(Appointment, entry.order.appointment_id)
            db.add(Notification(
                user_id=entry.doctor_id, recipient_role="doctor", title="Diagnostic report ready",
                message="Open the consultation to view the report if you still have patient approval.",
                category="Laboratory", source_module="diagnostics", entity_uid=entry.order.order_uid,
                action_url=f"/doctor/consultation/{appointment.appointment_uid}",
            ))
        db.flush()
        result = _data(entry)
    except Exception:
        db.rollback()
        private_files.discard_upload(reference)
        raise
    # Retain the private file if the connection fails while acknowledging COMMIT.
    db.commit()
    return result


@router.get("/orders/{uid}/report")
def download_report(uid: str, actor: User = Depends(get_current_user), db: Session = Depends(get_db)):
    query = _assignments(db).filter(LabOrder.order_uid == uid, LabOrder.status == "Completed",
                                    DiagnosticAssignment.report_id.is_not(None))
    if actor.role == "patient":
        query = query.join(Patient, LabOrder.patient_id == Patient.id).filter(Patient.user_id == actor.id)
    elif actor.role == "doctor":
        _verified_doctor(db, actor)
        query = query.filter(DiagnosticAssignment.doctor_id == actor.id)
    else:
        raise HTTPException(status_code=403, detail="Report access is limited to the patient and ordering doctor")
    entry = query.first()
    if not entry:
        raise HTTPException(status_code=404, detail="Diagnostic report not found")
    consent_id = None
    if actor.role == "doctor":
        db.query(Patient.id).filter_by(id=entry.order.patient_id).with_for_update().one()
        consent_id = require_record_consent(db, patient_id=entry.order.patient_id, doctor_id=actor.id,
                                            action="diagnostic_report_download", lock=True)
    record = db.get(MedicalRecord, entry.report_id)
    response = private_files.private_file(private_files.resolve_upload(record.file_url), record.original_filename)
    _event(db, actor, entry, "diagnostic_report_download", consent_id=consent_id)
    db.commit()
    return response
