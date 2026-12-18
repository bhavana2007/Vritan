"""Authenticated healthcare directory & privacy-preserving Google Maps navigation endpoints."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session

from appointment_models import DoctorProfile
from database import get_db
from models import Doctor, Laboratory, User
from org_models import Branch, BranchDoctorAffiliation, Department, Organization
from pharmacy_models import Pharmacy
from security import get_current_user
from services.location_service import (
    branch_location_payload,
    build_google_maps_urls,
    doctor_clinic_location_payload,
    laboratory_location_payload,
    pharmacy_location_payload,
    validate_coordinates,
)
from utils.responses import success_response

router = APIRouter(prefix="/api/v1/locations", tags=["Healthcare Locations & Navigation"])


class DirectionsRequest(BaseModel):
    entity_type: str = Field(..., pattern="^(branch|clinic|pharmacy|laboratory)$")
    entity_id: int = Field(..., gt=0)
    origin_latitude: Optional[str] = None
    origin_longitude: Optional[str] = None
    origin_address: Optional[str] = Field(default=None, max_length=255)


@router.get("/hospitals")
def directory_hospitals(
    q: Optional[str] = Query(default=None),
    city: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    del current_user
    query = db.query(Organization).filter(
        Organization.is_deleted.is_(False),
        Organization.status == "ACTIVE",
        Organization.verification_status.in_(["VERIFIED", "APPROVED"]),
    )
    if q and q.strip():
        term = f"%{q.strip()}%"
        query = query.filter(
            or_(
                Organization.name.ilike(term),
                Organization.city.ilike(term),
                Organization.vritan_id.ilike(term),
            )
        )
    if city and city.strip():
        query = query.filter(Organization.city.ilike(f"%{city.strip()}%"))

    orgs = query.order_by(Organization.name.asc()).limit(100).all()
    items = []
    for org in orgs:
        branches = db.query(Branch).filter(
            Branch.organization_id == org.id,
            Branch.is_deleted.is_(False),
            Branch.status == "ACTIVE",
        ).all()
        branch_items = []
        for b in branches:
            depts = [
                d.name
                for d in db.query(Department).filter(
                    Department.branch_id == b.id,
                    Department.is_deleted.is_(False),
                    Department.is_active.is_(True),
                ).all()
            ]
            branch_items.append({
                "id": b.id,
                "branch_uid": b.branch_uid,
                "name": b.name,
                "departments": depts,
                "location": branch_location_payload(b, org),
            })
        items.append({
            "id": org.id,
            "organization_uid": org.organization_uid,
            "vritan_id": org.vritan_id,
            "name": org.name,
            "organization_type": org.organization_type,
            "city": org.city,
            "state": org.state,
            "branches": branch_items,
        })
    return success_response({"items": items}, "Hospital locations retrieved.")


@router.get("/doctors")
def directory_doctors(
    q: Optional[str] = Query(default=None),
    city: Optional[str] = Query(default=None),
    specialization: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    del current_user
    query = db.query(Doctor).filter(
        Doctor.is_verified.is_(True),
        Doctor.verification_status.in_(["APPROVED", "VERIFIED"]),
    )
    if q and q.strip():
        term = f"%{q.strip()}%"
        query = query.filter(
            or_(
                Doctor.full_name.ilike(term),
                Doctor.specialization.ilike(term),
                Doctor.clinic_name.ilike(term),
                Doctor.clinic_city.ilike(term),
                Doctor.hospital.ilike(term),
            )
        )
    if specialization and specialization.strip():
        query = query.filter(Doctor.specialization.ilike(f"%{specialization.strip()}%"))

    doctors = query.order_by(Doctor.full_name.asc()).limit(100).all()
    items = []
    for doc in doctors:
        profile = db.query(DoctorProfile).filter(DoctorProfile.doctor_id == doc.user_id).first()
        affiliations = (
            db.query(BranchDoctorAffiliation, Branch, Organization, Department)
            .join(Branch, Branch.id == BranchDoctorAffiliation.branch_id)
            .join(Organization, Organization.id == Branch.organization_id)
            .outerjoin(Department, Department.id == BranchDoctorAffiliation.department_id)
            .filter(
                BranchDoctorAffiliation.doctor_id == doc.user_id,
                BranchDoctorAffiliation.is_deleted.is_(False),
                BranchDoctorAffiliation.status == "ACTIVE",
                Branch.is_deleted.is_(False),
                Branch.status == "ACTIVE",
                Organization.is_deleted.is_(False),
                Organization.status == "ACTIVE",
            )
            .all()
        )

        practice_locations = []
        for aff, branch, org, dept in affiliations:
            loc = branch_location_payload(branch, org, department_name=dept.name if dept else doc.specialization)
            practice_locations.append({
                "type": "Hospital",
                "organization_id": org.id,
                "organization_name": org.name,
                "branch_id": branch.id,
                "branch_name": branch.name,
                "department_id": dept.id if dept else None,
                "department_name": dept.name if dept else doc.specialization,
                "employment_type": aff.employment_type,
                "location": loc,
            })

        pt_lower = (doc.practice_type or "").lower()
        if ("independent" in pt_lower or "clinic" in pt_lower or "hybrid" in pt_lower or not practice_locations) and (
            doc.clinic_name or doc.clinic_address or doc.clinic_city
        ):
            practice_locations.append({
                "type": "Independent Clinic",
                "organization_id": None,
                "organization_name": doc.clinic_name or f"Dr. {doc.full_name} Clinic",
                "branch_id": None,
                "branch_name": doc.clinic_name or "Independent Clinic",
                "department_id": None,
                "department_name": doc.specialization,
                "employment_type": "INDEPENDENT",
                "location": doctor_clinic_location_payload(doc),
            })

        if city and city.strip():
            c_lower = city.strip().lower()
            matching_locs = [
                pl for pl in practice_locations
                if c_lower in (pl["location"].get("city") or "").lower()
                or c_lower in (pl["location"].get("address") or "").lower()
            ]
            if not matching_locs:
                continue

        items.append({
            "user_id": doc.user_id,
            "vritan_id": doc.vritan_id,
            "full_name": doc.full_name,
            "specialization": doc.specialization,
            "qualification": doc.qualification,
            "years_of_experience": doc.years_of_experience,
            "practice_type": doc.practice_type,
            "consultation_fee": int(profile.consultation_fee) if (profile and profile.consultation_fee) else 500,
            "practice_locations": practice_locations,
        })
    return success_response({"items": items}, "Doctor consultation locations retrieved.")


@router.get("/pharmacies")
def directory_pharmacies(
    q: Optional[str] = Query(default=None),
    city: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    del current_user
    query = db.query(Pharmacy).filter(
        Pharmacy.is_active.is_(True),
        Pharmacy.is_deleted.is_(False),
        Pharmacy.verification_status.in_(["APPROVED", "VERIFIED"]),
    )
    if q and q.strip():
        term = f"%{q.strip()}%"
        query = query.filter(or_(Pharmacy.name.ilike(term), Pharmacy.city.ilike(term), Pharmacy.address.ilike(term)))
    if city and city.strip():
        query = query.filter(Pharmacy.city.ilike(f"%{city.strip()}%"))

    rows = query.order_by(Pharmacy.name.asc()).limit(100).all()
    items = [
        {
            "id": p.id,
            "pharmacy_uid": p.pharmacy_uid,
            "vritan_id": p.vritan_id,
            "name": p.name,
            "store_type": p.store_type,
            "is_24x7": p.is_24x7,
            "home_delivery": p.home_delivery,
            "operating_hours": p.operating_hours,
            "phone": p.phone,
            "location": pharmacy_location_payload(p),
        }
        for p in rows
    ]
    return success_response({"items": items}, "Pharmacy locations retrieved.")


@router.get("/laboratories")
def directory_laboratories(
    q: Optional[str] = Query(default=None),
    city: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    del current_user
    query = db.query(Laboratory).filter(
        Laboratory.is_active.is_(True),
        Laboratory.verification_status.in_(["APPROVED", "VERIFIED"]),
    )
    if q and q.strip():
        term = f"%{q.strip()}%"
        query = query.filter(or_(Laboratory.name.ilike(term), Laboratory.city.ilike(term), Laboratory.address.ilike(term)))
    if city and city.strip():
        query = query.filter(Laboratory.city.ilike(f"%{city.strip()}%"))

    rows = query.order_by(Laboratory.name.asc()).limit(100).all()
    items = [
        {
            "id": lab.id,
            "vritan_id": lab.vritan_id,
            "name": lab.name,
            "license_number": lab.license_number,
            "location": laboratory_location_payload(lab),
        }
        for lab in rows
    ]
    return success_response({"items": items}, "Laboratory locations retrieved.")


@router.post("/directions-url")
def build_transient_directions_url(
    payload: DirectionsRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Build a Google Maps URL on demand with an optional transient origin (never stored)."""
    del current_user
    try:
        o_lat, o_lng = validate_coordinates(payload.origin_latitude, payload.origin_longitude)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

    if payload.entity_type == "branch":
        branch = db.get(Branch, payload.entity_id)
        if not branch or branch.is_deleted:
            raise HTTPException(status_code=404, detail="Hospital branch not found")
        loc = branch_location_payload(branch)
    elif payload.entity_type == "clinic":
        doc = db.query(Doctor).filter(Doctor.user_id == payload.entity_id).first()
        if not doc:
            raise HTTPException(status_code=404, detail="Doctor clinic not found")
        loc = doctor_clinic_location_payload(doc)
    elif payload.entity_type == "pharmacy":
        pharm = db.get(Pharmacy, payload.entity_id)
        if not pharm or pharm.is_deleted:
            raise HTTPException(status_code=404, detail="Pharmacy not found")
        loc = pharmacy_location_payload(pharm)
    else:
        lab = db.get(Laboratory, payload.entity_id)
        if not lab:
            raise HTTPException(status_code=404, detail="Laboratory not found")
        loc = laboratory_location_payload(lab)

    urls = build_google_maps_urls(
        name=loc.get("branch_name") or loc.get("location_name"),
        address=loc.get("address"),
        landmark=loc.get("landmark"),
        city=loc.get("city"),
        district=loc.get("district"),
        state=loc.get("state"),
        pincode=loc.get("pincode"),
        latitude=loc.get("latitude"),
        longitude=loc.get("longitude"),
        google_place_id=loc.get("google_place_id"),
        origin_latitude=o_lat,
        origin_longitude=o_lng,
        origin_address=payload.origin_address,
    )
    return success_response({**loc, **urls}, "Directions URL generated without storing origin.")


@router.get("/geo-hierarchy")
def geo_hierarchy_dropdowns(
    country: Optional[str] = Query(default=None),
    state: Optional[str] = Query(default=None),
    district: Optional[str] = Query(default=None),
    mandal: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    from services.geo_registry import get_geo_hierarchy

    data = get_geo_hierarchy(db, country=country, state=state, district=district, mandal=mandal)
    db.commit()
    return success_response(data, "Cascading geographical hierarchy loaded.")
