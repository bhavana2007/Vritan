from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy import inspect, or_
from sqlalchemy.orm import Session

from database import get_db
from lab_models import BranchLaboratoryAffiliation
from models import AuditLog, Laboratory, LabTechnician, User
from org_models import Branch, Organization, OrganizationLab, OrganizationMembership
from routers.api.v1.laboratory import APPROVED, _approved_lab
from security import get_current_user
from services.audit_service import log_privacy_event
from services.identity import authorized_branch_memberships


router = APIRouter(prefix="/api/v1/laboratory/affiliations", tags=["Branch Laboratory Affiliations"])


class AdminAction(BaseModel):
    action: Literal["request", "suspend", "reactivate", "terminate"]


class LabDecision(BaseModel):
    decision: Literal["accept", "reject"]


def _ready(response: Response, db: Session = Depends(get_db)):
    if not inspect(db.connection()).has_table(BranchLaboratoryAffiliation.__tablename__):
        raise HTTPException(status_code=503, detail="Branch affiliations are awaiting their database migration")
    response.headers["Cache-Control"] = "private, no-store"


router.dependencies.append(Depends(_ready))


def _branch_memberships(db: Session, actor: User):
    if actor.role not in {"hospital_admin", "branch_admin"} or (actor.verification_status or "").upper() != "APPROVED":
        raise HTTPException(status_code=403, detail="An approved hospital or branch administrator is required")
    if actor.role == "branch_admin":
        branch_ids = [member.branch_id for member in authorized_branch_memberships(db, actor)]
        return db.query(Branch).filter(Branch.id.in_(branch_ids))
    membership = db.query(OrganizationMembership.id).filter(
        OrganizationMembership.organization_id == Branch.organization_id,
        OrganizationMembership.user_id == actor.id, OrganizationMembership.status == "ACTIVE",
        OrganizationMembership.is_deleted.is_(False),
        OrganizationMembership.role == "admin",
        or_(OrganizationMembership.branch_id.is_(None), OrganizationMembership.branch_id == Branch.id),
    )
    return db.query(Branch).filter(Branch.is_deleted.is_(False), membership.exists())


def _admin_branch(db: Session, actor: User, branch_id: int, *, lock: bool = False):
    query = _branch_memberships(db, actor).filter(Branch.id == branch_id)
    branch = (query.with_for_update() if lock else query).first()
    if not branch:
        raise HTTPException(status_code=404, detail="Branch not found")
    return branch


def _active_branch(branch: Branch):
    organization = branch.organization
    return (not branch.is_deleted and branch.status == "ACTIVE" and not organization.is_deleted
            and organization.status == "ACTIVE" and (organization.verification_status or "").upper() in APPROVED)


def _approved_labs(db: Session):
    return db.query(Laboratory).filter(Laboratory.is_active.is_(True), Laboratory.verification_status.in_(APPROVED))


def _history(db: Session, affiliation_ids: list[int]):
    if not affiliation_ids:
        return {}
    events = db.query(AuditLog).filter(
        AuditLog.entity_type == "branch_laboratory_affiliation",
        AuditLog.entity_id.in_([str(ident) for ident in affiliation_ids]),
    ).order_by(AuditLog.id.desc()).all()
    history = {}
    for event in events:
        history.setdefault(int(event.entity_id), []).append({
            "event": event.event_type.removeprefix("branch_laboratory_"),
            "at": event.created_at.isoformat() + "Z" if event.created_at else None,
        })
    return history


def _data(branch: Branch, lab: Laboratory, affiliation: BranchLaboratoryAffiliation | None, history=None):
    return {
        "id": affiliation.id if affiliation else None,
        "branch_id": branch.id, "branch": branch.name, "organization": branch.organization.name,
        "laboratory_id": lab.id, "laboratory": lab.name, "status": affiliation.status if affiliation else "Active",
        "inherited": affiliation is None, "history": history or [],
    }


def _transition(db: Session, branch: Branch, lab: Laboratory, affiliation: BranchLaboratoryAffiliation | None,
                actor: User, status: str):
    if affiliation and affiliation.status == status:
        result = _data(branch, lab, affiliation)
        db.commit()
        return result
    if affiliation is None:
        affiliation = BranchLaboratoryAffiliation(branch_id=branch.id, laboratory_id=lab.id, updated_by=actor.id)
        db.add(affiliation)
    affiliation.status = status
    affiliation.updated_by = actor.id
    db.flush()
    log_privacy_event(db, actor_id=actor.id, actor_role=actor.role, resource="branch_laboratory_affiliation",
                      resource_id=affiliation.id, action=f"branch_laboratory_{status.lower()}",
                      organization_id=branch.organization_id, commit=False)
    result = _data(branch, lab, affiliation)
    db.commit()
    return result


