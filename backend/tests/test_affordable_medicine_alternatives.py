"""Comprehensive tests for Feature 1: Affordable Medicine Alternatives & Pharmacy Substitution Guard."""

from datetime import date, timedelta
import json
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from appointment_utils import get_current_ist_time
from database import Base, get_db
from medicine_models import (
    MedicineProduct,
    PrescriptionAlternativeRequest,
    PrescriptionSubstitutionAudit,
)
from models import (
    AccessRequest,
    Admin,
    Doctor,
    MedicalRecord,
    Patient,
    Prescription,
    PrescriptionActivity,
    PrescriptionMedicine,
    PrescriptionVerification,
    User,
)
from pharmacy_models import Pharmacy, PharmacyInventoryBatch, PharmacyOrder
from routers import prescriptions as prescriptions_router
from routers.api.v1 import medicines as medicines_router
from routers.api.v1 import pharmacy as pharmacy_router
from security import create_access_token
from services.consent import utc_now
from services.medicine_catalog import DatabaseCatalogProvider, seed_staging_medicine_catalog, upsert_catalog_entry
from services.prescription_verification import issue_verification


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
def test_env(tmp_path):
    db_file = tmp_path / "medicine_test.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
    )
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    DatabaseCatalogProvider.invalidate_cache()

    app = FastAPI()
    app.include_router(medicines_router.router)
    app.include_router(prescriptions_router.router)
    app.include_router(pharmacy_router.router)

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db

    with TestingSession() as db:
        seed_staging_medicine_catalog(db)

        # Users
        pat1_user = User(role="patient", email="p1@test.local", verification_status="APPROVED")
        pat2_user = User(role="patient", email="p2@test.local", verification_status="APPROVED")
        doc1_user = User(role="doctor", email="d1@test.local", verification_status="APPROVED")
        doc2_user = User(role="doctor", email="d2@test.local", verification_status="APPROVED")
        pharm_user = User(role="pharmacist", email="pharm@test.local", verification_status="APPROVED")
        admin_user = User(role="admin", email="admin@test.local", verification_status="APPROVED")
        db.add_all([pat1_user, pat2_user, doc1_user, doc2_user, pharm_user, admin_user])
        db.flush()

        p1 = Patient(user_id=pat1_user.id, patient_uid="PAT-1001", full_name="Asha Rao", date_of_birth=date(1992, 5, 1), gender="Female", is_primary=True)
        p2 = Patient(user_id=pat2_user.id, patient_uid="PAT-1002", full_name="Kiran Patel", date_of_birth=date(1988, 8, 12), gender="Male", is_primary=True)
        d1 = Doctor(user_id=doc1_user.id, vritan_id="DOC-1001", full_name="Meera Nair", medical_license_number="MCI-1001", specialization="General Medicine", is_verified=True, verification_status="APPROVED")
        d2 = Doctor(user_id=doc2_user.id, vritan_id="DOC-1002", full_name="Vikram Rao", medical_license_number="MCI-1002", specialization="Cardiology", is_verified=True, verification_status="APPROVED")
        pharm = Pharmacy(
            user_id=pharm_user.id,
            vritan_id="PHARM-1001",
            name="Jan Aushadhi Kendra Central",
            drug_license_number="DL-PH-1001",
            license_number="DL-PH-1001",
            registered_pharmacist_name="Ramesh Verma",
            registered_pharmacist_license="RPH-5541",
            address="MG Road, Hyderabad",
            city="Hyderabad",
            state="Telangana",
            pincode="500001",
            is_active=True,
            is_deleted=False,
            verification_status="APPROVED",
        )
        db.add_all([p1, p2, d1, d2, pharm])
        db.flush()

        # Give pharmacy verified stock for PMBJP Paracetamol 650 mg
        ja_para_650 = db.query(MedicineProduct).filter(MedicineProduct.pmbjp_drug_code == "PMBJP-SYN-101").first()
        from services.medicine_catalog import _product_key
        db.add(
            PharmacyInventoryBatch(
                pharmacy_id=pharm.id,
                product_key=_product_key(ja_para_650.brand_name, ja_para_650.strength_display),
                medicine_name=ja_para_650.brand_name,
                strength=ja_para_650.strength_display,
                batch_number="JA-BATCH-01",
                expires_on=get_current_ist_time().date() + timedelta(days=180),
                received_quantity=40,
                quantity_on_hand=40,
            )
        )
        db.add(
            PharmacyInventoryBatch(
                pharmacy_id=pharm.id,
                product_key=_product_key("Dolo 650", "650 mg"),
                medicine_name="Dolo 650",
                strength="650 mg",
                batch_number="DOLO-BATCH-01",
                expires_on=get_current_ist_time().date() + timedelta(days=180),
                received_quantity=20,
                quantity_on_hand=20,
            )
        )

        # Digital prescription for p1 issued by d1
        rx = Prescription(
            prescription_id="RX-AFF-001",
            patient_id=p1.id,
            doctor_id=d1.user_id,
            diagnosis="Acute viral fever and hypertension",
            symptoms="Fever and headache",
            created_by=d1.user_id,
            status="ACTIVE",
        )
        db.add(rx)
        db.flush()
        rx_meds = [
            PrescriptionMedicine(
                prescription_id=rx.id,
                medicine_name="Dolo 650",
                strength="650 mg",
                unit="tablet",
                route="Oral",
                frequency="BD",
                duration="5 days",
                quantity=10,
                food_instruction="After food",
                special_instruction="1 tablet twice daily after food",
            ),
            PrescriptionMedicine(
                prescription_id=rx.id,
                medicine_name="Amlong 5",
                strength="5 mg",
                unit="tablet",
                route="Oral",
                frequency="OD",
                duration="30 days",
                quantity=30,
                food_instruction="After breakfast",
                special_instruction="1 tablet once daily",
            ),
            PrescriptionMedicine(
                prescription_id=rx.id,
                medicine_name="Augmentin 625 Duo",
                strength="500 mg + 125 mg",
                unit="tablet",
                route="Oral",
                frequency="BD",
                duration="5 days",
                quantity=10,
                food_instruction="After food",
                special_instruction="1 tablet twice daily",
            ),
            PrescriptionMedicine(
                prescription_id=rx.id,
                medicine_name="Warfarin 5 mg",
                strength="5 mg",
                unit="tablet",
                route="Oral",
                frequency="OD",
                duration="30 days",
                quantity=30,
                food_instruction="At same time daily",
                special_instruction="NTI anticoagulant",
            ),
        ]
        db.add_all(rx_meds)
        db.add(
            PrescriptionActivity(
                prescription_id=rx.id,
                actor_id=d1.user_id,
                actor_role="doctor",
                actor_name="Dr. Meera Nair",
                activity_type="FINALIZED_FOR_DISPENSING",
                description="Finalized for pharmacy QR verification",
            )
        )
        db.flush()

        # Uncertain OCR uploaded prescription for p1
        uncertain_record = MedicalRecord(
            patient_id=p1.id,
            record_type="prescription",
            document_type="prescription",
            document_title="Uncertain Handwritten Rx",
            original_filename="rx_uncertain.jpg",
            uploaded_by=pat1_user.id,
            file_url="/uploads/rx_uncertain.jpg",
            ai_status="MANUAL_REVIEW_REQUIRED",
            detected_medicines=json.dumps([
                {
                    "name": "Dolo 650",
                    "dosage": "650 mg",
                    "frequency": "BD",
                    "duration": "5 days",
                    "requires_manual_review": True,
                    "confidence": 0.48,
                },
                {
                    "name": "Blurry Tab X",
                    "dosage": None,
                    "requires_manual_review": True,
                },
            ]),
        )
        # Confirmed uploaded prescription for p1
        confirmed_record = MedicalRecord(
            patient_id=p1.id,
            record_type="prescription",
            document_type="prescription",
            document_title="Clear Printed Rx",
            original_filename="rx_clear.jpg",
            uploaded_by=pat1_user.id,
            file_url="/uploads/rx_clear.jpg",
            ai_status="COMPLETED",
            detected_medicines=json.dumps([
                {
                    "name": "Glycomet 500",
                    "dosage": "500 mg",
                    "dosage_form": "Tablet",
                    "release_mechanism": "IR",
                    "frequency": "BD",
                    "duration": "30 days",
                    "prescribed_quantity": 60,
                    "requires_manual_review": False,
                },
                {
                    "name": "Glycomet SR 500",
                    "dosage": "500 mg",
                    "dosage_form": "Tablet",
                    "release_mechanism": "SR",
                    "frequency": "OD",
                    "duration": "30 days",
                    "prescribed_quantity": 30,
                    "requires_manual_review": False,
                },
            ]),
        )
        db.add_all([uncertain_record, confirmed_record])

        # QR verification token for rx
        verif = issue_verification(db, target=rx, actor_id=pat1_user.id, actor_role="patient")
        raw_qr_token = verif.verification_id
        db.commit()

        ids = SimpleNamespace(
            pat1_user_id=pat1_user.id,
            pat2_user_id=pat2_user.id,
            pat1_id=p1.id,
            doc1_user_id=doc1_user.id,
            doc2_user_id=doc2_user.id,
            pharm_user_id=pharm_user.id,
            admin_user_id=admin_user.id,
            rx_id=rx.id,
            rx_uid=rx.prescription_id,
            uncertain_record_id=uncertain_record.id,
            confirmed_record_id=confirmed_record.id,
            qr_token=raw_qr_token,
            ja_para_650_id=ja_para_650.id,
        )

    client = TestClient(app)
    yield SimpleNamespace(client=client, Session=TestingSession, ids=ids)
    DatabaseCatalogProvider.invalidate_cache()
    engine.dispose()


