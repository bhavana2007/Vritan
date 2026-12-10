import hashlib
import io
import json
from pathlib import Path
from unittest.mock import MagicMock

import fitz
import pytest
import requests
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from database import Base, get_db
from main import app
from models import MedicalRecord, Patient, User
import routers.auth
from security import create_access_token
from services import gemini_service, ocr_service, private_files, provider_budget
from services.ocr_service import OCRError, extract_text_from_file


SQLALCHEMY_DATABASE_URL = "sqlite:///:memory:"
engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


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
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


def _create_patient_headers(db_session, email: str, full_name: str) -> dict[str, str]:
    user = User(email=email, role="patient")
    db_session.add(user)
    db_session.flush()
    db_session.add(Patient(user_id=user.id, full_name=full_name))
    db_session.commit()
    token = create_access_token(user_id=user.id, role="patient", email=email, mobile=None, is_verified=True)
    return {"Authorization": f"Bearer {token}"}


def _synthetic_text_image(lines: list[str], *, size=(900, 600), exif_rotate: bool = False) -> bytes:
    img = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(img)
    y = 40
    for line in lines:
        draw.text((40, y), line, fill="black")
        y += 42
    buf = io.BytesIO()
    if exif_rotate:
        exif = Image.Exif()
        exif[274] = 6
        img.save(buf, format="JPEG", quality=90, exif=exif)
    else:
        img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _synthetic_scanned_pdf(lines: list[str]) -> bytes:
    """Create a PDF whose page is an embedded image only (no selectable text layer)."""
    image_bytes = _synthetic_text_image(lines)
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(page.rect, stream=image_bytes)
    raw = doc.tobytes()
    doc.close()
    return raw


def _synthetic_native_pdf(lines: list[str]) -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    y = 72
    for line in lines:
        page.insert_text((50, y), line, fontsize=12)
        y += 22
    raw = doc.tobytes()
    doc.close()
    return raw


def test_provider_diagnostics_distinguish_disabled_unapproved_and_quota(monkeypatch, tmp_path):
    doc = tmp_path / "synthetic-rx.jpg"
    doc.write_bytes(_synthetic_text_image(["SYNTHETIC RX", "Tab Paracetamol 500mg"]))
    approved_hash = hashlib.sha256(doc.read_bytes()).hexdigest()

    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("VRITAN_MANUAL_SQLITE", str(tmp_path / "manual.db"))
    monkeypatch.setattr(ocr_service, "OCR_API_KEY", "synthetic-ocr-key")

    # 1. Synthetic providers disabled
    monkeypatch.delenv("VRITAN_SYNTHETIC_PROVIDERS", raising=False)
    monkeypatch.setenv("VRITAN_SYNTHETIC_DOCUMENT_SHA256", approved_hash)
    with provider_budget.allow_staging_document(doc):
        with pytest.raises(OCRError) as exc:
            extract_text_from_file(doc)
        assert exc.value.error_type == "providers_disabled"

    # 2. Providers enabled, document hash NOT in allowlist (must never bypass allowlist)
    monkeypatch.setenv("VRITAN_SYNTHETIC_PROVIDERS", "1")
    monkeypatch.setenv("VRITAN_SYNTHETIC_DOCUMENT_SHA256", "0" * 64)
    with provider_budget.allow_staging_document(doc):
        with pytest.raises(OCRError) as exc:
            extract_text_from_file(doc)
        assert exc.value.error_type == "unapproved_document"

    # 3. Missing API credentials
    monkeypatch.setenv("VRITAN_SYNTHETIC_DOCUMENT_SHA256", approved_hash)
    monkeypatch.setattr(ocr_service, "OCR_API_KEY", "")
    monkeypatch.delenv("OCR_SPACE_API_KEY", raising=False)
    with provider_budget.allow_staging_document(doc):
        with pytest.raises(OCRError) as exc:
            extract_text_from_file(doc)
        assert exc.value.error_type == "providers_disabled"

    # 4. Approved document + HTTP 429 quota exceeded
    monkeypatch.setattr(ocr_service, "OCR_API_KEY", "synthetic-ocr-key")
    monkeypatch.setattr(
        ocr_service.requests,
        "post",
        lambda *args, **kwargs: MagicMock(status_code=429),
    )
    with provider_budget.allow_staging_document(doc):
        with pytest.raises(OCRError) as exc:
            extract_text_from_file(doc)
        assert exc.value.error_type == "quota_exceeded"


