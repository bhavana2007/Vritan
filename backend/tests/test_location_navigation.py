"""Comprehensive tests for Feature 2 (Healthcare Location Navigation) and Voice integration."""

import asyncio
from datetime import date, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import Base, get_db
from medicine_models import MedicineProduct
from models import (
    Appointment,
    AppointmentSlot,
    Doctor,
    DoctorProfile,
    Laboratory,
    Notification,
    Patient,
    Prescription,
    PrescriptionMedicine,
    User,
)
from org_models import (
    Branch,
    BranchDoctorAffiliation,
    Department,
    Organization,
    OrganizationMembership,
)
from pharmacy_models import Pharmacy
from routers import appointments as appointments_router
from routers import doctor as doctor_router
from routers import organization as organization_router
from routers import patient_portal as patient_portal_router
from routers.api.v1 import locations as locations_router
from security import create_access_token
from services.location_service import build_google_maps_urls, validate_coordinates
from services.medicine_catalog import DatabaseCatalogProvider, seed_staging_medicine_catalog
from services.voice.agent import VoiceAgentCore


def _headers(user_id: int, role: str) -> dict[str, str]:
    token = create_access_token(
        user_id=user_id,
        role=role,
        email=None,
        mobile=None,
        is_verified=True,
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def loc_env(tmp_path):
    db_file = tmp_path / "location_nav_test.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
    )
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    DatabaseCatalogProvider.invalidate_cache()

    app = FastAPI()
    app.include_router(locations_router.router)
    app.include_router(organization_router.router)
    app.include_router(doctor_router.router)
    app.include_router(appointments_router.router)
    app.include_router(patient_portal_router.router)

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db

    with TestingSession() as db:
        seed_staging_medicine_catalog(db)

        pat_user = User(role="patient", email="pat@nav.local", verification_status="APPROVED")
        other_pat_user = User(role="patient", email="pat2@nav.local", verification_status="APPROVED")
        doc_user = User(role="doctor", email="doc@nav.local", verification_status="APPROVED")
        hosp_admin_user = User(role="hospital_admin", email="hospadmin@nav.local", verification_status="APPROVED")
        other_admin_user = User(role="hospital_admin", email="otheradmin@nav.local", verification_status="APPROVED")
        db.add_all([pat_user, other_pat_user, doc_user, hosp_admin_user, other_admin_user])
        db.flush()

        p1 = Patient(
            user_id=pat_user.id,
            patient_uid="PAT-NAV-01",
            full_name="Sita Devi",
            date_of_birth=date(1990, 2, 10),
            gender="Female",
            is_primary=True,
        )
        p2 = Patient(
            user_id=other_pat_user.id,
            patient_uid="PAT-NAV-02",
            full_name="Ravi Kumar",
            date_of_birth=date(1985, 4, 20),
            gender="Male",
            is_primary=True,
        )
        # Hybrid doctor practicing at multiple hospitals + an independent clinic
        d1 = Doctor(
            user_id=doc_user.id,
            vritan_id="DOC-NAV-01",
            full_name="Anand Sharma",
            email="private-doc@home.local",
            phone="9999900000",
            medical_license_number="MCI-NAV-01",
            specialization="Cardiology",
            qualification="MD, DM Cardiology",
            years_of_experience=12,
            practice_type="Hybrid",
            clinic_name="Heart Care Polyclinic",
            clinic_address="Plot 18, Road No 12, Banjara Hills",
            clinic_city="Hyderabad",
            clinic_district="Hyderabad",
            clinic_state="Telangana",
            clinic_pin_code="500034",
            clinic_landmark="Near KBR Park Gate 2",
            clinic_latitude="17.4239",
            clinic_longitude="78.4198",
            clinic_google_place_id="ChIJClinicPlace123",
            clinic_location_verified=True,
            clinic_location_verification_status="VERIFIED",
            is_verified=True,
            verification_status="APPROVED",
        )
        db.add_all([p1, p2, d1])
        db.flush()

        db.add(DoctorProfile(doctor_id=d1.user_id, consultation_fee=700, qualification="MD, DM Cardiology", languages="English, Hindi, Telugu"))

        org1 = Organization(
            vritan_id="VR-HOSP-NAV01",
            name="Apollo Heart Institute",
            organization_type="HOSPITAL",
            city="Hyderabad",
            state="Telangana",
            address="Jubilee Hills Road",
            status="ACTIVE",
            verification_status="VERIFIED",
        )
        org2 = Organization(
            vritan_id="VR-HOSP-NAV02",
            name="Care Multispecialty Hospital",
            organization_type="HOSPITAL",
            city="Vijayawada",
            state="Andhra Pradesh",
            address="MG Road, Vijayawada",
            status="ACTIVE",
            verification_status="VERIFIED",
        )
        db.add_all([org1, org2])
        db.flush()

        db.add(OrganizationMembership(user_id=hosp_admin_user.id, organization_id=org1.id, role="MAIN_ADMIN", status="ACTIVE"))
        db.add(OrganizationMembership(user_id=other_admin_user.id, organization_id=org2.id, role="MAIN_ADMIN", status="ACTIVE"))

        branch_a = Branch(
            organization_id=org1.id,
            name="Jubilee Hills Main Branch",
            address="Film Nagar Crossroad, Jubilee Hills",
            city="Hyderabad",
            district="Hyderabad",
            state="Telangana",
            pincode="500033",
            landmark="Opposite Lotus Pond",
            latitude="17.4156",
            longitude="78.4094",
            google_place_id="ChIJBranchAPlace01",
            location_verified=True,
            location_verification_status="VERIFIED",
            status="ACTIVE",
            is_active=True,
        )
        # Branch B intentionally missing coordinates (tests address fallback warning!)
        branch_b = Branch(
            organization_id=org2.id,
            name="Benz Circle Branch",
            address="40-1-10 MG Road, Benz Circle",
            city="Vijayawada",
            district="Krishna",
            state="Andhra Pradesh",
            pincode="520010",
            landmark="Beside Trendset Mall",
            latitude=None,
            longitude=None,
            location_verified=False,
            location_verification_status="UNVERIFIED",
            status="ACTIVE",
            is_active=True,
        )
        db.add_all([branch_a, branch_b])
        db.flush()

        dept1 = Department(branch_id=branch_a.id, name="Cardiology", is_active=True)
        dept2 = Department(branch_id=branch_b.id, name="Cardiology", is_active=True)
        db.add_all([dept1, dept2])
        db.flush()

        db.add_all([
            BranchDoctorAffiliation(
                doctor_id=d1.user_id, branch_id=branch_a.id,
                department_id=dept1.id, employment_type="PERMANENT", status="ACTIVE",
            ),
            BranchDoctorAffiliation(
                doctor_id=d1.user_id, branch_id=branch_b.id,
                department_id=dept2.id, employment_type="VISITING", status="ACTIVE",
            ),
        ])

        pharm = Pharmacy(
            user_id=other_admin_user.id,
            vritan_id="VR-PH-NAV01",
            name="Apollo Pharmacy Jubilee",
            drug_license_number="DL-NAV-01",
            license_number="DL-NAV-01",
            registered_pharmacist_name="Suresh Babu",
            address="Ground Floor, Jubilee Hills Main Branch",
            city="Hyderabad",
            state="Telangana",
            pincode="500033",
            landmark="Gate 1 Entry",
            latitude="17.4157",
            longitude="78.4095",
            location_verified=True,
            is_active=True,
            is_deleted=False,
            verification_status="APPROVED",
        )
        lab = Laboratory(
            vritan_id="VR-LAB-NAV01",
            name="Vijaya Diagnostics Center",
            license_number="LAB-NAV-01",
            address="Himayatnagar Main Road",
            city="Hyderabad",
            district="Hyderabad",
            state="Telangana",
            pincode="500029",
            landmark="Near Liberty Junction",
            latitude="17.4062",
            longitude="78.4801",
            location_verified=True,
            is_active=True,
            verification_status="APPROVED",
        )
        db.add_all([pharm, lab])

        tomorrow = date.today() + timedelta(days=2)
        slot_branch_a = AppointmentSlot(
            doctor_id=d1.user_id,
            branch_id=branch_a.id,
            date=tomorrow,
            start_time="10:30",
            end_time="10:45",
            status="AVAILABLE",
        )
        db.add(slot_branch_a)
        db.flush()

        # Also create an active prescription for Voice assistant test
        rx = Prescription(
            prescription_id="RX-VOICE-01",
            patient_id=p1.id,
            doctor_id=d1.user_id,
            diagnosis="Essential Hypertension & Fever",
            symptoms="Fever and elevated BP",
            created_by=d1.user_id,
            status="ACTIVE",
        )
        db.add(rx)
        db.flush()
        db.add_all([
            PrescriptionMedicine(prescription_id=rx.id, medicine_name="Dolo 650", strength="650 mg", unit="tablet", route="Oral", quantity=10, frequency="BD", duration="5 days", food_instruction="After food"),
            PrescriptionMedicine(prescription_id=rx.id, medicine_name="Amlong 5", strength="5 mg", unit="tablet", route="Oral", quantity=30, frequency="OD", duration="30 days", food_instruction="After breakfast"),
        ])
        db.commit()

        ids = SimpleNamespace(
            pat_user_id=pat_user.id,
            other_pat_user_id=other_pat_user.id,
            pat_id=p1.id,
            doc_user_id=doc_user.id,
            hosp_admin_user_id=hosp_admin_user.id,
            other_admin_user_id=other_admin_user.id,
            org1_id=org1.id,
            org1_vritan_id=org1.vritan_id,
            org2_id=org2.id,
            branch_a_id=branch_a.id,
            branch_b_id=branch_b.id,
            dept1_id=dept1.id,
            pharm_id=pharm.id,
            lab_id=lab.id,
            slot_date=tomorrow.isoformat(),
        )

    client = TestClient(app)
    yield SimpleNamespace(client=client, Session=TestingSession, ids=ids)
    DatabaseCatalogProvider.invalidate_cache()
    engine.dispose()


