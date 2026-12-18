from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import func, inspect
from sqlalchemy.orm import Session

from database import get_db
from lab_models import DiagnosticAssignment, DiagnosticResultVersion, LabOrder
from models import LabTechnician, Patient, User
from routers.api.v1.laboratory import (
    _appointment, _approved_lab, _assignments, _event, _lab_order_for_update,
    _notify_patient, _verified_doctor, diagnostic_schema_ready,
)
from security import get_current_user
from services.audit_service import log_privacy_event
from services.consent import require_record_consent, utc_now


router = APIRouter(prefix="/api/v1/laboratory", tags=["Structured Diagnostic Results"])
Number = Annotated[Decimal, Field(max_digits=20, decimal_places=8, allow_inf_nan=False)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
ValueText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class ResultParameter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Label
    numeric_value: Number | None = None
    text_value: ValueText | None = None
    unit: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)] | None = None
    reference_low: Number | None = None
    reference_high: Number | None = None
    reference_text: ValueText | None = None
    flag: Literal["Normal", "Low", "High", "Abnormal", "Critical"] | None = None
    source: Literal["manual", "ai_extracted"] = "manual"
    uncertain: bool = False

    @model_validator(mode="after")
    def validate_parameter(self):
        if (self.numeric_value is None) == (self.text_value is None):
            raise ValueError("Enter one numeric or text value")
        low, high, value = self.reference_low, self.reference_high, self.numeric_value
        if value is None and (low is not None or high is not None):
            raise ValueError("Numeric reference limits require a numeric result")
        if low is not None and high is not None and low > high:
            raise ValueError("Reference low must be less than or equal to reference high")
        calculated = None
        if low is not None or high is not None:
            if low is not None and value < low:
                calculated = "Low"
            elif high is not None and value > high:
                calculated = "High"
            elif low is not None and high is not None:
                calculated = "Normal"
        if calculated and self.flag in {"Normal", "Low", "High"} and self.flag != calculated:
            raise ValueError("Flag conflicts with the supplied reference limits")
        if self.flag is None:
            self.flag = calculated
        if self.uncertain and self.source != "ai_extracted":
            raise ValueError("Extraction uncertainty applies to AI-extracted values")
        return self


class ResultPanel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: int = Field(gt=0)
    parameters: list[ResultParameter] = Field(min_length=1, max_length=60)

    @model_validator(mode="after")
    def distinct_parameters(self):
        if len({parameter.name.casefold() for parameter in self.parameters}) != len(self.parameters):
            raise ValueError("Parameter names must be unique within a panel")
        return self


class DraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=0)
    revision: int = Field(ge=0)
    panels: list[ResultPanel] = Field(min_length=1, max_length=20)
    change_reason: ValueText | None = None


class FinalizeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)
    reviewed_ai_values: bool = False


def _ready(response: Response, db: Session = Depends(get_db)):
    diagnostic_schema_ready(db)
    if not inspect(db.connection()).has_table(DiagnosticResultVersion.__tablename__):
        raise HTTPException(status_code=503, detail="Structured results are awaiting their database migration")
    response.headers["Cache-Control"] = "private, no-store"


router.dependencies.append(Depends(_ready))


def _versions(db: Session, order_id: int):
    return db.query(DiagnosticResultVersion).filter_by(order_id=order_id).order_by(DiagnosticResultVersion.version.desc())


def _data(version: DiagnosticResultVersion):
    return {
        "version": version.version, "revision": version.revision, "status": version.status,
        "panels": version.panels, "change_reason": version.change_reason,
        "finalized_at": version.finalized_at.isoformat() + "Z" if version.finalized_at else None,
    }


def _require_original_report(entry: DiagnosticAssignment):
    if entry.order.status != "Completed" or not entry.report_id:
        raise HTTPException(status_code=409, detail="Upload the original report before entering structured results")


def _audit_version(db: Session, tech: LabTechnician, entry: DiagnosticAssignment, version: DiagnosticResultVersion, action: str):
    log_privacy_event(db, actor_id=tech.user_id, actor_role="lab_tech", resource="diagnostic_result_version",
                      resource_id=version.id, action=action, organization_id=entry.organization_id, commit=False)