def test_gemini_failure_reasons_are_granular(monkeypatch, tmp_path):
    doc = tmp_path / "approved.jpg"
    doc.write_bytes(_synthetic_text_image(["SYNTHETIC REPORT"]))
    approved_hash = hashlib.sha256(doc.read_bytes()).hexdigest()

    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("VRITAN_MANUAL_SQLITE", str(tmp_path / "manual.db"))
    monkeypatch.setenv("VRITAN_SYNTHETIC_PROVIDERS", "1")
    monkeypatch.setenv("VRITAN_SYNTHETIC_DOCUMENT_SHA256", approved_hash)
    monkeypatch.setattr(gemini_service, "GEMINI_API_KEY", "synthetic-gemini-key")

    payload = {"contents": [{"role": "user", "parts": [{"text": "hello"}]}]}
    with provider_budget.allow_staging_document(doc):
        monkeypatch.setattr(gemini_service.requests, "post", lambda *a, **k: MagicMock(status_code=429))
        assert gemini_service.execute_gemini_request_with_retry(payload)["failure_reason"] == "ai_quota_exceeded"

        monkeypatch.setattr(
            gemini_service.requests,
            "post",
            lambda *a, **k: MagicMock(status_code=404, json=lambda: {"error": {"status": "NOT_FOUND"}}),
        )
        assert gemini_service.execute_gemini_request_with_retry(payload)["failure_reason"] == "ai_model_unavailable"

        def raise_timeout(*a, **k):
            raise requests.ReadTimeout("timed out")

        monkeypatch.setattr(gemini_service.requests, "post", raise_timeout)
        assert gemini_service.execute_gemini_request_with_retry(payload)["failure_reason"] == "ai_timeout"


def test_scanned_pdf_and_native_pdf_and_camera_exif_ocr_paths(monkeypatch, tmp_path):
    # Native selectable-text PDF bypasses external OCR API completely
    native_pdf = tmp_path / "native.pdf"
    native_pdf.write_bytes(_synthetic_native_pdf([
        "SYNTHETIC CLINIC LABORATORY REPORT",
        "Hemoglobin: 13.8 g/dL WBC: 6800 /uL Platelet: 240000",
    ]))
    monkeypatch.setattr(ocr_service, "_call_ocr_api", MagicMock(side_effect=AssertionError("Should not call remote OCR")))
    text = extract_text_from_file(native_pdf)
    assert "Hemoglobin" in text

    # Scanned/image-only PDF renders pages via PyMuPDF even when Poppler (pdftoppm) is missing
    scanned_pdf = tmp_path / "scanned.pdf"
    scanned_pdf.write_bytes(_synthetic_scanned_pdf(["SYNTHETIC SCANNED PRESCRIPTION", "Tab Amoxicillin 500mg"]))
    monkeypatch.setattr(ocr_service.shutil, "which", lambda name: None)
    monkeypatch.setattr(ocr_service, "OCR_API_KEY", "synthetic-ocr-key")
    monkeypatch.setattr(ocr_service, "document_provider_enabled", lambda: True)
    seen_files: list[str] = []

    def fake_ocr_call(path: Path, *, engine: int = 2) -> str:
        seen_files.append(path.name)
        return "SYNTHETIC SCANNED PRESCRIPTION\nTab Amoxicillin 500mg"

    monkeypatch.setattr(ocr_service, "_call_ocr_api", fake_ocr_call)
    scanned_text = extract_text_from_file(scanned_pdf)
    assert "Amoxicillin" in scanned_text
    assert seen_files and seen_files[0].endswith(".jpg")

    # Camera image where Engine 2 returns blank -> falls back cleanly to raw RGB Engine 1
    camera_jpg = tmp_path / "camera_exif.jpg"
    camera_jpg.write_bytes(_synthetic_text_image(["SYNTHETIC HANDWRITTEN NOTE", "Tab Azithromycin"], exif_rotate=True))
    calls: list[int] = []

    def fallback_ocr_call(path: Path, *, engine: int = 2) -> str:
        calls.append(engine)
        return "" if engine == 2 else "SYNTHETIC HANDWRITTEN NOTE\nTab Azithromycin 500mg"

    monkeypatch.setattr(ocr_service, "_call_ocr_api", fallback_ocr_call)
    assert "Azithromycin" in extract_text_from_file(camera_jpg)
    assert calls == [2, 1]


