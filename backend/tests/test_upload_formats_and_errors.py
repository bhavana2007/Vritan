import io
import json
from unittest.mock import MagicMock

import fitz
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from database import Base, get_db
from main import app
from models import Patient, User
import routers.auth
from security import create_access_token
from services import ocr_service, private_files
from services.ocr_service import OCRError, compress_image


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


@pytest.fixture(name="patient_headers")
def fixture_patient_headers(db_session):
    user = User(email="synthetic-formats@example.invalid", role="patient")
    db_session.add(user)
    db_session.flush()
    db_session.add(Patient(user_id=user.id, full_name="Synthetic Format Patient"))
    db_session.commit()
    token = create_access_token(user_id=user.id, role="patient", email=None, mobile=None, is_verified=True)
    return {"Authorization": f"Bearer {token}"}


def _jpeg_bytes(*, mode="RGB", size=(120, 80), progressive=False, exif_orientation=None, quality=85) -> bytes:
    buf = io.BytesIO()
    img = Image.new(mode, size, 255 if mode == "L" else (0, 0, 0, 0) if mode == "CMYK" else (245, 248, 250))
    kwargs = {"format": "JPEG", "quality": quality, "progressive": progressive}
    if exif_orientation is not None:
        exif = Image.Exif()
        exif[0x0112] = exif_orientation
        kwargs["exif"] = exif.tobytes()
    img.save(buf, **kwargs)
    return buf.getvalue()


def _png_bytes(mode="RGB", size=(120, 80)) -> bytes:
    buf = io.BytesIO()
    color = 200 if mode in ("L", "LA") else (255, 255, 255, 255) if mode == "RGBA" else (255, 255, 255)
    img = Image.new(mode, size, color)
    img.save(buf, format="PNG")
    return buf.getvalue()


def _webp_bytes(mode="RGB", size=(120, 80)) -> bytes:
    buf = io.BytesIO()
    img = Image.new(mode, size, (240, 240, 240, 255) if mode == "RGBA" else (240, 240, 240))
    img.save(buf, format="WEBP")
    return buf.getvalue()


def _valid_pdf_bytes() -> bytes:
    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_text((36, 48), "Synthetic Rx: Paracetamol 500mg BD for 3 days. Dr. Synthetic.")
        return doc.tobytes()


def _encrypted_pdf_bytes() -> bytes:
    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_text((36, 48), "Encrypted synthetic Rx")
        return doc.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="user")


def _large_noisy_png_bytes() -> bytes:
    # Build an image whose uncompressed/noisy PNG exceeds 1 MB while staying under 10 MB.
    import os as _os
    raw = _os.urandom(900 * 900 * 3)
    img = Image.frombytes("RGB", (900, 900), raw)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    data = buf.getvalue()
    assert 1_000_000 < len(data) < 10_000_000
    return data


@pytest.mark.parametrize(
    "filename,payload_fn,mime",
    [
        ("standard.jpg", lambda: _jpeg_bytes(), "image/jpeg"),
        ("progressive.jpg", lambda: _jpeg_bytes(progressive=True), "image/jpeg"),
        ("exif_smartphone.JPG", lambda: _jpeg_bytes(size=(300, 200), exif_orientation=6), "image/jpeg"),
        ("grayscale.jpeg", lambda: _jpeg_bytes(mode="L"), "image/jpeg"),
        ("cmyk_scan.jpg", lambda: _jpeg_bytes(mode="CMYK"), "image/jpeg"),
        ("alpha.PNG", lambda: _png_bytes(mode="RGBA"), "image/png"),
        ("grayscale_alpha.png", lambda: _png_bytes(mode="LA"), "image/png"),
        ("modern.webp", lambda: _webp_bytes(mode="RGB"), "image/webp"),
        ("missing_mime.JPG", lambda: _jpeg_bytes(exif_orientation=3), ""),
        ("generic_mime.jpg", lambda: _jpeg_bytes(), "application/octet-stream"),
        ("alias_pjpeg.jpg", lambda: _jpeg_bytes(), "image/pjpeg"),
        ("alias_xpng.png", lambda: _png_bytes(), "image/x-png"),
        ("large_valid.png", _large_noisy_png_bytes, "image/png"),
        ("valid_rx.PDF", _valid_pdf_bytes, "application/pdf"),
    ],
)
def test_supported_valid_formats_succeed_and_preserve_original_bytes(
    client, patient_headers, monkeypatch, filename, payload_fn, mime
):
    payload = payload_fn()

    def fake_ocr(path):
        assert path.exists()
        assert path.stat().st_size <= 950_000 or path.suffix.lower() == ".pdf"
        return "Rx Tab Paracetamol 500mg BD for 5 days Dr. Rao Synthetic Hospital"

    monkeypatch.setattr(routers.auth, "extract_text_from_file", fake_ocr)
    monkeypatch.setattr(
        routers.auth,
        "structure_medical_text",
        lambda **kwargs: {
            "cleaned_text": "Rx Tab Paracetamol 500mg BD",
            "medicines": [{"name": "Paracetamol", "dosage": "500 mg", "duration": "5 days"}],
            "possible_conditions": ["Fever"],
            "confidence_score": 92,
            "ai_summary": "Synthetic summary",
            "doctor_or_hospital": "Dr. Rao - Synthetic Hospital",
            "document_type": "prescription",
            "classification_confidence": 95,
            "classification_reason": "Prescription keywords",
            "ocr_quality_score": 90,
            "processing_time": 0.2,
            "schema_validation_passed": True,
            "validation_errors": "",
            "rejected": False,
            "ai_status": "AI_COMPLETED",
        },
    )

    resp = client.post(
        "/records/upload",
        headers=patient_headers,
        data={"record_type": "prescription"},
        files={"file": (filename, payload, mime)},
    )
    assert resp.status_code == 200, resp.text
    record = resp.json()
    assert record["record_type"] == "prescription"
    assert record["ai_status"] == "AI_COMPLETED"

    preview = client.get(record["file_url"], headers=patient_headers)
    assert preview.status_code == 200
    assert preview.content == payload