def test_coordinate_validation_google_maps_urls_and_phi_privacy():
    # Valid coords
    lat, lng = validate_coordinates("17.4156", "78.4094")
    assert (lat, lng) == (17.4156, 78.4094)

    # Invalid coordinates rejected
    for bad_lat, bad_lng in [
        ("95.0", "78.0"),
        ("17.0", "-181.0"),
        ("0", "0"),
        ("17.0", ""),
        ("abc", "78.0"),
    ]:
        with pytest.raises(ValueError):
            validate_coordinates(bad_lat, bad_lng)

    # Verified coords + Place ID -> exact Google Maps URL without any PHI
    urls = build_google_maps_urls(
        name="Apollo Heart Institute — Jubilee Hills Main Branch",
        address="Film Nagar Crossroad",
        city="Hyderabad",
        state="Telangana",
        pincode="500033",
        latitude="17.4156",
        longitude="78.4094",
        google_place_id="ChIJBranchAPlace01",
    )
    assert urls["has_coordinates"] is True
    assert urls["coordinate_warning"] is None
    parsed_view = urlparse(urls["view_url"])
    qs_view = parse_qs(parsed_view.query)
    assert parsed_view.netloc == "www.google.com"
    assert qs_view["query"] == ["17.4156,78.4094"]
    assert qs_view["query_place_id"] == ["ChIJBranchAPlace01"]

    parsed_dir = urlparse(urls["directions_url"])
    qs_dir = parse_qs(parsed_dir.query)
    assert qs_dir["destination"] == ["17.4156,78.4094"]
    assert qs_dir["destination_place_id"] == ["ChIJBranchAPlace01"]
    assert qs_dir["travelmode"] == ["driving"]

    # Missing coords -> address fallback + explicit warning
    fallback = build_google_maps_urls(
        name="Benz Circle Branch",
        address="40-1-10 MG Road, Benz Circle",
        city="Vijayawada",
        state="Andhra Pradesh",
        pincode="520010",
        latitude=None,
        longitude=None,
    )
    assert fallback["has_coordinates"] is False
    assert fallback["coordinate_warning"] is not None
    assert "40-1-10 MG Road" in parse_qs(urlparse(fallback["directions_url"]).query)["destination"][0]