def test_handwritten_multimodal_fallback_and_confidence_gating(client, db_session, monkeypatch):
    headers = _create_patient_headers(db_session, "handwriting@example.invalid", "Handwriting Synthetic Patient")
    handwritten = _synthetic_text_image(["SYNTHETIC HANDWRITTEN RX"])

    # OCR fails with processing_error (empty/unreadable ink) -> multimodal vision succeeds with legible output
    monkeypatch.setattr(routers.auth, "extract_text_from_file", MagicMock(side_effect=OCRError("Unreadable ink", "processing_error")))
    monkeypatch.setattr(gemini_service, "GEMINI_API_KEY", "synthetic-gemini-key")
    monkeypatch.setattr(
        gemini_service,
        "execute_gemini_request_with_retry",
        lambda payload: {
            "candidates": [{
                "content": {
                    "parts": [{
                        "text": json.dumps({
                            "document_type": "prescription",
                            "classification_confidence": 92,
                            "classification_reason": "Handwritten prescription transcribed visually",
                            "doctor_name": "Dr. Synthetic Rao",
                            "hospital": "Synthetic Care Clinic",
                            "diagnosis": "Acute bronchitis",
                            "medicines": [{"name": "Amoxicillin", "dosage": "500mg", "duration": "5 days"}],
                            "transcribed_text": "Dr. Synthetic Rao\nSynthetic Care Clinic\nDx Acute bronchitis\nTab Amoxicillin 500mg 5 days",
                            "legibility_score": 84,
                            "confidence_score": 85,
                        })
                    }]
                }
            }]
        },
    )

    resp_ok = client.post(
        "/records/upload",
        headers=headers,
        data={"record_type": "prescription"},
        files={"file": ("handwritten-rx.jpg", handwritten, "image/jpeg")},
    )
    assert resp_ok.status_code == 200, resp_ok.text
    payload_ok = resp_ok.json()
    assert payload_ok["ai_status"] == "AI_COMPLETED"
    assert any(m["name"].lower() == "amoxicillin" for m in payload_ok["detected_medicines"])

    # Low-confidence illegible handwriting must NOT save unverified/fabricated medicines -> MANUAL_REVIEW_REQUIRED
    monkeypatch.setattr(
        gemini_service,
        "execute_gemini_request_with_retry",
        lambda payload: {
            "candidates": [{
                "content": {
                    "parts": [{
                        "text": json.dumps({
                            "document_type": "prescription",
                            "classification_confidence": 30,
                            "medicines": [],
                            "transcribed_text": "???",
                            "legibility_score": 20,
                            "confidence_score": 22,
                        })
                    }]
                }
            }]
        },
    )
    resp_low = client.post(
        "/records/upload",
        headers=headers,
        data={"record_type": "prescription"},
        files={"file": ("illegible-rx.jpg", handwritten, "image/jpeg")},
    )
    assert resp_low.status_code == 200
    payload_low = resp_low.json()
    assert payload_low["ai_status"] == "MANUAL_REVIEW_REQUIRED"
    assert payload_low["detected_medicines"] == []
    assert payload_low["probable_conditions"] == []


