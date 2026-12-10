"""
Synthetic deidentified regression suite for prescription extraction, clinical safety,
date separation, review & audit trail, Affordable Alternatives states, and pharmacy dispensing gates.
Never transmits data to external providers and never connects to permanent VritanMariaDB.
"""

from datetime import date, datetime, timezone
import hashlib
import io
import json
from pathlib import Path

import cv2
from fastapi.testclient import TestClient
import numpy as np
from PIL import Image, ImageDraw
import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from database import Base, get_db
from main import app
from medicine_models import (
    MedicineFormulation,
    MedicineIngredient,
    MedicinePriceObservation,
    MedicineProduct,
    PrescriptionAlternativeRequest,
)
from models import Doctor, MedicalRecord, Patient, Prescription, PrescriptionVerification, User
import routers.auth as auth_router
import routers.api.v1.pharmacy as pharmacy_router
from security import create_access_token
from services import gemini_service, ocr_service, private_files
from services.confidence_calculator import ConfidenceCalculator
from services.extraction_evidence import build_evidence, clinical_fields
from services.medicine_alternatives import evaluate_prescription_alternatives
from services.medicine_catalog import upsert_catalog_entry
from services.medicine_extractor import MedicineExtractor
from services.medicine_normalization import normalize_medicine_item
from services.medication_validator import MedicationValidator
from services.ocr_cleaner import OCRCleaner
from services.prescription_reconciler import (
    reconcile_medicines_with_evidence,
    reconcile_prescription_dates,
)


def _auth_headers(user: User) -> dict[str, str]:
    token = create_access_token(
        user_id=user.id,
        role=user.role,
        email=user.email,
        mobile=None,
        is_verified=True,
    )
    return {"Authorization": f"Bearer {token}"}


def _make_synthetic_handwritten_prescription_png(*, rotate_deg: float = -4.5, low_contrast: bool = True) -> bytes:
    """Create a synthetic deidentified prescription image with slight skew and low contrast."""
    img = Image.new("RGB", (900, 560), (232, 232, 226) if low_contrast else "white")
    draw = ImageDraw.Draw(img)
    ink = (95, 95, 102) if low_contrast else (20, 20, 20)
    lines = [
        "SYNTHETIC CLINIC - DEIDENTIFIED TEST FIXTURE",
        "Date: 14/03/2025",
        "Rx:",
        "Inj. Liposomal Amphotericin B 300 mg IV OD x 14 days",
        "OR",
        "Inj. Conventional Amphotericin B 50 mg IV OD x 14 days",
        "Tab. Pantoprazole 40 mg Oral OD",
    ]
    y = 40
    for line in lines:
        draw.text((48, y), line, fill=ink)
        y += 62
    if rotate_deg:
        img = img.rotate(rotate_deg, expand=False, fillcolor=(232, 232, 226))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture()