def test_exact_matching_pack_normalization_combo_and_nti_exclusion(test_env):
    c = test_env.client
    ids = test_env.ids

    res = c.get(
        f"/api/v1/medicines/prescriptions/{ids.rx_uid}/alternatives",
        headers=_headers(ids.pat1_user_id, "patient"),
    )
    assert res.status_code == 200
    payload = res.json()["data"]
    assert payload["catalog_sources"][0]["public_rest_api"] is False
    items = {item["original_medicine"]: item for item in payload["items"]}

    # 1. Exact single ingredient match + pack-size / unit price normalization + verified pharmacy stock
    dolo = items["Dolo 650"]
    assert dolo["eligible_for_substitution"] is True
    assert dolo["prescribed_quantity"] == 10  # BD * 5 days
    assert dolo["strength"] == "650 mg"
    assert dolo["release_mechanism"] == "IR"
    assert len(dolo["alternatives"]) >= 1
    ja_para = next(a for a in dolo["alternatives"] if a["is_pmbjp"])
    assert ja_para["unit_price_inr"] == 1.1  # 11 / 10
    assert ja_para["pack_price_inr"] == 11.0
    assert ja_para["potential_savings_pct"] >= 50.0
    assert ja_para["is_synthetic_staging"] is True
    assert len(ja_para["pharmacy_availability"]) == 1
    assert ja_para["pharmacy_availability"][0]["quantity_on_hand"] == 40
    assert ja_para["pharmacy_availability"][0]["verified_stock"] is True
    # Must NOT return Paracetamol 500 mg (strength mismatch!)
    assert all(a["strength"] == "650 mg" for a in dolo["alternatives"])

    # 2. Pack-size normalization: Amlong 5 (15 tabs = 45 => 3.0/tab) vs Jan Aushadhi Amlodipine 5 (10 tabs = 7 => 0.7/tab)
    amlong = items["Amlong 5"]
    assert amlong["eligible_for_substitution"] is True
    assert amlong["original_price"]["unit_price_inr"] == 3.0
    ja_amlo = next(a for a in amlong["alternatives"] if a["is_pmbjp"])
    assert ja_amlo["unit_price_inr"] == 0.7
    assert ja_amlo["pack_size"] == 10
    assert ja_amlo["potential_savings_inr"] == round((3.0 - 0.7) * 30, 2)

    # 3. Combination drug exact multi-salt match: Amoxicillin 500 mg + Clavulanic Acid 125 mg
    aug = items["Augmentin 625 Duo"]
    assert aug["eligible_for_substitution"] is True
    assert len(aug["verified_active_ingredients"]) == 2
    assert any(a["is_pmbjp"] and "625" in a["product_name"] for a in aug["alternatives"])

    # 4. NTI drug (Warfarin 5 mg) strictly excluded
    warf = items["Warfarin 5 mg"]
    assert warf["eligible_for_substitution"] is False
    assert warf["alternatives"] == []
    assert warf["message"] == "No verified alternative available."
    assert "narrow therapeutic index" in warf["exclusion_reason"].lower()

    # Prescription-level potential savings summary matches positive verified savings
    assert payload["summary"]["total_medicines"] == 4
    assert payload["summary"]["medicines_with_verified_alternatives"] >= 3
    assert payload["summary"]["potential_savings_inr"] > 0