def test_multilingual_upload_search_retrieval_and_authorized_retry_without_duplicates(client, db_session, monkeypatch):
    owner_headers = _create_patient_headers(db_session, "owner-retry@example.invalid", "Retry Synthetic Patient")
    other_headers = _create_patient_headers(db_session, "other-retry@example.invalid", "Other Synthetic Patient")

    raw_bytes = _synthetic_text_image(["SYNTHETIC MULTILINGUAL RX"])
    # Step 1: initial upload fails because document wasn't processed cleanly (or provider outage)
    monkeypatch.setattr(routers.auth, "extract_text_from_file", MagicMock(side_effect=OCRError("Not allowlisted", "unapproved_document")))
    initial = client.post(
        "/records/upload",
        headers=owner_headers,
        data={"record_type": "prescription"},
        files={"file": ("bilingual-rx.jpg", raw_bytes, "image/jpeg")},
    )
    assert initial.status_code == 200
    record = initial.json()
    record_id = record["id"]
    assert record["ai_status"] == "MANUAL_REVIEW_REQUIRED"
    assert json.loads(record["validation_errors"]) == "unapproved_document"
    assert db_session.query(MedicalRecord).count() == 1

    # Step 2: unauthorized patient cannot retry someone else's record
    forbidden = client.post(f"/records/{record_id}/retry-extraction", headers=other_headers)
    assert forbidden.status_code == 403

    # Step 3: authorized retry extracts multilingual OCR + Gemini classification in place (no duplicate record!)
    bilingual_ocr = "चिकित्सक: Dr. Ananya Verma\nApex Heart Institute\nDiagnosis: Mild Hypertension\nTab Telmisartan 40mg OD x 30 days"
    monkeypatch.setattr(routers.auth, "extract_text_from_file", lambda p: bilingual_ocr)
    monkeypatch.setattr(gemini_service, "GEMINI_API_KEY", "synthetic-gemini-key")
    monkeypatch.setattr(
        gemini_service,
        "execute_gemini_request_with_retry",
        lambda payload: {
            "candidates": [{
                "content": {
                    "parts": [{
                        "text": json.dumps({
                            "document_type": "prescription",
                            "classification_confidence": 96,
                            "classification_reason": "Bilingual prescription with medication instructions",
                            "doctor_name": "Dr. Ananya Verma",
                            "hospital": "Apex Heart Institute",
                            "diagnosis": "Mild Hypertension",
                            "medicines": [{"name": "Telmisartan", "dosage": "40mg", "duration": "30 days"}],
                            "confidence_score": 94,
                            "legibility_score": 95,
                        })
                    }]
                }
            }]
        },
    )

    retried = client.post(f"/records/{record_id}/retry-extraction", headers=owner_headers)
    assert retried.status_code == 200, retried.text
    updated = retried.json()
    assert updated["id"] == record_id
    assert db_session.query(MedicalRecord).count() == 1
    assert updated["ai_status"] == "AI_COMPLETED"
    assert any(m["name"].lower() == "telmisartan" for m in updated["detected_medicines"])

    # Step 4: verify search finds updated record and downloaded original bytes remain untouched
    search_res = client.get("/records/my-records?q=Telmisartan", headers=owner_headers)
    assert search_res.status_code == 200
    assert [row["id"] for row in search_res.json()] == [record_id]

    download_res = client.get(f"/records/{record_id}/file", headers=owner_headers)
    assert download_res.status_code == 200
    assert download_res.content == raw_bytes


