import io
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import fitz
import pytest
from PIL import Image
from unittest.mock import MagicMock
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from main import app
from database import Base, get_db
from models import User, Patient, MedicalRecord
from security import create_access_token
import routers.auth
from services import private_files
from services import ocr_service
from services import provider_budget
from services.ocr_service import OCRError, compress_image

# Use SQLite memory DB for testing
SQLALCHEMY_DATABASE_URL = "sqlite:///:memory:"
engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine
)

@pytest.fixture(name="db_session")
def fixture_db_session():
    Base.metadata.create_all(bind=engine)
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(bind=engine)

@pytest.fixture(name="client")
def fixture_client(db_session, monkeypatch, tmp_path):
    monkeypatch.setattr(routers.auth, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(private_files, "UPLOAD_ROOT", tmp_path)
    def override_get_db():
        try:
            yield db_session
        finally:
            pass
    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


def _fixture_file(extension):
    if extension == "pdf":
        with fitz.open() as document:
            page = document.new_page()
            page.insert_text((30, 40), "Synthetic report fixture for automated document validation.")
            return document.tobytes()
    with io.BytesIO() as buffer:
        Image.new("RGB", (48, 32), "white").save(buffer, format={"jpg": "JPEG", "png": "PNG"}[extension])
        return buffer.getvalue()

def test_upload_medical_record_end_to_end(client, db_session, monkeypatch):
    # Mock firebase token verification
    mock_uid = "firebase_uid_upload_test"
    mock_phone = "+919876543211"
    
    def mock_verify_token(token):
        return {"uid": mock_uid, "phone_number": mock_phone}
        
    monkeypatch.setattr(routers.auth, "verify_firebase_token", mock_verify_token)
    
    # 1. Register patient
    reg_payload = {
        "role": "patient",
        "name": "Integration Test Patient",
        "mobile": "9876543211",
        "firebase_id_token": "valid_token_upload_123",
        "date_of_birth": "1990-05-15",
        "gender": "Male",
        "blood_group": "A+",
        "pin_code": "560001",
        "country": "India",
        "state": "Karnataka",
        "district": "Bangalore",
        "mandal": "Bangalore",
        "city": "Bangalore",
        "consent_status": True,
        "consent_terms": True,
        "consent_privacy": True,
        "consent_medical_storage": True,
        "consent_analytics": True
    }
    reg_resp = client.post("/register", json=reg_payload)
    assert reg_resp.status_code == 200, reg_resp.text
    
    # 2. Login patient to get token
    login_payload = {
        "firebase_id_token": "valid_token_upload_fresh_login",
        "mobile": "9876543211"
    }
    login_resp = client.post("/login/patient-firebase", json=login_payload)
    assert login_resp.status_code == 200, login_resp.text
    auth_data = login_resp.json()
    access_token = auth_data["access_token"]
    headers = {"Authorization": f"Bearer {access_token}"}

    # 3. Mock OCR/AI Services to return rich modern medicine structure
    mock_compress = MagicMock(side_effect=lambda path: path)
    mock_ocr = MagicMock(return_value="Amphotericin B 300mg IV OD for 2 weeks")
    
    mock_gemini_result = {
        "cleaned_text": "Amphotericin B 300mg IV OD for 2 weeks",
        "medicines": [
            {
                "name": "amphotericin B",
                "dosage": "300 mg",
                "duration": "2 weeks",
                "frequency": "IV OD",
                "food_instructions": None,
                "instructions": "Alternative option 1",
                "confidence": 100,
                "validation_reason": "database_exact",
                "match_type": "exact",
                "formulation_metadata": ["Inj", "Liposomal"],
                "generic_name": "amphotericin B",
                "brand_name": "",
                "route": "",
                # Add modern / future additive metadata to test preservation
                "requires_manual_review": False,
                "suspicious_reason": "none",
                "future_validation_metadata": {"custom_score": 9.5}
            }
        ],
        "possible_conditions": ["Infection"],
        "confidence_score": 100,
        "ai_summary": "Inference with 100% confidence",
        "doctor_or_hospital": "Test Hospital",
        "document_type": "prescription",
        "classification_confidence": 95.0,
        "classification_reason": "Matches prescription template",
        "ocr_quality_score": 98.0,
        "processing_time": 1.2,
        "schema_validation_passed": True,
        "validation_errors": "",
        "rejected": False,
        "rejection_reason": ""
    }
    mock_gemini = MagicMock(return_value=mock_gemini_result)

    monkeypatch.setattr(routers.auth, "compress_image", mock_compress)
    monkeypatch.setattr(routers.auth, "extract_text_from_file", mock_ocr)
    monkeypatch.setattr(routers.auth, "structure_medical_text", mock_gemini)

    # 4. Perform POST /records/upload
    invalid = client.post(
        "/records/upload", headers=headers, data={"record_type": "prescription"},
        files={"file": ("prescription.pdf", b"synthetic plain text", "application/pdf")},
    )
    assert invalid.status_code == 415
    mock_ocr.assert_not_called()
    fake_file = io.BytesIO(_fixture_file("pdf"))
    upload_data = {
        "record_type": "prescription",
        "notes": "My first prescription upload"
    }
    
    response = client.post(
        "/records/upload",
        headers=headers,
        data=upload_data,
        files={"file": ("prescription.pdf", fake_file, "application/pdf")}
    )
    
    assert response.status_code == 200, response.text
    record_resp = response.json()
    
    # 5. Verify the response contains the complete medicine object and properties
    assert record_resp["record_type"] == "prescription"
    assert len(record_resp["detected_medicines"]) == 1
    
    med = record_resp["detected_medicines"][0]
    assert med["name"] == "amphotericin B"
    assert med["dosage"] == "300 mg"
    assert med["duration"] == "2 weeks"
    assert med["frequency"] == "IV OD"
    assert med["food_instructions"] is None
    assert med["instructions"] == "Alternative option 1"
    assert med["confidence"] == 100.0
    assert med["validation_reason"] == "database_exact"
    assert med["match_type"] == "exact"
    assert med["formulation_metadata"] == ["Inj", "Liposomal"]
    assert med["generic_name"] == "amphotericin B"
    assert med["brand_name"] == ""
    assert med["route"] == ""
    
    # Verify extra fields survive
    assert med["requires_manual_review"] is False
    assert med["suspicious_reason"] == "none"
    assert med["future_validation_metadata"] == {"custom_score": 9.5}

    # 6. Verify GET /records/my-records returns the record successfully without Pydantic validation errors
    get_resp = client.get("/records/my-records", headers=headers)
    assert get_resp.status_code == 200, get_resp.text
    
    records_list = get_resp.json()
    assert len(records_list) >= 1
    
    # Find our record
    uploaded_record = next((r for r in records_list if r["id"] == record_resp["id"]), None)
    assert uploaded_record is not None
    assert uploaded_record["original_filename"] == record_resp["original_filename"]
    assert len(uploaded_record["detected_medicines"]) == 1
    
    med_recovered = uploaded_record["detected_medicines"][0]
    assert med_recovered["name"] == "amphotericin B"
    assert med_recovered["confidence"] == 100.0
    assert med_recovered["formulation_metadata"] == ["Inj", "Liposomal"]
    assert med_recovered["requires_manual_review"] is False
    assert med_recovered["suspicious_reason"] == "none"
    assert med_recovered["future_validation_metadata"] == {"custom_score": 9.5}


@pytest.fixture
def patient_headers(db_session):
    user = User(email="synthetic-record@example.invalid", role="patient")
    db_session.add(user)
    db_session.flush()
    db_session.add(Patient(user_id=user.id, full_name="Synthetic record owner"))
    db_session.commit()
    token = create_access_token(user_id=user.id, role="patient", email=None, mobile=None, is_verified=True)
    return {"Authorization": "Bearer " + token}


@pytest.mark.parametrize("extension,mime,category", [
    ("jpg", "image/jpeg", "prescription"), ("png", "image/png", "scan"),
    ("pdf", "application/pdf", "report"),
])
def test_provider_failure_preserves_valid_original(client, patient_headers, monkeypatch, extension, mime, category):
    ocr = MagicMock(side_effect=OCRError("Synthetic outage", "timeout"))
    classifier = MagicMock()
    monkeypatch.setattr(routers.auth, "extract_text_from_file", ocr)
    monkeypatch.setattr(routers.auth, "structure_medical_text", classifier)
    data = _fixture_file(extension)
    files = {"file": (f"synthetic.{extension}", data, mime)}
    request = {"record_type": category, "notes": "synthetic upload review marker"}
    headers = {**patient_headers, "Idempotency-Key": str(uuid4())}
    created = client.post("/records/upload", headers=headers, data=request, files=files)
    assert created.status_code == 200, created.text
    record = created.json()
    assert record["record_type"] == category
    assert record["ai_status"] == "MANUAL_REVIEW_REQUIRED"
    assert record["detected_medicines"] == []
    assert record["probable_conditions"] == []
    assert record["extracted_text"] is None
    classifier.assert_not_called()

    retried = client.post("/records/upload", headers=headers, data=request, files=files)
    assert retried.status_code == 200 and retried.json()["id"] == record["id"]
    ocr.assert_called_once()
    viewed = client.get(record["file_url"], headers=patient_headers)
    assert viewed.status_code == 200 and viewed.content == data
    assert viewed.headers["content-type"] == mime
    assert viewed.headers["cache-control"] == "private, no-store"
    assert client.get(record["file_url"]).status_code == 401
    history = client.get("/records/my-records", headers=patient_headers, params={"q": "synthetic upload review marker"})
    assert history.status_code == 200
    assert [row["id"] for row in history.json()] == [record["id"]]


@pytest.mark.parametrize("filename,data,mime,expected", [
    ("synthetic.jpg", _fixture_file("png"), "image/jpeg", 415),
    ("synthetic.jpg", _fixture_file("jpg"), "image/png", 415),
    ("synthetic.jpg", b"\xff\xd8\xffbad", "image/jpeg", 422),
    ("synthetic.pdf", b"%PDF-1.4 synthetic", "application/pdf", 422),
], ids=["signature-mismatch", "mime-mismatch", "truncated-jpeg", "damaged-pdf"])
def test_file_only_save_rejects_malformed_or_mislabeled_upload(client, patient_headers, filename, data, mime, expected):
    response = client.post("/records/upload", headers=patient_headers,
                           data={"record_type": "report", "save_without_extraction": "true"},
                           files={"file": (filename, data, mime)})
    assert response.status_code == expected


def test_manual_save_never_calls_ocr_and_original_is_retained(client, patient_headers, monkeypatch):
    ocr = MagicMock(side_effect=AssertionError)
    monkeypatch.setattr(routers.auth, "extract_text_from_file", ocr)
    response = client.post("/records/upload", headers=patient_headers,
                           data={"record_type": "scan", "save_without_extraction": "true"},
                           files={"file": ("camera.jpg", _fixture_file("jpg"), "image/jpeg")})
    assert response.status_code == 200, response.text
    assert response.json()["ai_status"] == "MANUAL_REVIEW_REQUIRED"
    ocr.assert_not_called()


def test_upload_stays_with_selected_family_profile(client, patient_headers, db_session):
    primary = db_session.query(Patient).filter_by(is_primary=True).one()
    dependent = Patient(user_id=primary.user_id, full_name="Synthetic dependent", is_primary=False)
    db_session.add(dependent)
    db_session.commit()
    selected = {**patient_headers, "X-Patient-Profile-ID": str(dependent.id)}
    response = client.post("/records/upload", headers=selected,
                           data={"record_type": "report", "save_without_extraction": "true"},
                           files={"file": ("sample.pdf", _fixture_file("pdf"), "application/pdf")})
    assert response.status_code == 200, response.text
    record_id = response.json()["id"]
    assert db_session.get(MedicalRecord, record_id).patient_id == dependent.id
    assert client.get("/patient/records", headers=patient_headers).json() == []
    assert [row["id"] for row in client.get("/patient/records", headers=selected).json()] == [record_id]


def test_compressed_png_has_jpeg_extension_and_signature(tmp_path):
    path = tmp_path / "synthetic.png"
    Image.new("RGBA", (64, 2200), "white").save(path)
    result = compress_image(path)
    assert result != path and result.suffix == ".jpg"
    with Image.open(result) as image:
        assert image.format == "JPEG" and max(image.size) <= 1500


def test_low_quality_ocr_does_not_save_clinical_extraction(client, patient_headers, monkeypatch):
    monkeypatch.setattr(routers.auth, "extract_text_from_file", lambda path: "Synthetic OCR pseudo-text" * 5)
    monkeypatch.setattr(routers.auth, "structure_medical_text", lambda **kwargs: {
        "ocr_quality_score": 12, "possible_conditions": ["Untrusted synthetic result"],
    })
    response = client.post("/records/upload", headers=patient_headers, data={"record_type": "report"},
                           files={"file": ("report.jpg", _fixture_file("jpg"), "image/jpeg")})
    assert response.status_code == 200
    record = response.json()
    assert record["ai_status"] == "MANUAL_REVIEW_REQUIRED"
    assert record["probable_conditions"] == [] and record["extracted_text"] is None


def test_ocr_request_uses_matching_mime_and_enables_language_detection(monkeypatch, tmp_path):
    path = tmp_path / "synthetic.jpg"
    path.write_bytes(_fixture_file("jpg"))
    monkeypatch.setattr(ocr_service, "OCR_API_KEY", "synthetic-ocr-key")
    monkeypatch.delenv("OCR_SPACE_LANGUAGE", raising=False)
    expected = "SYNTHETIC\nInforme de prueba\nテスト結果"

    def provider_response(url, *, files, data, timeout):
        assert files["file"][0] == "synthetic.jpg"
        assert files["file"][2] == "image/jpeg"
        assert data["language"] == "auto" and data["OCREngine"] == 2
        return MagicMock(status_code=200, **{"json.return_value": {"ParsedResults": [{"ParsedText": expected}]}})

    monkeypatch.setattr(ocr_service.requests, "post", provider_response)
    assert ocr_service._call_ocr_api(path) == expected


def test_isolated_external_processing_requires_explicit_opt_in_and_fixture_digest(monkeypatch, tmp_path):
    from hashlib import sha256

    sample = tmp_path / "synthetic.jpg"
    sample.write_bytes(_fixture_file("jpg"))
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("VRITAN_MANUAL_SQLITE", str(tmp_path / "unused.db"))
    monkeypatch.setenv("VRITAN_SYNTHETIC_DOCUMENT_SHA256", sha256(sample.read_bytes()).hexdigest())
    monkeypatch.delenv("VRITAN_SYNTHETIC_PROVIDERS", raising=False)
    with provider_budget.allow_staging_document(sample):
        assert not provider_budget.take_provider_request("gemini", document=True)
    monkeypatch.setenv("VRITAN_SYNTHETIC_PROVIDERS", "1")
    assert not provider_budget.take_provider_request("ocr", document=True)
    with provider_budget.allow_staging_document(sample):
        assert provider_budget.take_provider_request("ocr", document=True)
        assert not provider_budget.take_provider_request("email")


def test_concurrent_upload_retry_returns_one_record(tmp_path, monkeypatch):
    database = create_engine(f"sqlite:///{tmp_path / 'isolated.sqlite3'}", connect_args={"check_same_thread": False})
    factory = sessionmaker(bind=database)
    Base.metadata.create_all(database)
    with factory() as db:
        user = User(role="patient")
        db.add(user)
        db.flush()
        db.add(Patient(user_id=user.id, full_name="Synthetic record owner"))
        token = create_access_token(user_id=user.id, role="patient", email=None, mobile=None, is_verified=True)
        db.commit()

    def test_db():
        with factory() as db:
            yield db

    overlap = Barrier(2)

    def unavailable(path):
        overlap.wait(timeout=10)
        raise OCRError("Synthetic outage", "timeout")

    monkeypatch.setattr(routers.auth, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(private_files, "UPLOAD_ROOT", tmp_path)
    monkeypatch.setattr(routers.auth, "extract_text_from_file", unavailable)
    monkeypatch.setitem(app.dependency_overrides, get_db, test_db)
    headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid4())}

    def upload():
        return TestClient(app).post("/records/upload", headers=headers, data={"record_type": "report"},
                                   files={"file": ("sample.png", _fixture_file("png"), "image/png")})

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = list(pool.map(lambda _: upload(), range(2)))
        assert first.status_code == second.status_code == 200
        assert first.json()["id"] == second.json()["id"]
        with factory() as db:
            assert db.query(MedicalRecord).count() == 1
    finally:
        database.dispose()