def test_immediate_vs_sustained_release_separation(test_env):
    c = test_env.client
    ids = test_env.ids

    res = c.get(
        f"/api/v1/medicines/records/{ids.confirmed_record_id}/alternatives",
        headers=_headers(ids.pat1_user_id, "patient"),
    )
    assert res.status_code == 200
    items = {item["original_medicine"]: item for item in res.json()["data"]["items"]}

    ir_item = items["Glycomet 500"]
    assert ir_item["eligible_for_substitution"] is True
    assert ir_item["release_mechanism"] == "IR"
    assert all(a["release_mechanism"] == "IR" for a in ir_item["alternatives"])

    sr_item = items["Glycomet SR 500"]
    assert sr_item["eligible_for_substitution"] is False
    assert sr_item["release_mechanism"] == "SR"
    assert sr_item["alternatives"] == []
    assert sr_item["message"] == "No verified alternative available."
    assert "modified-release" in sr_item["exclusion_reason"].lower()


def test_uncertain_ocr_confirmation_gate_and_missing_prices(test_env):
    c = test_env.client
    ids = test_env.ids

    # Before patient confirmation: uncertain OCR generates NO alternatives
    unconfirmed = c.get(
        f"/api/v1/medicines/records/{ids.uncertain_record_id}/alternatives",
        headers=_headers(ids.pat1_user_id, "patient"),
    )
    assert unconfirmed.status_code == 200
    u_items = {i["original_medicine"]: i for i in unconfirmed.json()["data"]["items"]}
    assert u_items["Dolo 650"]["requires_confirmation"] is True
    assert u_items["Dolo 650"]["alternatives"] == []
    assert u_items["Blurry Tab X"]["requires_confirmation"] is True
    assert u_items["Blurry Tab X"]["alternatives"] == []

    # After explicit patient confirmation: Dolo 650 (complete specs) unlocks, Blurry Tab X (incomplete dose/salts) stays gated!
    confirmed = c.get(
        f"/api/v1/medicines/records/{ids.uncertain_record_id}/alternatives?confirmed_uncertain=true",
        headers=_headers(ids.pat1_user_id, "patient"),
    )
    assert confirmed.status_code == 200
    c_items = {i["original_medicine"]: i for i in confirmed.json()["data"]["items"]}
    assert c_items["Dolo 650"]["eligible_for_substitution"] is True
    assert len(c_items["Dolo 650"]["alternatives"]) >= 1
    assert c_items["Blurry Tab X"]["eligible_for_substitution"] is False
    assert c_items["Blurry Tab X"]["alternatives"] == []

    # Product without verified price: shows price_available=False and savings=None without inventing prices
    with test_env.Session() as db:
        upsert_catalog_entry(
            db,
            canonical_ingredient="Cetirizine",
            active_ingredients=[{"name": "Cetirizine", "strength_value": 10.0, "strength_unit": "mg"}],
            dosage_form="Tablet",
            route="Oral",
            release_mechanism="IR",
            strength_display="10 mg",
            brand_name="Unpriced Generic Cetirizine 10",
            generic_name="Cetirizine 10 mg",
            manufacturer="Test Pharma",
            pack_size=10,
            pack_unit="tablets",
            pack_price_inr=None,
            source="TEST_SYNTHETIC_FIXTURE",
            source_name="Test Unpriced Fixture",
            source_type="verified_import",
            equivalence_evidence="CDSO generic oral antihistamine",
            is_synthetic_staging=True,
        )
        db.commit()

    DatabaseCatalogProvider.invalidate_cache()
    match_res = c.get(
        "/api/v1/medicines/match",
        params={"name": "Cetirizine 10 mg", "dosage": "10 mg", "dosage_form": "Tablet", "quantity": 5},
        headers=_headers(ids.pat1_user_id, "patient"),
    )
    assert match_res.status_code == 200
    alt = match_res.json()["data"]["alternatives"][0]
    assert alt["pack_price_inr"] is None
    assert alt["unit_price_inr"] is None
    assert alt["potential_savings_inr"] is None