def test_condition_normalizer_preserves_multiword_diagnoses():
    from services.condition_normalizer import ConditionNormalizer

    assert ConditionNormalizer.normalize("Acute Upper Respiratory Infection") == "Acute Upper Respiratory Infection"
    assert ConditionNormalizer.normalize("Mild Hypertension") == "Mild Hypertension"
    assert ConditionNormalizer.normalize("PE") == "Pulmonary Embolism"
    assert ConditionNormalizer.normalize("HTN") == "Hypertension"


def test_concurrent_retry_extraction_blocks_duplicate_provider_calls(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import threading

    db_file = tmp_path / "concurrent_retry.sqlite3"
    local_engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    local_factory = sessionmaker(bind=local_engine)
    Base.metadata.create_all(local_engine)

    with local_factory() as db:
        user = User(email="concurrent-retry@example.invalid", role="patient")
        db.add(user)
        db.flush()
        db.add(Patient(user_id=user.id, full_name="Concurrent Retry Patient"))
        token = create_access_token(user_id=user.id, role="patient", email=user.email, mobile=None, is_verified=True)
        db.commit()

    def override_db():
        with local_factory() as db:
            yield db

    monkeypatch.setattr(routers.auth, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(private_files, "UPLOAD_ROOT", tmp_path)
    app.dependency_overrides[get_db] = override_db
    headers = {"Authorization": f"Bearer {token}"}

    try:
        raw_bytes = _synthetic_text_image(["SYNTHETIC CONCURRENT RETRY"])
        with TestClient(app) as setup_client:
            initial = setup_client.post(
                "/records/upload",
                headers=headers,
                data={"record_type": "prescription", "save_without_extraction": "true"},
                files={"file": ("concurrent.jpg", raw_bytes, "image/jpeg")},
            )
            assert initial.status_code == 200
            record_id = initial.json()["id"]

        ocr_calls = 0
        ocr_entered = threading.Event()
        release_ocr = threading.Event()

        def slow_ocr(path):
            nonlocal ocr_calls
            ocr_calls += 1
            ocr_entered.set()
            release_ocr.wait(timeout=5)
            return "Dr. Synthetic Rao\nApex Clinic\nDiagnosis: Viral Fever\nTab Paracetamol 500mg BD x 3 days"

        monkeypatch.setattr(routers.auth, "extract_text_from_file", slow_ocr)
        monkeypatch.setattr(gemini_service, "GEMINI_API_KEY", "synthetic-gemini-key")
        monkeypatch.setattr(
            gemini_service,
            "execute_gemini_request_with_retry",
            lambda payload: {
                "candidates": [{
                    "content": {
                        "parts": [{
                            "text": json.dumps({
                                "document_type": "prescription",
                                "classification_confidence": 94,
                                "doctor_name": "Dr. Synthetic Rao",
                                "hospital": "Apex Clinic",
                                "diagnosis": "Viral Fever",
                                "medicines": [{"name": "Paracetamol", "dosage": "500mg", "duration": "3 days"}],
                                "confidence_score": 92,
                                "legibility_score": 94,
                            })
                        }]
                    }
                }]
            },
        )

        def invoke_first():
            return TestClient(app).post(f"/records/{record_id}/retry-extraction", headers=headers)

        def invoke_second():
            assert ocr_entered.wait(timeout=5)
            return TestClient(app).post(f"/records/{record_id}/retry-extraction", headers=headers)

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(invoke_first)
            f2 = pool.submit(invoke_second)
            second_resp = f2.result(timeout=10)
            release_ocr.set()
            first_resp = f1.result(timeout=10)

        statuses = sorted([first_resp.status_code, second_resp.status_code])
        assert statuses == [200, 409]
        assert ocr_calls == 1
        with local_factory() as db:
            assert db.query(MedicalRecord).count() == 1
            row = db.get(MedicalRecord, record_id)
            assert row.ai_status == "AI_COMPLETED"
    finally:
        app.dependency_overrides.clear()
        local_engine.dispose()
