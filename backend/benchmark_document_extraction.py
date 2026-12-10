"""Reproducible provider-free comparison on labelled synthetic transcript fixtures."""

from collections import Counter
from contextlib import redirect_stdout
from io import StringIO
import argparse
import json
import os
from pathlib import Path
import re
from statistics import mean, median
from time import perf_counter


RX = "Prescription\nPatient: Synthetic Adult\nDoctor: Dr. Demo Sen\nHospital: Synthetic Demo Clinic\nRx:\nParacetamol 500 mg | twice daily | oral | 5 days"
RX_FIELDS = {"medicine.name": "Paracetamol", "medicine.dosage": "500", "medicine.unit": "mg",
             "medicine.frequency": "twice daily", "medicine.route": "oral", "medicine.duration": "5 days"}
LAB = "Laboratory Report\nHemoglobin | 13.4 | g/dL | 11.0 - 15.0\nPlatelets | 240 | x10^3/uL | 150 - 450"
LAB_FIELDS = {"lab.hemoglobin.value": "13.4", "lab.hemoglobin.unit": "g/dL", "lab.hemoglobin.reference": "11.0 - 15.0",
              "lab.platelets.value": "240", "lab.platelets.unit": "x10^3/uL", "lab.platelets.reference": "150 - 450"}
CASES = (
    ("printed", RX, RX, "prescription", RX_FIELDS),
    ("handwriting", RX, RX.replace("twice daily", "tw ce dai y"), "prescription", RX_FIELDS),
    ("blur", RX, RX.replace("Paracetamol", "Paracetamo").replace("500", "5O0"), "prescription", RX_FIELDS),
    ("rotation", RX, RX, "prescription", RX_FIELDS),
    ("low_light", RX, RX.replace("500 mg | twice daily | oral | 5 days", "500 mg"), "prescription", RX_FIELDS),
    ("multilingual", "ప్రిస్క్రిప్షన్\nPrescription\nRx:\nParacetamol 500 mg | twice daily | oral | 5 days", None, "prescription", RX_FIELDS),
    ("laboratory", LAB, LAB, "lab_report", LAB_FIELDS),
    ("radiology", "Radiology report\nChest X-ray\nFindings: Synthetic opacity.\nImpression: Repeat image for demo.", None,
     "radiology_report", {"report.findings": "Synthetic opacity.", "report.impression": "Repeat image for demo."}),
    ("discharge", "Discharge Summary\nAdmission: 2026-01-08\nDischarge: 2026-01-10\nDiagnosis: Synthetic follow-up.", None,
     "discharge_summary", {"report.diagnosis": "Synthetic follow-up."}),
    ("multipage", LAB, LAB.replace("\nPlatelets", "\n\n--- Page 2 ---\n\nPlatelets"), "lab_report", LAB_FIELDS),
    ("contradiction", RX, RX + "\nParacetamol 250 mg | twice daily | oral | 5 days", "prescription",
     {key: value for key, value in RX_FIELDS.items() if key != "medicine.dosage"}),
    ("non_medical", "Restaurant menu\nPizza burger coffee and snacks\nTotal: 400", None, "not_medical_document", {}),
    ("illegible", RX, "??? ###", "unknown", {}),
)


def normalized(value):
    return " ".join(str(value).casefold().split())


def distance(a, b):
    row = list(range(len(b) + 1))
    for i, left in enumerate(a, 1):
        next_row = [i]
        for j, right in enumerate(b, 1):
            next_row.append(min(row[j] + 1, next_row[-1] + 1, row[j - 1] + (left != right)))
        row = next_row
    return row[-1]


def historical_fields(result):
    fields = {}
    medicines = result.get("medicines") or []
    if medicines:
        medicine = medicines[0]
        fields["medicine.name"] = medicine.get("name")
        dosage = re.fullmatch(r"([\d.]+)\s*([\w/%]+)", medicine.get("dosage") or "")
        if dosage:
            fields["medicine.dosage"], fields["medicine.unit"] = dosage.groups()
        for key in ("frequency", "route", "duration"):
            fields[f"medicine.{key}"] = medicine.get(key)
    for condition in result.get("possible_conditions") or []:
        label, _, value = condition.partition(": ")
        label = "diagnosis" if label.startswith("Possible") else label.casefold()
        if value:
            fields[f"report.{label}"] = value
    return {key: value for key, value in fields.items() if value}


def extraction_fields(result):
    evidence = result.get("extraction_evidence")
    if not evidence:
        return historical_fields(result)
    return {field["key"]: field["value"] for field in evidence["fields"] if field["value"] is not None}


def category(document_type):
    if document_type in {"blood_report", "lab_report"}:
        return "lab_report"
    if document_type in {"xray", "mri", "ct_scan", "ultrasound_report", "radiology_report"}:
        return "radiology_report"
    return document_type