def test_multiple_affiliations_private_address_protection_and_directories(loc_env):
    c = loc_env.client
    ids = loc_env.ids

    res_docs = c.get("/api/v1/locations/doctors?q=Anand", headers=_headers(ids.pat_user_id, "patient"))
    assert res_docs.status_code == 200
    doc_item = res_docs.json()["data"]["items"][0]

    # Must NEVER leak doctor's personal phone or email
    serialized_str = str(doc_item)
    assert "private-doc@home.local" not in serialized_str
    assert "9999900000" not in serialized_str

    # Must show both Hospital branches AND Independent Clinic (3 consultation locations)
    assert len(doc_item["practice_locations"]) == 3
    types = [pl["type"] for pl in doc_item["practice_locations"]]
    assert types.count("Hospital") == 2
    assert types.count("Independent Clinic") == 1

    # Verify missing coordinates warning appears cleanly on Branch B
    branch_b_loc = next(pl for pl in doc_item["practice_locations"] if pl["branch_id"] == ids.branch_b_id)["location"]
    assert branch_b_loc["has_coordinates"] is False
    assert branch_b_loc["coordinate_warning"] is not None

    # Pharmacies & Labs directory
    res_ph = c.get("/api/v1/locations/pharmacies?city=Hyderabad", headers=_headers(ids.pat_user_id, "patient"))
    assert res_ph.status_code == 200
    assert res_ph.json()["data"]["items"][0]["location"]["has_coordinates"] is True

    res_lab = c.get("/api/v1/locations/laboratories?city=Hyderabad", headers=_headers(ids.pat_user_id, "patient"))
    assert res_lab.status_code == 200
    assert res_lab.json()["data"]["items"][0]["location"]["landmark"] == "Near Liberty Junction"

    # Transient manual origin -> not persisted on server, zero PHI in URL
    dir_res = c.post(
        "/api/v1/locations/directions-url",
        json={"entity_type": "branch", "entity_id": ids.branch_a_id, "origin_address": "Secunderabad Railway Station"},
        headers=_headers(ids.pat_user_id, "patient"),
    )
    assert dir_res.status_code == 200
    dir_url = dir_res.json()["data"]["directions_url"]
    assert "Secunderabad+Railway+Station" in dir_url or "Secunderabad%20Railway%20Station" in dir_url
    assert "PAT-NAV-01" not in dir_url and "Sita" not in dir_url


