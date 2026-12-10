from io import BytesIO

import pymupdf
from PIL import Image, ImageDraw

from services.extraction_evidence import build_evidence, clinical_fields
from services import ocr_service


def test_unavailable_sources_keep_full_denominator_and_critical_fields_require_review():
    text = "Prescription\nParacetamol 500 mg | twice daily | oral | 5 days"
    result = build_evidence(text, "prescription", provider_status={"gemini": "timeout"})
    assert result["components"]["cross_source_agreement"] == {"score": None, "weight": 25}
    assert result["available_weight"] == 60
    assert result["score"] <= 60
    assert all(field["requires_review"] for field in result["fields"])
    assert result["providers"]["gemini"] == "timeout"
    assert next(field for field in result["fields"] if field["key"] == "medicine.unit")["value"] == "mg"


def test_independent_conflict_has_original_evidence_and_no_accepted_dose():
    left = "Prescription\nParacetamol 500 mg | oral"
    right = "Prescription\nParacetamol 250 mg | oral"
    evidence = build_evidence(left, "prescription", vision_text=right)
    dose = next(field for field in evidence["fields"] if field["key"] == "medicine.dosage")
    assert dose["value"] is None
    assert dose["conflicts"] == ["500", "250"]
    assert [source["method"] for source in dose["sources"]] == ["ocr_space", "gemini_vision"]
    assert clinical_fields(evidence)[0][0].get("dosage") is None
    assert evidence["components"]["cross_source_agreement"]["score"] == 75


def test_mixed_pdf_provenance_respects_budget_and_original_bytes(tmp_path, monkeypatch):
    path = tmp_path / "mixed.pdf"
    with pymupdf.open() as pdf:
        native = pdf.new_page()
        native.insert_text((40, 60), "Laboratory Report\nHemoglobin | 13.4 | g/dL | 11.0 - 15.0")
        image = Image.new("RGB", (400, 160), "white")
        ImageDraw.Draw(image).text((5, 8), "Synthetic scan", fill="black")
        with BytesIO() as stream:
            image.save(stream, "PNG")
            for _ in range(3):
                pdf.new_page().insert_image(pymupdf.Rect(40, 40, 440, 200), stream=stream.getvalue())
        pdf.save(path)
    original = path.read_bytes()
    monkeypatch.setattr(ocr_service, "_ocr_api_key", lambda: "fixture")
    monkeypatch.setattr(ocr_service, "document_provider_enabled", lambda: True)
    calls = []

    def ocr(image_path):
        calls.append(image_path.stat().st_size)
        return "Platelets | 240 | x10^3/uL | 150 - 450" if len(calls) == 1 else ""

    monkeypatch.setattr(ocr_service, "_call_ocr_api", ocr)
    transcript = ocr_service.extract_text_from_file(path)
    evidence = build_evidence(transcript, "lab_report", method="native_pdf", file_path=path,
                              page_methods=transcript.page_methods, unread_pages=transcript.unread_pages,
                              total_pages=transcript.total_pages)
    assert path.read_bytes() == original
    assert len(calls) == 2 and max(calls) <= 950_000
    fields = {field["key"]: field["sources"][0] for field in evidence["fields"]}
    assert fields["lab.hemoglobin.value"]["region_units"] == "pdf_points"
    assert fields["lab.platelets.value"]["method"] == "ocr_space"
    assert fields["lab.platelets.value"]["page"] == 2
    assert any("first 3 of 4" in reason for reason in evidence["review_reasons"])


def test_smtp_refusal_is_failure_and_reserved_profile_never_sends(monkeypatch):
    from services import email_service

    monkeypatch.setenv("VRITAN_FULL_STAGING", "1")
    monkeypatch.setenv("SMTP_USERNAME", "fixture-sender@my-company.invalid")
    monkeypatch.setenv("SMTP_PASSWORD", "placeholder-for-mocked-transport")
    monkeypatch.setenv("STAGING_ALLOWED_EMAIL_RECIPIENTS", "person@vr-demo-host.com")
    monkeypatch.setattr(email_service, "reserve_provider_usage", lambda _: None)
    monkeypatch.setattr(email_service, "record_integration_event", lambda *args, **kwargs: None)
    envelope = []

    class Refusal:
        def ehlo(self): pass
        def starttls(self, *, context): assert context.check_hostname
        def login(self, username, password): pass
        def send_message(self, message, **envelope_options):
            assert envelope_options["to_addrs"] == [message["To"]]
            envelope.append(message["To"])
            return {message["To"]: (550, b"rejected fixture")}
        def quit(self): pass

    monkeypatch.setattr(email_service.smtplib, "SMTP", lambda **kwargs: Refusal())
    assert not email_service._send_email("person@vr-demo-host.com", "Probe", "Fixture")
    assert not email_service._send_email("patient@example.test", "Probe", "Fixture")
    assert envelope == ["person@vr-demo-host.com"]