def render_cases(directory):
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont
    import pymupdf

    directory.mkdir(parents=True, exist_ok=True)
    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    labels = {}
    for name, truth, observed, kind, fields in CASES:
        labels[name] = {"document_type": kind, "transcript": truth, "replay_input": truth if observed is None else observed,
                        "expected_fields": fields}
        document_text = (observed if name == "contradiction" else truth).replace("--- Page 2 ---", "").splitlines()
        if name == "multipage":
            with pymupdf.open() as pdf:
                for page_lines in (document_text[:2], document_text[2:]):
                    page = pdf.new_page()
                    page.insert_text((38, 42), "SYNTHETIC DEMO DOCUMENT", fontsize=14)
                    for row, line in enumerate(page_lines):
                        page.insert_text((38, 100 + row * 20), line, fontsize=11)
                pdf.save(directory / "multipage.pdf")
            continue
        image = Image.new("RGB", (1500, 940), "#fffcf3")
        draw = ImageDraw.Draw(image)
        preferred = fonts / ("segoepr.ttf" if name == "handwriting" else "Nirmala.ttc" if name == "multilingual" else "arial.ttf")
        try:
            font = ImageFont.truetype(str(preferred), 30)
        except OSError:
            font = ImageFont.load_default(size=30)
        draw.text((64, 55), "SYNTHETIC DEMO DOCUMENT", font=font, fill="#842525")
        draw.line((64, 108, 1436, 108), fill="#a8a29e", width=2)
        for row, line in enumerate(document_text):
            draw.text((72, 166 + row * 58), line, font=font, fill="#18242e")
        if name == "blur":
            image = image.filter(ImageFilter.GaussianBlur(3.7))
        elif name == "rotation":
            image = image.rotate(12, resample=Image.Resampling.BICUBIC, expand=True, fillcolor="#e8e0cc")
        elif name == "low_light":
            image = ImageEnhance.Brightness(image).enhance(0.37)
        elif name == "illegible":
            image = ImageEnhance.Contrast(image.filter(ImageFilter.GaussianBlur(23))).enhance(0.18)
        image.save(directory / f"{name}.png")
    (directory / "labels.json").write_text(json.dumps(labels, indent=2, ensure_ascii=False), encoding="utf-8")


def run():
    os.environ["APP_ENV"] = "test"
    os.environ.pop("VRITAN_MANUAL_SQLITE", None)
    from database import engine
    from models import MedicineMaster
    from services import gemini_service

    MedicineMaster.__table__.create(engine, checkfirst=True)
    gemini_service._gemini_api_key = lambda: ""
    totals = Counter()
    rows = []
    for name, truth, observed, doc_type, expected in CASES:
        observed = truth if observed is None else observed
        started = perf_counter()
        with redirect_stdout(StringIO()):
            result = gemini_service.structure_medical_text(observed, is_digital=name == "printed")
        elapsed = (perf_counter() - started) * 1000
        predicted = extraction_fields(result)
        correct = sum(key in expected and normalized(expected[key]) == normalized(value) for key, value in predicted.items())
        expected_characters = normalized(truth)
        observed_characters = re.sub(r"\s*--- Page \d+ ---\s*", " ", observed)
        observed_characters = normalized(observed_characters)
        char_errors = distance(expected_characters, observed_characters)
        word_errors = distance(expected_characters.split(), observed_characters.split())
        totals.update(correct=correct, expected=len(expected), predicted=len(predicted),
                      unsupported=sum(normalized(value) not in observed_characters for value in predicted.values()),
                      char_errors=char_errors, chars=len(expected_characters), word_errors=word_errors,
                      words=len(expected_characters.split()), classification=int(category(result.get("document_type")) == doc_type),
                      medicine_expected=sum(key in expected for key in ("medicine.name", "medicine.dosage")),
                      medicine_correct=sum(key in expected and key in predicted and normalized(expected[key]) == normalized(predicted[key])
                                           for key in ("medicine.name", "medicine.dosage")))
        rows.append({"fixture": name, "t_ms": round(elapsed, 2), "correct_fields": correct,
                     "expected_fields": len(expected), "classification": result.get("document_type"),
                     "score": (result.get("extraction_evidence") or {}).get("score", result.get("confidence_score")),
                     "provider_status": result.get("ai_status")})
    matched, expected, predicted = (totals[key] for key in ("correct", "expected", "predicted"))
    print(json.dumps({"counts": dict(totals), "precision": matched / max(1, predicted), "recall": matched / expected,
                      "f1": 2 * matched / (expected + predicted), "cer": totals["char_errors"] / totals["chars"],
                      "wer": totals["word_errors"] / totals["words"], "latency_median_ms": median(row["t_ms"] for row in rows),
                      "latency_mean_ms": mean(row["t_ms"] for row in rows), "provider_calls": 0, "provider_cost": 0,
                      "fixtures": rows}, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture-dir", type=Path)
    args = parser.parse_args()
    if args.fixture_dir:
        render_cases(args.fixture_dir)
    run()