def test_authorization_approval_workflow_and_pharmacy_qr_substitution_guard(test_env):
    c = test_env.client
    ids = test_env.ids

    # Unauthorized patient cannot view Patient 1's prescription alternatives
    r_other_pat = c.get(
        f"/api/v1/medicines/prescriptions/{ids.rx_uid}/alternatives",
        headers=_headers(ids.pat2_user_id, "patient"),
    )
    assert r_other_pat.status_code == 403

    # Unconsented doctor 2 cannot access Patient 1's prescription alternatives
    r_other_doc = c.get(
        f"/api/v1/medicines/prescriptions/{ids.rx_uid}/alternatives",
        headers=_headers(ids.doc2_user_id, "doctor"),
    )
    assert r_other_doc.status_code == 403

    # Patient must explicitly consent before creating review request
    no_consent = c.post(
        "/api/v1/medicines/alternatives/requests",
        json={
            "prescription_id": ids.rx_id,
            "original_medicine_name": "Dolo 650",
            "requested_product_id": ids.ja_para_650_id,
            "patient_consent_given": False,
        },
        headers=_headers(ids.pat1_user_id, "patient"),
    )
    assert no_consent.status_code == 400

    # Valid review request with explicit patient consent
    req_create = c.post(
        "/api/v1/medicines/alternatives/requests",
        json={
            "prescription_id": ids.rx_id,
            "original_medicine_name": "Dolo 650",
            "requested_product_id": ids.ja_para_650_id,
            "patient_consent_given": True,
            "patient_notes": "Prefer Jan Aushadhi generic if clinically equivalent.",
        },
        headers=_headers(ids.pat1_user_id, "patient"),
    )
    assert req_create.status_code == 201
    req_uid = req_create.json()["data"]["request_uid"]
    assert req_create.json()["data"]["status"] == "PENDING_REVIEW"

    # Patient cannot self-approve substitution request
    self_approve = c.post(
        f"/api/v1/medicines/alternatives/requests/{req_uid}/review",
        json={"decision": "APPROVED", "reason": "Self approving"},
        headers=_headers(ids.pat1_user_id, "patient"),
    )
    assert self_approve.status_code == 403

    # Pharmacy claims QR prescription order
    claim_res = c.post(
        "/api/v1/pharmacy/orders/claim",
        json={"verification_id": ids.qr_token},
        headers=_headers(ids.pharm_user_id, "pharmacist"),
    )
    assert claim_res.status_code == 200
    order_uid = claim_res.json()["data"]["order_uid"]
    order_dolo = next(i for i in claim_res.json()["data"]["items"] if i["name"] == "Dolo 650")

    # CRITICAL GUARD: Pharmacy attempting to dispense with UNAPPROVED (PENDING_REVIEW) substitution MUST BE BLOCKED (409)
    blocked_dispense = c.post(
        f"/api/v1/pharmacy/orders/{order_uid}/dispense",
        json={
            "request_id": str(uuid4()),
            "quantities": {str(order_dolo["id"]): 10},
            "substitutions": {str(order_dolo["id"]): req_uid},
        },
        headers=_headers(ids.pharm_user_id, "pharmacist"),
    )
    assert blocked_dispense.status_code == 409

    # Audit log recorded the blocked unapproved dispensing attempt
    with test_env.Session() as db:
        blocked_audit = (
            db.query(PrescriptionSubstitutionAudit)
            .filter(PrescriptionSubstitutionAudit.action == "DISPENSE_BLOCKED_UNAPPROVED")
            .first()
        )
        assert blocked_audit is not None

    # Issuing doctor approves the substitution request
    doc_approve = c.post(
        f"/api/v1/medicines/alternatives/requests/{req_uid}/review",
        json={"decision": "APPROVED", "reason": "Bioequivalent oral Paracetamol 650mg tablet approved."},
        headers=_headers(ids.doc1_user_id, "doctor"),
    )
    assert doc_approve.status_code == 200
    assert doc_approve.json()["data"]["status"] == "APPROVED"

    # Original prescription row remains completely intact and unmutated
    with test_env.Session() as db:
        orig_meds = db.query(PrescriptionMedicine).filter(PrescriptionMedicine.prescription_id == ids.rx_id).all()
        assert any(m.medicine_name == "Dolo 650" for m in orig_meds)
        assert not any("Jan Aushadhi" in m.medicine_name for m in orig_meds)

    # Now dispensing with the APPROVED substitution succeeds using verified Jan Aushadhi inventory!
    ok_dispense = c.post(
        f"/api/v1/pharmacy/orders/{order_uid}/dispense",
        json={
            "request_id": str(uuid4()),
            "quantities": {str(order_dolo["id"]): 10},
            "substitutions": {str(order_dolo["id"]): req_uid},
        },
        headers=_headers(ids.pharm_user_id, "pharmacist"),
    )
    assert ok_dispense.status_code == 200
    with test_env.Session() as db:
        disp_audit = (
            db.query(PrescriptionSubstitutionAudit)
            .filter(PrescriptionSubstitutionAudit.action == "DISPENSED_WITH_APPROVED_SUBSTITUTION")
            .first()
        )
        assert disp_audit is not None