@router.get("/branches")
def admin_branches(actor: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return {"items": [{"id": branch.id, "name": branch.name, "organization": branch.organization.name}
                      for branch in _branch_memberships(db, actor).order_by(Branch.name).all()]}


@router.get("/branches/{branch_id}")
def branch_affiliations(branch_id: int, actor: User = Depends(get_current_user), db: Session = Depends(get_db)):
    branch = _admin_branch(db, actor, branch_id)
    explicit = db.query(BranchLaboratoryAffiliation, Laboratory).join(Laboratory).filter(
        BranchLaboratoryAffiliation.branch_id == branch.id,
    ).order_by(Laboratory.name).all()
    history = _history(db, [entry.id for entry, _ in explicit])
    inherited = _approved_labs(db).join(OrganizationLab).filter(
        OrganizationLab.organization_id == branch.organization_id, OrganizationLab.is_deleted.is_(False),
        Laboratory.id.notin_([lab.id for _, lab in explicit]),
    ).order_by(Laboratory.name).all()
    items = [_data(branch, lab, entry, history.get(entry.id)) for entry, lab in explicit]
    items.extend(_data(branch, lab, None) for lab in inherited)
    return {"items": items, "laboratories": [{"id": lab.id, "name": lab.name}
                                              for lab in _approved_labs(db).order_by(Laboratory.name).all()]}


@router.put("/branches/{branch_id}/laboratories/{laboratory_id}")
def manage_affiliation(branch_id: int, laboratory_id: int, request: AdminAction,
                       actor: User = Depends(get_current_user), db: Session = Depends(get_db)):
    branch = _admin_branch(db, actor, branch_id, lock=True)
    lab = db.get(Laboratory, laboratory_id, with_for_update=True)
    if not lab:
        raise HTTPException(status_code=404, detail="Laboratory not found")
    affiliation = db.query(BranchLaboratoryAffiliation).filter_by(
        branch_id=branch.id, laboratory_id=lab.id,
    ).with_for_update().first()
    inherited = db.query(OrganizationLab.id).filter_by(
        organization_id=branch.organization_id, laboratory_id=lab.id, is_deleted=False,
    ).with_for_update().first() if affiliation is None else None
    current = affiliation.status if affiliation else ("Active" if inherited else None)
    statuses = {"request": "Pending", "suspend": "Suspended", "reactivate": "Active", "terminate": "Terminated"}
    allowed = {
        "request": {None, "Pending", "Rejected", "Terminated"}, "suspend": {"Active", "Suspended"},
        "reactivate": {"Suspended", "Active"}, "terminate": {"Active", "Suspended", "Pending", "Terminated"},
    }
    if current not in allowed[request.action]:
        raise HTTPException(status_code=409, detail="This action is unavailable for the current affiliation status")
    if request.action in {"request", "reactivate"} and (
        not _active_branch(branch) or not lab.is_active or (lab.verification_status or "").upper() not in APPROVED
    ):
        raise HTTPException(status_code=409, detail="An active branch and approved laboratory are required")
    if request.action == "reactivate" and inherited:
        return _data(branch, lab, None)
    return _transition(db, branch, lab, affiliation, actor, statuses[request.action])


@router.get("/laboratory")
def laboratory_affiliations(tech: LabTechnician = Depends(_approved_lab), db: Session = Depends(get_db)):
    rows = db.query(BranchLaboratoryAffiliation, Branch).join(Branch).filter(
        BranchLaboratoryAffiliation.laboratory_id == tech.laboratory_id, Branch.is_deleted.is_(False),
    ).order_by(Branch.name).all()
    history = _history(db, [entry.id for entry, _ in rows])
    return {"items": [_data(branch, tech.laboratory, entry, history.get(entry.id)) for entry, branch in rows]}


@router.put("/laboratory/{affiliation_id}")
def decide_affiliation(affiliation_id: int, request: LabDecision,
                       tech: LabTechnician = Depends(_approved_lab), db: Session = Depends(get_db)):
    branch_id = db.query(BranchLaboratoryAffiliation.branch_id).filter_by(
        id=affiliation_id, laboratory_id=tech.laboratory_id,
    ).scalar()
    if not branch_id:
        raise HTTPException(status_code=404, detail="Affiliation not found")
    branch = db.get(Branch, branch_id, with_for_update=True)
    lab = db.get(Laboratory, tech.laboratory_id, with_for_update=True, populate_existing=True)
    affiliation = db.get(BranchLaboratoryAffiliation, affiliation_id, with_for_update=True, populate_existing=True)
    status = "Active" if request.decision == "accept" else "Rejected"
    if affiliation.status not in {"Pending", status}:
        raise HTTPException(status_code=409, detail="Only a pending affiliation can receive a decision")
    if status == "Active" and (not _active_branch(branch) or not lab.is_active or lab.verification_status not in APPROVED):
        raise HTTPException(status_code=409, detail="An active branch and approved laboratory are required")
    return _transition(db, branch, lab, affiliation, tech.user, status)