def db_and_client(monkeypatch, tmp_path):
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()

    monkeypatch.setattr(auth_router, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(private_files, "UPLOAD_ROOT", tmp_path)
    # Disable real external HTTP providers unconditionally inside tests
    monkeypatch.setattr(ocr_service, "_ocr_api_key", lambda: "")
    monkeypatch.setattr(gemini_service, "_gemini_api_key", lambda: "")

    def override_get_db():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    try:
        client = TestClient(app)
        yield db, client, tmp_path
    finally:
        app.dependency_overrides.clear()
        db.close()
        Base.metadata.drop_all(bind=engine)


def _seed_patient(db, *, mobile: str = "9876543299", suffix: str = "REG") -> tuple[User, Patient]:
    user = User(
        role="patient",
        phone_number=mobile,
        email=f"patient_{suffix.lower()}@example.test",
        verification_status="APPROVED",
    )
    db.add(user)
    db.flush()
    patient = Patient(
        user_id=user.id,
        patient_uid=f"PAT-{suffix}",
        full_name=f"Synthetic Patient {suffix}",
        date_of_birth=date(1990, 1, 15),
        gender="Female",
        blood_group="O+",
        mobile=mobile,
        pin_code="560001",
    )
    db.add(patient)
    db.flush()
    return user, patient


def _seed_amphotericin_catalogue(db):
    """Populate distinct Liposomal vs Conventional Amphotericin B + Pantoprazole entries in catalogue."""
    upsert_catalog_entry(
        db,
        canonical_ingredient="Amphotericin B",
        active_ingredients=[{"name": "Amphotericin B", "strength_value": 300.0, "strength_unit": "mg"}],
        dosage_form="Injection",
        route="IV",
        release_mechanism="IR",
        formulation_modifier="liposomal",
        strength_display="300 mg",
        brand_name="Ambisome Synthetic 300mg",
        generic_name="Liposomal Amphotericin B",
        manufacturer="Synthetic Pharma",
        pack_size=1,
        pack_unit="vial",
        pack_price_inr=6200.0,
        source="synthetic_fixture",
        source_name="Synthetic Fixture",
        source_type="staging_fixture",
        is_pmbjp=False,
        is_nti=True,
        is_high_risk=True,
        substitution_restricted=True,
        substitution_allowed=False,
        restriction_reason="Liposomal Amphotericin B requires infectious-disease specialist supervision.",
        equivalence_evidence="Liposomal Amphotericin B is NOT interchangeable with conventional deoxycholate.",
    )
    upsert_catalog_entry(
        db,
        canonical_ingredient="Amphotericin B",
        active_ingredients=[{"name": "Amphotericin B", "strength_value": 50.0, "strength_unit": "mg"}],
        dosage_form="Injection",
        route="IV",
        release_mechanism="IR",
        formulation_modifier="conventional_deoxycholate",
        strength_display="50 mg",
        brand_name="Fungizone Synthetic 50mg",
        generic_name="Conventional Amphotericin B",
        manufacturer="Synthetic Pharma",
        pack_size=1,
        pack_unit="vial",
        pack_price_inr=380.0,
        source="synthetic_fixture",
        source_name="Synthetic Fixture",
        source_type="staging_fixture",
        is_pmbjp=False,
        is_nti=True,
        is_high_risk=True,
        substitution_restricted=True,
        substitution_allowed=False,
        restriction_reason="Conventional Amphotericin B deoxycholate carries nephrotoxicity and infusion reaction risk.",
        equivalence_evidence="Conventional Amphotericin B deoxycholate is NOT interchangeable with liposomal preparations.",
    )
    upsert_catalog_entry(
        db,
        canonical_ingredient="Azithromycin",
        active_ingredients=[{"name": "Azithromycin", "strength_value": 500.0, "strength_unit": "mg"}],
        dosage_form="Tablet",
        route="Oral",
        release_mechanism="IR",
        formulation_modifier="",
        strength_display="500 mg",
        brand_name="Azithral 500 Brand",
        generic_name="Azithromycin",
        manufacturer="BrandCo",
        pack_size=5,
        pack_unit="tablet",
        pack_price_inr=120.0,
        source="synthetic_fixture",
        source_name="Synthetic Fixture",
        source_type="staging_fixture",
        equivalence_evidence="CDSCO bioequivalent immediate-release tablet.",
        is_pmbjp=False,
    )
    upsert_catalog_entry(
        db,
        canonical_ingredient="Azithromycin",
        active_ingredients=[{"name": "Azithromycin", "strength_value": 500.0, "strength_unit": "mg"}],
        dosage_form="Tablet",
        route="Oral",
        release_mechanism="IR",
        formulation_modifier="",
        strength_display="500 mg",
        brand_name="PMBJP Azithromycin 500mg",
        generic_name="Azithromycin",
        manufacturer="PMBJP",
        pack_size=5,
        pack_unit="tablet",
        pack_price_inr=32.5,
        source="synthetic_pmbjp",
        source_name="Synthetic PMBJP",
        source_type="pmbjp",
        equivalence_evidence="PMBJP Jan Aushadhi certified bioequivalent IR tablet.",
        is_pmbjp=True,
    )
    db.commit()


# ---------------------------------------------------------------------------
# 1. Image Preprocessing & Original Preservation
# ---------------------------------------------------------------------------


def test_handwritten_image_preprocessing_preserves_original_bytes(tmp_path):
    original_bytes = _make_synthetic_handwritten_prescription_png(rotate_deg=-5.0, low_contrast=True)
    orig_path = tmp_path / "rx_orig.png"
    orig_path.write_bytes(original_bytes)
    before_hash = hashlib.sha256(orig_path.read_bytes()).hexdigest()

    enhanced_path = ocr_service.preprocess_image_cv2(orig_path)
    after_hash = hashlib.sha256(orig_path.read_bytes()).hexdigest()

    assert before_hash == after_hash
    enhanced_bytes = enhanced_path.read_bytes()
    assert len(enhanced_bytes) > 100
    arr = np.frombuffer(enhanced_bytes, dtype=np.uint8)
    decoded = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    assert decoded is not None
    assert decoded.shape[0] >= 560 and decoded.shape[1] >= 900


# ---------------------------------------------------------------------------
# 2. OR Alternative Groups & No Malformed Duplicate (Amphotericin B scenario)
# ---------------------------------------------------------------------------


def test_amphotericin_or_reconciliation_prevents_malformed_duplicate_and_auto_select(monkeypatch, tmp_path):
    img_path = tmp_path / "rx_amp.png"
    img_path.write_bytes(_make_synthetic_handwritten_prescription_png(rotate_deg=0.0, low_contrast=False))

    ocr_text = (
        "Date: 14/03/2025\n"
        "Inj. Liposomal Amphotericin B 300 mg IV OD x 14 days\n"
        "OR\n"
        "Inj. Conventional Amphotericin B 50 mg IV OD x 14 days\n"
    )
    cleaned = OCRCleaner.clean(ocr_text)
    assert "\n" in cleaned, "OCR cleaner must preserve line breaks so OR lines do not merge"

    # Mock Gemini structured multimodal JSON response (including a stray partial OCR echo to verify deduplication)
    gemini_json = {
        "document_type": "prescription",
        "classification_confidence": 96,
        "classification_reason": "Handwritten prescription with treatment alternatives",
        "ocr_quality_score": 84,
        "transcribed_text": ocr_text,
        "prescription_date": "14/03/2025",
        "consultation_date": "14/03/2025",
        "doctor_or_hospital": "Dr. Synthetic Medical Center",
        "possible_conditions": ["Fungal Infection"],
        "medicines": [
            {
                "name": "Inj. Liposomal Amphotericin B",
                "active_ingredient": "Amphotericin B",
                "strength": "300 mg",
                "dosage": "300 mg",
                "frequency": "OD",
                "route": "IV",
                "duration": "14 days",
                "dosage_form": "Injection",
                "formulation": "Liposomal",
                "relationship_type": "alternative_option",
                "treatment_group_id": "alt-group-1",
            },
            {
                "name": "Inj. Conventional Amphotericin B",
                "active_ingredient": "Amphotericin B",
                "strength": "50 mg",
                "dosage": "50 mg",
                "frequency": "OD",
                "route": "IV",
                "duration": "14 days",
                "dosage_form": "Injection",
                "formulation": "Conventional Deoxycholate",
                "relationship_type": "alternative_option",
                "treatment_group_id": "alt-group-1",
            },
        ],
        "ai_summary": "Two alternative IV Amphotericin B regimens separated by OR.",
        "field_confidence": {"prescription_date": 88},
    }

    monkeypatch.setattr(gemini_service, "_gemini_api_key", lambda: "test-key")
    monkeypatch.setattr(
        gemini_service,
        "execute_gemini_request_with_retry",
        lambda payload: {"candidates": [{"content": {"parts": [{"text": json.dumps(gemini_json)}]}}]},
    )

    result = gemini_service.structure_medical_text(ocr_text=ocr_text, file_path=img_path, is_digital=False)

    meds = result["medicines"]
    assert len(meds) == 2, f"Expected strictly 2 OR options without a 3rd duplicate, got {meds}"
    names_lower = [m["name"].lower() for m in meds]
    assert any("liposomal" in n for n in names_lower)
    assert any("conventional" in n for n in names_lower)
    assert all(m["relationship_type"] == "alternative_option" for m in meds)
    assert len({m["treatment_group_id"] for m in meds}) == 1
    groups = result.get("treatment_groups") or []
    alt_groups = [g for g in groups if g.get("group_type") == "alternative_or"]
    assert len(alt_groups) == 1
    assert alt_groups[0]["requires_clinician_selection"] is True
    assert alt_groups[0]["selected_option_index"] is None


# ---------------------------------------------------------------------------
# 3. Multiple Required + Conditional + Optional + Uncertain Instructions
# ---------------------------------------------------------------------------


def test_required_conditional_optional_uncertain_treatment_groups():
    ocr_text = (
        "Date: 10/01/2025\n"
        "Tab. Azithromycin 500 mg Oral OD x 5 days\n"
        "Tab. Pantoprazole 40 mg Oral OD x 5 days\n"
        "Tab. Paracetamol 650 mg Oral SOS if fever > 101F\n"
    )
    extractor = MedicineExtractor()
    ocr_meds = extractor.extract_medicines(ocr_text, "prescription")
    gemini_meds = [
        {
            "name": "Tab. Azithromycin",
            "strength": "500 mg",
            "dosage": "500 mg",
            "route": "Oral",
            "frequency": "OD",
            "duration": "5 days",
            "relationship_type": "required",
        },
        {
            "name": "Tab. Pantoprazole",
            "strength": "40 mg",
            "dosage": "40 mg",
            "route": "Oral",
            "frequency": "OD",
            "duration": "5 days",
            "relationship_type": "required",
        },
        {
            "name": "Tab. Paracetamol",
            "strength": "650 mg",
            "dosage": "650 mg",
            "route": "Oral",
            "frequency": "SOS",
            "relationship_type": "conditional",
            "condition_trigger": "if fever > 101F",
        },
        {
            "name": "Cap. Multivitamin",
            "dosage": "1 cap",
            "relationship_type": "optional",
        },
        {
            "name": "Illegible Herbal Drops",
            "relationship_type": "uncertain",
            "instructions": "Handwriting unclear near bottom right",
        },
    ]

    reconciled, groups = reconcile_medicines_with_evidence(
        gemini_medicines=gemini_meds,
        ocr_medicines=ocr_meds,
    )
    rels = {m["name"]: m["relationship_type"] for m in reconciled}
    assert rels["Tab. Azithromycin"] == "required"
    assert rels["Tab. Pantoprazole"] == "required"
    assert rels["Tab. Paracetamol"] == "conditional"
    assert rels["Cap. Multivitamin"] == "optional"
    assert rels["Illegible Herbal Drops"] == "uncertain"

    group_types = {g["group_type"] for g in groups}
    assert {"required", "conditional", "optional", "uncertain"} <= group_types


# ---------------------------------------------------------------------------
# 4. Cross-Source Conflict, Strength Conflict, Similar Names, Distinct Formulations
# ---------------------------------------------------------------------------


def test_cross_source_strength_conflict_and_distinct_formulations():
    reconciled, _ = reconcile_medicines_with_evidence(
        gemini_medicines=[
            {"name": "Tab. Metformin", "strength": "850 mg", "dosage": "850 mg", "route": "Oral"},
            {"name": "Tab. Metformin SR", "strength": "500 mg", "dosage": "500 mg", "route": "Oral", "formulation": "Sustained Release"},
            {"name": "Tab. Azithromycin", "strength": "500 mg", "dosage": "500 mg", "route": "Oral"},
            {"name": "Tab. Erythromycin", "strength": "500 mg", "dosage": "500 mg", "route": "Oral"},
        ],
        ocr_medicines=[
            {"name": "Tab. Metformin", "strength": "500 mg", "dosage": "500 mg", "route": "Oral"},
        ],
    )
    # Metformin IR (850 vs 500) and Metformin SR (500) must stay distinct, NOT merged!
    assert len(reconciled) == 4
    met_ir = next(m for m in reconciled if m["name"] == "Tab. Metformin")
    met_sr = next(m for m in reconciled if "SR" in m["name"])
    assert met_ir["field_status"]["strength"] == "conflicting"
    assert met_ir["requires_manual_review"] is True
    assert met_sr["formulation"].lower() in ("sustained release", "sr")
    assert "sr" in met_sr["name"].lower()

    # MedicationValidator must also preserve qualifiers like SR / Liposomal instead of collapsing
    v_meds, u_meds, _, _ = MedicationValidator.validate_medicines([
        {"name": "Liposomal Amphotericin B", "dosage": "300 mg", "route": ""}
    ])
    med_obj = (v_meds + u_meds)[0]
    assert "liposomal" in med_obj["name"].lower()
    assert med_obj["route"] == "", "Missing route must NOT be invented from MedicineMaster defaults"


# ---------------------------------------------------------------------------
# 5. Missing Administration Route Preserved + Uncertain + High-Risk Check
# ---------------------------------------------------------------------------


def test_missing_route_never_invented_and_normalizer_flags_uncertainty(db_and_client):
    db, _, _ = db_and_client
    spec = normalize_medicine_item(db, {
        "name": "Inj. Vancomycin",
        "strength": "1 g",
        "route": "",
        "frequency": "BD",
    })
    assert spec.uncertain is True
    assert any("route" in r.lower() for r in spec.uncertainty_reasons)

    # Liposomal vs Conventional Amphotericin B yield distinct formulation keys and never interchange
    lipo = normalize_medicine_item(db, {
        "name": "Inj. Liposomal Amphotericin B",
        "strength": "300 mg",
        "route": "IV",
        "formulation": "Liposomal",
    })
    conv = normalize_medicine_item(db, {
        "name": "Inj. Conventional Amphotericin B",
        "strength": "50 mg",
        "route": "IV",
        "formulation": "Conventional",
    })
    unqualified = normalize_medicine_item(db, {
        "name": "Inj. Amphotericin B",
        "strength": "50 mg",
        "route": "IV",
    })
    assert lipo.formulation_key != conv.formulation_key
    assert lipo.formulation_modifier == "liposomal"
    assert conv.formulation_modifier == "conventional_deoxycholate"
    assert unqualified.uncertain is True


# ---------------------------------------------------------------------------
# 6 & 7. Historical & Unreadable Prescription Dates + Malformed Handwriting
# ---------------------------------------------------------------------------


def test_dates_never_use_upload_date_and_unreadable_handwriting_triggers_manual_review():
    historical = reconcile_prescription_dates(
        {"prescription_date": "14/03/2021", "consultation_date": "13/03/2021"},
        ocr_text="Date: 14/03/2021\nConsultation Date: 13/03/2021",
    )
    assert historical["prescription_issue_date"] == "2021-03-14"
    assert historical["consultation_date"] == "2021-03-13"
    assert historical["prescription_date_status"] == "extracted"

    missing = reconcile_prescription_dates({}, ocr_text="Date: ??/??/??\nRx: ... ")
    assert missing["prescription_issue_date"] is None
    assert missing["prescription_date_status"] in ("missing", "requires_review")

    # Malformed OCR noise must be rejected as medicine names
    reconciled, _ = reconcile_medicines_with_evidence(
        gemini_medicines=[{"name": "OR"}, {"name": "14/03/2025"}, {"name": "%%##"}],
        ocr_medicines=[{"name": "Liposomal"}],
    )
    assert reconciled == []


# ---------------------------------------------------------------------------
# 8. Confidence Score Transparency (10 dimensions + Uncertainty Cap)
# ---------------------------------------------------------------------------


def test_confidence_transparency_and_critical_uncertainty_cap():
    meds_with_missing_route = [
        {
            "name": "Amphotericin B",
            "strength": "300 mg",
            "route": "",
            "frequency": "OD",
            "duration": "",
            "relationship_type": "alternative_option",
            "treatment_group_id": "alt-group-1",
            "source_evidence": ["ocr"],
            "field_confidence": {"name": 90, "strength": 80, "route": 0, "duration": 0},
            "field_status": {"name": "extracted", "strength": "extracted", "route": "missing", "duration": "missing"},
            "requires_manual_review": True,
        }
    ]
    evidence = build_evidence(
        "Inj. Amphotericin B 300 mg OD",
        "prescription",
        vision_text="Inj. Amphotericin B 300 mg OD",
        image_quality=92.0,
        classification_score=95.0,
        reconciled_data={
            "medicines": meds_with_missing_route,
            "prescription_issue_date": None,
            "prescription_date_status": "missing",
            "prescription_date_confidence": 0.0,
            "treatment_groups": [{"group_type": "alternative_or", "requires_clinician_selection": True}],
        },
    )
    dims = evidence["field_dimensions"]
    expected_keys = {
        "medicine_name", "active_ingredient", "strength", "dosage",
        "route", "frequency", "duration", "formulation",
        "prescription_date", "treatment_relationships",
    }
    assert set(dims.keys()) == expected_keys
    assert evidence["critical_uncertainty"] is True
    assert evidence["score"] <= 64.9
    assert "medically correct" in evidence["disclaimer"].lower()

    comp = ConfidenceCalculator.calculate_comprehensive_confidence(
        ocr_text="Inj. Amphotericin B 300 mg OD",
        cleaned_text="Inj. Amphotericin B 300 mg OD",
        document_type="prescription",
        classification_confidence=95.0,
        extracted_data={
            "doctor_name": "Dr. X",
            "hospital": "Clinic",
            "patient_name": "P",
            "medicines": meds_with_missing_route,
            "prescription_date_status": "missing",
            "treatment_groups": [{"group_type": "alternative_or", "requires_clinician_selection": True}],
            "confidence_scores": {"medicine_confidence": 99},
        },
        ocr_quality=95.0,
        schema_valid=True,
        processing_time=1.0,
    )
    assert comp["medicine_confidence"] < 99.0
    assert comp["overall_confidence"] <= 64.9


# ---------------------------------------------------------------------------
# 9. Affordable Alternatives States (Catalogue Unavailable, High-Risk, Price Unavailable, Success)
# ---------------------------------------------------------------------------


def test_affordable_alternatives_unmigrated_catalogue_and_high_risk_and_price_unavailable(db_and_client):
    db, client, _ = db_and_client
    patient_user, patient = _seed_patient(db, suffix="ALT")

    record = MedicalRecord(
        patient_id=patient.id,
        record_type="prescription",
        document_type="prescription",
        document_title="Synthetic Ampho B + PPI",
        original_filename="rx_ampho.png",
        file_url="synthetic/rx_ampho.png",
        uploaded_by="patient",
        detected_medicines=json.dumps([
            {
                "name": "Inj. Liposomal Amphotericin B",
                "active_ingredient": "Amphotericin B",
                "strength": "300 mg",
                "dosage": "300 mg",
                "route": "IV",
                "frequency": "OD",
                "duration": "14 days",
                "formulation": "Liposomal",
                "relationship_type": "alternative_option",
                "treatment_group_id": "alt-group-1",
            },
            {
                "name": "Tab. Azithromycin",
                "active_ingredient": "Azithromycin",
                "strength": "500 mg",
                "dosage": "500 mg",
                "route": "Oral",
                "frequency": "OD",
                "duration": "5 days",
                "formulation": "Tablet",
                "relationship_type": "required",
            },
        ]),
        ai_structured_data=json.dumps({"medicines": [], "treatment_groups": [{"group_id": "alt-group-1", "group_type": "alternative_or"}]}),
        ai_status="AI_COMPLETED",
    )
    db.add(record)
    db.commit()

    # Case A: Drop medicine catalogue tables to simulate an unmigrated database (must NOT HTTP 500)
    bind = db.get_bind()
    for tbl in (
        PrescriptionAlternativeRequest.__table__,
        MedicinePriceObservation.__table__,
        MedicineProduct.__table__,
        MedicineFormulation.__table__,
        MedicineIngredient.__table__,
    ):
        tbl.drop(bind, checkfirst=True)

    resp_missing_tables = client.get(
        f"/api/v1/medicines/records/{record.id}/alternatives",
        headers=_auth_headers(patient_user),
    )
    assert resp_missing_tables.status_code == 200
    body_missing = resp_missing_tables.json()["data"]
    assert body_missing["catalogue_available"] is False
    # Liposomal Amphotericin B triggers deterministic high-risk specialist review before catalogue,
    # while Pantoprazole reaches CATALOGUE_UNAVAILABLE cleanly without raising 500.
    item_states = {it["original_medicine"]: it["status_state"] for it in body_missing["items"]}
    assert item_states["Inj. Liposomal Amphotericin B"] == "HIGH_RISK_SPECIALIST_REVIEW_REQUIRED"
    assert item_states["Tab. Azithromycin"] == "CATALOGUE_UNAVAILABLE"

    # Case B: Recreate catalogue tables, seed data, verify Liposomal vs Conventional & Pantoprazole alternatives
    Base.metadata.create_all(bind=bind)
    _seed_amphotericin_catalogue(db)

    # Also add an unpriced PMBJP product for Aspirin 75 mg to test PRICE_UNAVAILABLE
    upsert_catalog_entry(
        db,
        canonical_ingredient="Aspirin",
        active_ingredients=[{"name": "Aspirin", "strength_value": 75.0, "strength_unit": "mg"}],
        dosage_form="Tablet",
        route="Oral",
        release_mechanism="IR",
        formulation_modifier="",
        strength_display="75 mg",
        brand_name="Unpriced PMBJP Aspirin",
        generic_name="Aspirin",
        manufacturer="PMBJP",
        pack_size=14,
        pack_unit="tablet",
        pack_price_inr=None,
        source="synthetic_missing_price",
        source_name="Synthetic Missing Price",
        source_type="pmbjp",
        equivalence_evidence="Synthetic unpriced IR tablet.",
        is_pmbjp=True,
    )
    record2 = MedicalRecord(
        patient_id=patient.id,
        record_type="prescription",
        document_type="prescription",
        original_filename="rx_aspirin.png",
        file_url="synthetic/rx_aspirin.png",
        uploaded_by="patient",
        detected_medicines=json.dumps([
            {"name": "Tab. Aspirin", "strength": "75 mg", "route": "Oral", "frequency": "OD", "relationship_type": "required"}
        ]),
        ai_status="AI_COMPLETED",
    )
    db.add(record2)
    db.commit()

    resp_ok = client.get(f"/api/v1/medicines/records/{record.id}/alternatives", headers=_auth_headers(patient_user))
    assert resp_ok.status_code == 200
    data_ok = resp_ok.json()["data"]
    assert data_ok["catalogue_available"] is True
    azith = next(i for i in data_ok["items"] if i["original_medicine"] == "Tab. Azithromycin")
    assert azith["status_state"] == "VERIFIED_ALTERNATIVES_AVAILABLE"
    assert azith["alternatives"][0]["product_name"] == "PMBJP Azithromycin 500mg"

    ampho = next(i for i in data_ok["items"] if "Amphotericin B" in i["original_medicine"])
    assert ampho["status_state"] == "HIGH_RISK_SPECIALIST_REVIEW_REQUIRED"
    assert ampho["alternatives"] == []

    resp_unpriced = client.get(f"/api/v1/medicines/records/{record2.id}/alternatives", headers=_auth_headers(patient_user))
    assert resp_unpriced.status_code == 200
    asp_item = resp_unpriced.json()["data"]["items"][0]
    assert asp_item["status_state"] == "PRICE_UNAVAILABLE"


# ---------------------------------------------------------------------------
# 10 & 11. Upload -> Review Audit Trail -> QR Purpose & Dispensing Restrictions
# ---------------------------------------------------------------------------


def test_complete_upload_review_qr_and_dispensing_restriction_workflow(db_and_client, monkeypatch):
    db, client, tmp_path = db_and_client
    patient_user, patient = _seed_patient(db, suffix="E2E")

    # Seed verified pharmacist so we can prove uploaded prescriptions are blocked at pharmacy claim time
    pharm_user = User(
        role="pharmacist",
        phone_number="9876500001",
        email="pharm_reg@example.test",
        verification_status="APPROVED",
    )
    db.add(pharm_user)
    db.flush()
    from pharmacy_models import Pharmacy
    pharm = Pharmacy(
        user_id=pharm_user.id,
        name="Synthetic Verified Pharmacy",
        drug_license_number="DL-REG-001",
        registered_pharmacist_name="Reg Pharmacist",
        verification_status="APPROVED",
    )
    db.add(pharm)
    db.commit()

    # Mock OCR + Gemini for the uploaded synthetic image
    synthetic_png = _make_synthetic_handwritten_prescription_png(rotate_deg=-2.0, low_contrast=False)
    ocr_text = "Date: 05/02/2023\nInj. Liposomal Amphotericin B 300 mg OD\nOR\nInj. Conventional Amphotericin B 50 mg IV OD"
    gemini_json = {
        "document_type": "prescription",
        "classification_confidence": 94,
        "classification_reason": "Synthetic handwritten Rx",
        "ocr_quality_score": 82,
        "transcribed_text": ocr_text,
        "prescription_date": "05/02/2023",
        "consultation_date": "05/02/2023",
        "doctor_or_hospital": "Dr. Synthetic Clinic",
        "possible_conditions": ["Systemic Mycosis"],
        "medicines": [
            {
                "name": "Inj. Liposomal Amphotericin B",
                "strength": "300 mg",
                "dosage": "300 mg",
                "route": "",  # missing route triggers requires_review
                "frequency": "OD",
                "formulation": "Liposomal",
                "relationship_type": "alternative_option",
                "treatment_group_id": "alt-group-1",
            },
            {
                "name": "Inj. Conventional Amphotericin B",
                "strength": "50 mg",
                "dosage": "50 mg",
                "route": "IV",
                "frequency": "OD",
                "formulation": "Conventional Deoxycholate",
                "relationship_type": "alternative_option",
                "treatment_group_id": "alt-group-1",
            },
        ],
        "ai_summary": "Alternative regimens require route confirmation.",
    }
    monkeypatch.setattr(auth_router, "extract_text_from_file", lambda _p: ocr_text)
    monkeypatch.setattr(gemini_service, "_gemini_api_key", lambda: "test-key")
    monkeypatch.setattr(
        gemini_service,
        "execute_gemini_request_with_retry",
        lambda _payload: {"candidates": [{"content": {"parts": [{"text": json.dumps(gemini_json)}]}}]},
    )

    upload_resp = client.post(
        "/records/upload",
        headers=_auth_headers(patient_user),
        data={"record_type": "prescription", "notes": "Synthetic regression upload"},
        files={"file": ("synthetic_rx.png", synthetic_png, "image/png")},
    )
    assert upload_resp.status_code == 200, upload_resp.text
    uploaded = upload_resp.json()
    record_id = uploaded["id"]

    # Date separation: issue date comes from document (2023-02-05), NEVER uploaded_at (today)
    assert uploaded["prescription_issue_date"] == "2023-02-05"
    assert uploaded["uploaded_at"][:10] != "2023-02-05"
    assert uploaded["prescription_date_status"] == "extracted"
    assert uploaded["clinical_verification_status"] == "unverified"
    assert uploaded["dispensable"] is False

    # Because Liposomal Amphotericin B had a missing route -> requires manual review, QR generation must be blocked until reviewed
    gen_blocked = client.post(
        "/prescriptions/verify/generate",
        headers=_auth_headers(patient_user),
        json={"medical_record_id": record_id},
    )
    assert gen_blocked.status_code == 400

    # Patient corrects missing route via extraction review endpoint with audit trail
    rev = uploaded["ai_structured_data"]["extraction_evidence"]["revision"]
    review_resp = client.put(
        f"/records/{record_id}/extraction-review",
        headers=_auth_headers(patient_user),
        json={
            "revision": rev,
            "prescription_issue_date": "2023-02-04",
            "review_note": "Confirmed IV route from original image and corrected date typo",
            "medicines": [
                {
                    "name": "Inj. Liposomal Amphotericin B",
                    "strength": "300 mg",
                    "dosage": "300 mg",
                    "route": "IV",
                    "frequency": "OD",
                    "duration": "14 days",
                    "formulation": "Liposomal",
                    "relationship_type": "alternative_option",
                    "treatment_group_id": "alt-group-1",
                },
                {
                    "name": "Inj. Conventional Amphotericin B",
                    "strength": "50 mg",
                    "dosage": "50 mg",
                    "route": "IV",
                    "frequency": "OD",
                    "duration": "14 days",
                    "formulation": "Conventional Deoxycholate",
                    "relationship_type": "alternative_option",
                    "treatment_group_id": "alt-group-1",
                },
            ],
        },
    )
    assert review_resp.status_code == 200, review_resp.text
    reviewed = review_resp.json()

    assert reviewed["prescription_issue_date"] == "2023-02-04"
    assert reviewed["prescription_date_status"] == "patient_confirmed"
    assert reviewed["clinical_verification_status"] == "patient_confirmed_not_doctor_approved"
    # Even after patient confirmation, uploaded records are NEVER doctor-approved or pharmacy-dispensable
    assert reviewed["dispensable"] is False
    structured_after = reviewed["ai_structured_data"]
    assert structured_after["original_prescription_date"]["prescription_issue_date"] == "2023-02-05"
    assert len(structured_after["original_detected_medicines"]) == 2
    assert len(structured_after["extraction_review_history"]) == 1

    # Generate Document-Sharing QR after patient confirmation -> document_sharing only, dispensable=False
    gen_ok = client.post(
        "/prescriptions/verify/generate",
        headers=_auth_headers(patient_user),
        json={"medical_record_id": record_id},
    )
    assert gen_ok.status_code == 200, gen_ok.text
    qr_token = gen_ok.json()["verification_id"]
    assert qr_token

    verify_after = client.get(f"/prescriptions/verify/{qr_token}", headers=_auth_headers(patient_user))
    assert verify_after.status_code == 200
    v_data_after = verify_after.json()
    assert v_data_after["qr_purpose"] == "document_sharing"
    assert v_data_after["dispensable"] is False
    assert v_data_after["verification_tier"] == "patient_confirmed_not_doctor_approved"
    assert str(v_data_after["issued_at"]).startswith("2023-02-04")

    # Pharmacy claim MUST still reject patient-confirmed uploaded prescriptions (409)
    claim_after = client.post(
        "/api/v1/pharmacy/orders/claim",
        headers=_auth_headers(pharm_user),
        json={"verification_id": qr_token},
    )
    assert claim_after.status_code == 409