def test_appointment_booked_location_snapshot_and_location_change_confirmation(loc_env):
    c = loc_env.client
    ids = loc_env.ids

    # Patient books at Branch A
    book_res = c.post(
        "/api/v1/appointments/book",
        json={
            "doctor_id": ids.doc_user_id,
            "department_id": ids.dept1_id,
            "branch_id": ids.branch_a_id,
            "organization_id": ids.org1_id,
            "date": ids.slot_date,
            "time": "10:30 AM",
            "appointment_type": "Hospital",
        },
        headers=_headers(ids.pat_user_id, "patient"),
    )
    assert book_res.status_code == 201
    apt = book_res.json()
    apt_uid = apt["appointment_uid"]
    assert apt["branch_name"] == "Jubilee Hills Main Branch"
    assert float(apt["location"]["latitude"]) == pytest.approx(17.4156)
    assert float(apt["location"]["longitude"]) == pytest.approx(78.4094)
    assert apt["location_change_status"] == "NONE"

    # Authorization checks: patient & wrong org admin cannot update Branch A location
    unauth_pat = c.put(
        f"/api/v1/organizations/{ids.org1_vritan_id}/branches/{ids.branch_a_id}/location",
        json={"address": "Hacked Address", "latitude": "17.40", "longitude": "78.40"},
        headers=_headers(ids.pat_user_id, "patient"),
    )
    assert unauth_pat.status_code == 403

    unauth_other_admin = c.put(
        f"/api/v1/organizations/{ids.org1_vritan_id}/branches/{ids.branch_a_id}/location",
        json={"address": "Hacked Address", "latitude": "17.40", "longitude": "78.40"},
        headers=_headers(ids.other_admin_user_id, "hospital_admin"),
    )
    assert unauth_other_admin.status_code == 403

    # Invalid coordinates rejected cleanly (422)
    bad_coords = c.put(
        f"/api/v1/organizations/{ids.org1_vritan_id}/branches/{ids.branch_a_id}/location",
        json={"address": "New Wing", "latitude": "99.9", "longitude": "78.45", "pincode": "500081"},
        headers=_headers(ids.hosp_admin_user_id, "hospital_admin"),
    )
    assert bad_coords.status_code == 422

    # Authorized Org Admin updates Branch A location -> notifies patient & requires confirmation (does NOT silently navigate!)
    ok_update = c.put(
        f"/api/v1/organizations/{ids.org1_vritan_id}/branches/{ids.branch_a_id}/location",
        json={
            "address": "New Cardiac Tower, Hitech City Main Road",
            "city": "Hyderabad",
            "state": "Telangana",
            "pincode": "500081",
            "landmark": "Near Cyber Towers",
            "latitude": "17.4504",
            "longitude": "78.3808",
            "location_verified": True,
        },
        headers=_headers(ids.hosp_admin_user_id, "hospital_admin"),
    )
    assert ok_update.status_code == 200
    assert ok_update.json()["data"]["affected_appointments"] == 1

    # Verify booked snapshot stayed preserved and status is PENDING_CONFIRMATION + Notification created
    with loc_env.Session() as db:
        apt_row = db.query(Appointment).filter(Appointment.appointment_uid == apt_uid).first()
        assert apt_row.booked_latitude == "17.4156"  # Historical snapshot preserved until confirmed!
        assert apt_row.location_change_status == "PENDING_CONFIRMATION"
        notif = db.query(Notification).filter(Notification.user_id == ids.pat_user_id).order_by(Notification.id.desc()).first()
        assert notif is not None
        assert "location" in notif.title.lower()

    # Patient confirms updated location -> updates active navigation coords cleanly
    conf_res = c.post(
        f"/patient/appointments/{apt_uid}/confirm-location-change",
        json={"action": "confirm"},
        headers=_headers(ids.pat_user_id, "patient"),
    )
    assert conf_res.status_code == 200
    assert conf_res.json()["location_change_status"] == "CONFIRMED"
    assert float(conf_res.json()["location"]["latitude"]) == pytest.approx(17.4504)
    assert conf_res.json()["location"]["landmark"] == "Near Cyber Towers"


