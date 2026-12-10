import sys
import os
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from fastapi.testclient import TestClient
from main import app
from database import SessionLocal
from models import Doctor, User
from org_models import (Branch, BranchDoctorAffiliation, DoctorTransferRequest, EmploymentType, Organization,
                        OrganizationEmployeeAssignment, OrganizationMembership, StaffRole)
import pytest

client = TestClient(app)
SQLALCHEMY_DATABASE_URL = "sqlite:///:memory:"
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from database import Base, get_db

engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool
)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine
)

@pytest.fixture(scope="module")
def db():
    Base.metadata.create_all(bind=engine)
    db_session = TestingSessionLocal()
    
    def override_get_db():
        try:
            yield db_session
        finally:
            pass
    app.dependency_overrides[get_db] = override_get_db
    
    try:
        yield db_session
    finally:
        db_session.close()
        app.dependency_overrides.clear()
        Base.metadata.drop_all(bind=engine)

def test_org_admin_doctors_api(db):
    """
    Regression test to ensure GET /api/v1/organizations/{org_id}/doctors works
    and returns 200 without throwing 500 unhandled exceptions.
    """
    admin = User(role="hospital_admin", email="org-doctors-test@example.test", verification_status="APPROVED")
    org = Organization(name="Synthetic organization doctor directory fixture", status="ACTIVE",
                       vritan_id="VR-SYN-ORG-DOCTORS", verification_status="APPROVED")
    db.add_all([admin, org])
    db.flush()
    db.add(OrganizationMembership(user_id=admin.id, organization_id=org.id, role="admin", status="ACTIVE"))
    db.commit()
    org_id = org.vritan_id
    
    # Mock authentication token
    from security import create_access_token
    token = create_access_token(user_id=admin.id, role=admin.role, email=admin.email, mobile=admin.mobile if hasattr(admin, "mobile") else None, is_verified=True)
    headers = {"Authorization": f"Bearer {token}"}
    
    # Also test that the other endpoints called in the frontend work
    res_doctors = client.get(f"/api/v1/organizations/{org_id}/doctors", headers=headers)
    assert res_doctors.status_code == 200, f"Doctors endpoint failed: {res_doctors.text}"
    
    res_branches = client.get(f"/api/v1/organizations/{org_id}/branches", headers=headers)
    assert res_branches.status_code == 200, f"Branches endpoint failed: {res_branches.text}"
    
    res_depts = client.get(f"/api/v1/organizations/{org_id}/departments", headers=headers)
    assert res_depts.status_code == 200, f"Departments endpoint failed: {res_depts.text}"
    
    res_invites = client.get(f"/api/v1/organizations/{org_id}/invitations", headers=headers)
    assert res_invites.status_code == 200, f"Invitations endpoint failed: {res_invites.text}"

    # Verify response schema
    data = res_doctors.json()
    assert "success" in data
    assert data["success"] is True
    assert "data" in data
    assert isinstance(data["data"], list)


def test_doctor_confirmed_transfer_preserves_other_affiliations(db):
    from hashlib import sha256

    from security import create_access_token
    from services.identity import utc_now
    from datetime import timedelta

    doctor = User(role="doctor", verification_status="APPROVED")
    representative = User(role="hospital_admin", verification_status="APPROVED")
    home = Organization(name="Transfer hospital", verification_status="APPROVED")
    outside = Organization(name="Another hospital", verification_status="APPROVED")
    db.add_all([doctor, representative, home, outside])
    db.flush()
    profile = Doctor(user_id=doctor.id, full_name="Independent doctor", verification_status="APPROVED", is_verified=True)
    source, destination, sibling, foreign = [Branch(organization_id=org.id, name=name, status="ACTIVE") for org, name in (
        (home, "Source"), (home, "Destination"), (home, "Other affiliation"), (outside, "Outside affiliation"),
    )]
    db.add_all([profile, source, destination, sibling, foreign])
    db.flush()
    for branch in (source, sibling, foreign):
        db.add_all([
            OrganizationMembership(organization_id=branch.organization_id, branch_id=branch.id, user_id=doctor.id, role="doctor"),
            OrganizationEmployeeAssignment(organization_id=branch.organization_id, branch_id=branch.id, user_id=doctor.id,
                                           role=StaffRole.DOCTOR, employment_type=EmploymentType.VISITING, status="ACTIVE"),
            BranchDoctorAffiliation(branch_id=branch.id, doctor_id=doctor.id),
        ])
    token = "synthetic-transfer-fixture"
    db.add(DoctorTransferRequest(organization_id=home.id, doctor_id=doctor.id, from_branch_id=source.id,
                                 to_branch_id=destination.id, requested_by_id=representative.id,
                                 expires_at=utc_now() + timedelta(hours=1), token_hash=sha256(token.encode()).hexdigest()))
    db.commit()

    def headers(actor):
        return {"Authorization": "Bearer " + create_access_token(user_id=actor.id, role=actor.role, email=None,
                                                                  mobile=None, is_verified=True)}

    def path(org):
        return f"/api/v1/organizations/{org.id}/doctors/transfer/confirm"

    payload = {"token": token}
    assert client.post(path(home), headers=headers(representative), json=payload).status_code == 403
    assert client.post(path(outside), headers=headers(doctor), json=payload).status_code == 400
    assert client.post(path(home), headers=headers(doctor), json=payload).status_code == 200
    assert client.post(path(home), headers=headers(doctor), json=payload).status_code == 200
    db.expire_all()
    assert db.get(Doctor, doctor.id).full_name == "Independent doctor"
    assert {item.branch_id: item.status for item in db.query(BranchDoctorAffiliation).filter_by(doctor_id=doctor.id)} == {
        source.id: "ENDED", destination.id: "ACTIVE", sibling.id: "ACTIVE", foreign.id: "ACTIVE",
    }