@pytest.mark.parametrize(
    "filename,payload,mime,expected_status,expected_keyword",
    [
        ("9.jpg", _png_bytes(), "image/jpeg", 415, "mismatch"),
        ("91.jpg", _webp_bytes(), "image/jpeg", 415, "mismatch"),
        ("73.png", _jpeg_bytes(), "image/png", 415, "mismatch"),
        ("disguised.jpg", b"<html><body>not an image</body></html>", "image/jpeg", 415, "Unsupported file format"),
        ("fake_exe.jpg", b"MZ\x90\x00\x03\x00\x00\x00", "image/jpeg", 415, "Unsupported file format"),
        ("photo.heic", b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00", "image/heic", 415, "Unsupported file format"),
        ("empty.jpg", b"", "image/jpeg", 422, "empty"),
        ("truncated.jpg", b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00", "image/jpeg", 422, "Corrupted"),
        ("corrupt.png", b"\x89PNG\r\n\x1a\nbadpngdata", "image/png", 422, "Corrupted"),
        ("damaged.pdf", b"%PDF-1.4\n1 0 obj\n<<>>\nbroken", "application/pdf", 422, "Corrupted"),
        ("locked.pdf", _encrypted_pdf_bytes(), "application/pdf", 422, "Corrupted or locked PDF"),
    ],
)
def test_mislabeled_unsupported_and_corrupted_files_return_actionable_errors(
    client, patient_headers, filename, payload, mime, expected_status, expected_keyword
):
    resp = client.post(
        "/records/upload",
        headers=patient_headers,
        data={"record_type": "prescription"},
        files={"file": (filename, payload, mime)},
    )
    assert resp.status_code == expected_status, resp.text
    detail = resp.json()["detail"]
    assert "does not match its document type" not in detail.lower()
    assert expected_keyword.lower() in detail.lower()


def test_compress_image_normalizes_cmyk_webp_exif_and_large_images_on_copy_only(tmp_path):
    for name, raw in [
        ("cmyk.jpg", _jpeg_bytes(mode="CMYK", size=(1800, 1200))),
        ("exif.jpg", _jpeg_bytes(size=(200, 100), exif_orientation=6)),
        ("photo.webp", _webp_bytes(size=(400, 300))),
        ("large.png", _large_noisy_png_bytes()),
    ]:
        src = tmp_path / name
        src.write_bytes(raw)
        comp = compress_image(src)
        assert comp != src
        assert comp.suffix == ".jpg"
        assert src.read_bytes() == raw
        assert comp.stat().st_size <= 950_000
        with Image.open(comp) as img:
            assert img.format == "JPEG"
            assert img.mode in ("RGB", "L")
            if name == "exif.jpg":
                # Orientation=6 rotates 200x100 into 100x200 upright.
                assert img.size == (100, 200)


def test_manual_review_fallback_when_ocr_or_gemini_unavailable(client, patient_headers, monkeypatch):
    monkeypatch.setattr(routers.auth, "extract_text_from_file", MagicMock(side_effect=OCRError("Down", "api_error")))
    resp_ocr_down = client.post(
        "/records/upload",
        headers=patient_headers,
        data={"record_type": "prescription"},
        files={"file": ("9.jpg", _jpeg_bytes(), "image/jpeg")},
    )
    assert resp_ocr_down.status_code == 200
    assert resp_ocr_down.json()["ai_status"] == "MANUAL_REVIEW_REQUIRED"
    assert json.loads(resp_ocr_down.json()["validation_errors"]) == "api_error"

    monkeypatch.setattr(routers.auth, "extract_text_from_file", lambda p: "Rx Tab Metformin 500mg" * 4)
    monkeypatch.setattr(routers.auth, "structure_medical_text", MagicMock(side_effect=RuntimeError("Gemini offline")))
    resp_ai_down = client.post(
        "/records/upload",
        headers=patient_headers,
        data={"record_type": "prescription"},
        files={"file": ("91.jpg", _jpeg_bytes(), "image/jpeg")},
    )
    assert resp_ai_down.status_code == 200
    assert resp_ai_down.json()["ai_status"] == "MANUAL_REVIEW_REQUIRED"
    assert json.loads(resp_ai_down.json()["validation_errors"]) == "classification_unavailable"