def test_voice_assistant_alternatives_location_and_navigation_confirmation(loc_env):
    c = loc_env.client
    ids = loc_env.ids

    # Book upcoming appointment for patient so Voice has a booked consultation location
    book_res = c.post(
        "/api/v1/appointments/book",
        json={
            "doctor_id": ids.doc_user_id,
            "department_id": ids.dept1_id,
            "branch_id": ids.branch_a_id,
            "organization_id": ids.org1_id,
            "date": ids.slot_date,
            "time": "10:30 AM",
            "appointment_type": "Hospital",
        },
        headers=_headers(ids.pat_user_id, "patient"),
    )
    assert book_res.status_code == 201

    with loc_env.Session() as db:
        patient = db.get(Patient, ids.pat_id)
        agent = VoiceAgentCore(db=db, patient=patient)
        agent.client = object()  # Enable input pipeline without external Gemini network call

        # 1. Affordable alternatives query (uses verified backend catalog!)
        reply_alt = agent._try_resilient_fallback("Find affordable alternatives for my latest prescription", None)
        assert reply_alt is not None
        assert "Dolo 650" in reply_alt or "Jan Aushadhi" in reply_alt or "save" in reply_alt.lower()

        # 2. Consultation location query
        reply_loc = agent._try_resilient_fallback("Where is the hospital for my upcoming appointment?", None)
        assert reply_loc is not None
        assert "Apollo Heart Institute" in reply_loc
        assert "Jubilee Hills" in reply_loc

        # 3. Navigation request MUST ask confirmation first without emitting navigation_action yet!
        reply_nav = agent._try_resilient_fallback("Navigate to my upcoming appointment", None)
        assert reply_nav is not None
        assert "open Google Maps" in reply_nav
        assert agent.state["pending_navigation"] is not None
        assert agent.state["navigation_action"] is None

        # 4. Explicit confirmation emits navigation_action with clean Google Maps URL (zero PHI!)
        reply_confirm = asyncio.run(agent.process_user_input("Yes, open Google Maps"))
        nav_action = agent.state["navigation_action"]
        assert nav_action is not None
        assert agent.state["pending_navigation"] is None
        assert nav_action["directions_url"].startswith("https://www.google.com/maps/dir/")
        assert "PAT-NAV-01" not in nav_action["directions_url"]
        assert "Sita" not in nav_action["directions_url"]
        assert "Apollo" in reply_confirm or "Opening" in reply_confirm