def _panels(entry: DiagnosticAssignment, request: DraftRequest):
    items = {item.id: item for item in entry.order.items if not item.is_deleted}
    if len({panel.item_id for panel in request.panels}) != len(request.panels):
        raise HTTPException(status_code=422, detail="Select each test panel only once")
    results = []
    for panel in request.panels:
        item = items.get(panel.item_id)
        if not item:
            raise HTTPException(status_code=422, detail="Each panel must belong to this order")
        results.append({
            **panel.model_dump(mode="json"), "test_name": item.test_name, "category": item.category,
        })
    return results


@router.get("/orders/{uid}/result-workspace")
def result_workspace(uid: str, tech: LabTechnician = Depends(_approved_lab), db: Session = Depends(get_db)):
    entry = _lab_order_for_update(db, uid, tech.laboratory_id)
    _require_original_report(entry)
    results = [_data(version) for version in _versions(db, entry.order_id).all()]
    panels = [{"id": item.id, "test_name": item.test_name} for item in entry.order.items if not item.is_deleted]
    _event(db, tech.user, entry, "diagnostic_result_workspace_read")
    db.commit()
    return {"versions": results, "panels": panels}


@router.put("/orders/{uid}/result-draft")
def save_draft(uid: str, request: DraftRequest, tech: LabTechnician = Depends(_approved_lab), db: Session = Depends(get_db)):
    entry = _lab_order_for_update(db, uid, tech.laboratory_id)
    _require_original_report(entry)
    latest = _versions(db, entry.order_id).with_for_update().first()
    if request.version != (latest.version if latest else 0):
        raise HTTPException(status_code=409, detail="Results changed. Reload before continuing")
    if latest and latest.status == "Draft":
        if request.revision != latest.revision:
            raise HTTPException(status_code=409, detail="The draft changed. Reload before saving")
        draft = latest
        draft.revision += 1
    else:
        if request.revision != 0:
            raise HTTPException(status_code=409, detail="Reload before creating a draft")
        draft = DiagnosticResultVersion(
            order_id=entry.order_id, report_id=entry.report_id, version=request.version + 1,
            revision=1, status="Draft", updated_by=tech.user_id,
        )
        db.add(draft)
    if draft.version > 1 and not request.change_reason:
        raise HTTPException(status_code=422, detail="A reason is required for corrections")
    draft.panels = _panels(entry, request)
    draft.change_reason = request.change_reason if draft.version > 1 else None
    draft.updated_by = tech.user_id
    db.flush()
    _audit_version(db, tech, entry, draft, "diagnostic_result_draft_saved")
    result = _data(draft)
    db.commit()
    return result


@router.post("/orders/{uid}/results/{version}/finalize")
def finalize(uid: str, version: int, request: FinalizeRequest,
             tech: LabTechnician = Depends(_approved_lab), db: Session = Depends(get_db)):
    entry = _lab_order_for_update(db, uid, tech.laboratory_id)
    _require_original_report(entry)
    draft = _versions(db, entry.order_id).with_for_update().first()
    if not draft or draft.version != version or draft.revision != request.revision:
        raise HTTPException(status_code=409, detail="Reload the latest draft before finalizing")
    if draft.status == "Finalized":
        return _data(draft)
    if {panel["item_id"] for panel in draft.panels} != {item.id for item in entry.order.items if not item.is_deleted}:
        raise HTTPException(status_code=422, detail="Enter a result for every ordered panel before finalizing")
    contains_ai = any(parameter["source"] == "ai_extracted" for panel in draft.panels for parameter in panel["parameters"])
    if contains_ai and not request.reviewed_ai_values:
        raise HTTPException(status_code=422, detail="Review all AI-extracted values against the original report before release")
    draft.status = "Finalized"
    draft.reviewed_by = tech.user_id
    draft.finalized_at = utc_now().replace(microsecond=0)
    _audit_version(db, tech, entry, draft, "diagnostic_result_corrected" if version > 1 else "diagnostic_result_finalized")
    _notify_patient(db, entry, "Corrected diagnostic results ready" if version > 1 else "Structured diagnostic results ready")
    result = _data(draft)
    db.commit()
    try:
        if entry.order.appointment_id:
            from appointment_models import Appointment
            from services.surveillance_pipeline import upsert_consultation_report
            from surveillance_models import ConsultationReport
            apt = db.get(Appointment, entry.order.appointment_id)
            if apt:
                existing_rep = db.query(ConsultationReport).filter_by(appointment_id=apt.id).first()
                if apt.status == "Completed" or (existing_rep and existing_rep.is_finalized):
                    upsert_consultation_report(
                        db, apt, entry.doctor_id,
                        finalize=True,
                        change_reason=f"lab_result_v{version}",
                        process_immediately=False,
                    )
                    db.commit()
    except Exception:
        db.rollback()
    return result


def _consent_for_results(db: Session, patient_id: int, doctor_id: int):
    db.query(Patient.id).filter_by(id=patient_id).with_for_update().one()
    return require_record_consent(db, patient_id=patient_id, doctor_id=doctor_id,
                                  action="diagnostic_result_read", lock=True)


@router.get("/orders/{uid}/results")
def read_results(uid: str, actor: User = Depends(get_current_user), db: Session = Depends(get_db)):
    query = _assignments(db).filter(LabOrder.order_uid == uid, LabOrder.status == "Completed")
    if actor.role == "patient":
        query = query.join(Patient, LabOrder.patient_id == Patient.id).filter(Patient.user_id == actor.id)
    elif actor.role == "doctor":
        _verified_doctor(db, actor)
        query = query.filter(DiagnosticAssignment.doctor_id == actor.id)
    else:
        raise HTTPException(status_code=403, detail="Results are available to the patient and ordering doctor")
    entry = query.first()
    if not entry:
        raise HTTPException(status_code=404, detail="Completed diagnostic order not found")
    consent_id = _consent_for_results(db, entry.order.patient_id, actor.id) if actor.role == "doctor" else None
    versions = [_data(version) for version in _versions(db, entry.order_id).filter_by(status="Finalized").all()]
    _event(db, actor, entry, "diagnostic_result_read", consent_id=consent_id)
    db.commit()
    return {"versions": versions}


@router.get("/appointments/{reference}/result-history")
def result_history(reference: str, actor: User = Depends(get_current_user), db: Session = Depends(get_db)):
    appointment = _appointment(db, reference, actor)
    consent_id = _consent_for_results(db, appointment.patient_id, actor.id)
    latest = db.query(
        DiagnosticResultVersion.order_id,
        func.max(DiagnosticResultVersion.version).label("version"),
    ).join(DiagnosticAssignment).join(LabOrder).filter(
        LabOrder.patient_id == appointment.patient_id, DiagnosticAssignment.doctor_id == actor.id,
        LabOrder.status == "Completed", LabOrder.is_deleted.is_(False),
        DiagnosticResultVersion.status == "Finalized",
    ).group_by(DiagnosticResultVersion.order_id).subquery()
    rows = db.query(DiagnosticResultVersion, LabOrder, DiagnosticAssignment).join(
        latest, (latest.c.order_id == DiagnosticResultVersion.order_id) & (latest.c.version == DiagnosticResultVersion.version),
    ).join(
        LabOrder, LabOrder.id == DiagnosticResultVersion.order_id,
    ).join(
        DiagnosticAssignment, DiagnosticAssignment.order_id == LabOrder.id,
    ).order_by(LabOrder.created_at.desc(), LabOrder.id.desc()).limit(100).all()
    result = []
    for version, order, entry in rows:
        result.append({
            **_data(version), "order_uid": order.order_uid,
            "ordered_at": order.created_at.isoformat() + "Z" if order.created_at else None,
        })
        _event(db, actor, entry, "diagnostic_result_history_read", consent_id=consent_id)
    db.commit()
    return {"items": result}
