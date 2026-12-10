"""Conservative, source-linked extraction for patient document review."""

from collections import defaultdict
import re
import unicodedata


WEIGHTS = {
    "image_quality": 15, "text_quality": 20, "cross_source_agreement": 25,
    "field_validation": 20, "source_evidence": 15, "completeness": 5,
}
NUMBER = r"[<>≤≥]?[+-]?\d+(?:[.,]\d+)?"
UNIT = r"(?:mcg|μg|µg|mg|kg|g|mL|ml|iu|units?|%|tablets?|capsules?)"
DURATION = r"\b\d+\s*(?:days?|weeks?|months?|hours?)\b"
FREQUENCY = r"\b(?:once daily|twice daily|three times daily|daily|BID|TID|QID|OD|BD|PRN|SOS|every \d+ hours?)\b"
ROUTE = r"\b(?:oral|orally|topical|intravenous|intramuscular|subcutaneous|inhaled|sublingual)\b"
MEDICATION = re.compile(rf"^(?:medicine\s*:\s*|(?:tab|cap|syp)\.?\s+)?(?P<name>[^\W\d_][\w.'’()/ -]{{1,90}}?)\s+(?P<dose>{NUMBER})\s*(?P<unit>{UNIT})(?=\s|\||,|$)", re.I)
MEDICATION_LABEL = re.compile(r"^medicine\s*:\s*([^|,]{2,90})(?:\||$)", re.I)
LAB_ROW = re.compile(rf"^(?P<test>[^\W\d_][\w ()+%/-]{{1,69}}?)\s*\|\s*(?P<value>{NUMBER})\s*\|\s*(?P<unit>[^|]{{1,32}}?)(?:\s*\|\s*(?P<reference>[^|]{{1,70}}))?$", re.I)
LAB_LINE = re.compile(rf"^(?P<test>[^\W\d_][\w ()+%/-]{{1,69}}?)\s+(?P<value>{NUMBER})\s+(?P<unit>(?:[μµa-z]+/[a-z]+|%))(?:\s+(?P<reference>{NUMBER}\s*[-–]\s*{NUMBER}))?$", re.I)
REPORT_KEYS = {
    "findings": "findings", "impression": "impression", "diagnosis": "diagnosis",
    "admission": "admission_date", "discharge": "discharge_date",
    "hospital course": "hospital_course", "follow-up": "follow_up",
}
LAB_TYPES = {"blood_report", "lab_report", "urine_report", "pathology_report"}
RADIOLOGY_TYPES = {"radiology_report", "xray", "mri", "ct_scan", "ultrasound_report"}
MEDICINE_KEYS = ("name", "dosage", "unit", "frequency", "route", "duration")


def _normalize(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _slug(value):
    return re.sub(r"[^\w]+", "_", _normalize(value)).strip("_")


def _source_lines(text):
    page = 1
    for raw in (text or "")[:60_000].splitlines():
        marker = re.fullmatch(r"\s*--- Page (\d+) ---\s*", raw, re.I)
        if marker:
            page = int(marker[1])
        elif raw.strip():
            yield page, raw.strip()[:500]


def _matched(pattern, value):
    match = re.search(pattern, value, re.I)
    return match[0] if match else None


def _collect(text, doc_type, method, file_path=None, page_methods=None):
    fields = defaultdict(list)
    expected = {}
    medicines = {}
    positions = {}
    if file_path and (method == "native_pdf" or "native_pdf" in (page_methods or {}).values()):
        import pymupdf
        try:
            with pymupdf.open(file_path) as pdf:
                for index, page in enumerate(pdf):
                    if index >= 3:
                        break
                    for *rect, line, _, _ in page.get_text("blocks"):
                        if isinstance(line, str):
                            for item in line.splitlines():
                                positions[(index + 1, item.strip())] = [round(x, 1) for x in rect]
        except (OSError, RuntimeError, ValueError):
            pass

    def add(key, label, value, location, line, *, critical=True):
        expected[key] = (label, critical)
        if value:
            source_method = (page_methods or {}).get(location, method)
            region = positions.get((location, line)) if source_method == "native_pdf" else None
            fields[key].append({
                "value": value.strip(), "source_text": line, "page": location, "region": region,
                "region_units": "pdf_points" if region else None, "method": source_method,
            })

    for page, line in _source_lines(text):
        if len(expected) >= 90:
            break
        if doc_type in {"prescription", "discharge_summary"}:
            med = MEDICATION.match(line)
            named = MEDICATION_LABEL.match(line) if not med else None
            if med or named:
                name = (med["name"] if med else named[1]).strip()
                identity = _slug(name)
                if identity not in medicines:
                    medicines[identity] = "medicine" if not medicines else f"medicine.{identity}"
                prefix = medicines[identity]
                values = (name, med["dose"] if med else None, med["unit"] if med else None,
                          _matched(FREQUENCY, line), _matched(ROUTE, line), _matched(DURATION, line))
                for key, value in zip(MEDICINE_KEYS, values):
                    add(f"{prefix}.{key}", f"{name} / {key.capitalize()}", value, page, line)
        if doc_type in LAB_TYPES:
            lab = LAB_ROW.match(line) or LAB_LINE.match(line)
            if lab:
                test = lab["test"].strip()
                slug = _slug(test)
                for key in ("value", "unit", "reference"):
                    add(f"lab.{slug}.{key}", f"{test} / {key.capitalize()}", lab[key], page, line)
        if ":" in line and doc_type not in {"unknown", "not_medical_document"}:
            label, value = line.split(":", 1)
            key = REPORT_KEYS.get(_normalize(label))
            if key:
                add(f"report.{key}", key.replace("_", " ").capitalize(), value.strip(), page, line)

    if doc_type == "prescription" and not medicines:
        expected.update({f"medicine.{key}": (f"Medication {key}", True) for key in MEDICINE_KEYS})
    if doc_type in LAB_TYPES and not any(key.startswith("lab.") for key in expected):
        expected.update({f"lab.result.{key}": (f"Test {key}", True) for key in ("value", "unit", "reference")})
    if doc_type in RADIOLOGY_TYPES:
        expected.setdefault("report.findings", ("Findings", True))
        expected.setdefault("report.impression", ("Impression", True))
    return expected, fields


def _plausible(key, value):
    if key.endswith((".dosage", ".value")):
        return bool(re.fullmatch(NUMBER, value))
    if key.endswith(".unit"):
        return bool(re.fullmatch(r"[\wμµ/%^·²³ .-]{1,24}", value)) and any(c.isalpha() or c == "%" for c in value)
    if key.endswith(".reference"):
        return bool(re.search(r"\d", value))
    return bool(re.search(r"\w", value))


def _percent(numerator, denominator):
    return round(100 * numerator / denominator, 1) if denominator else None


def _build_field_dimensions(reconciled_data: dict | None, fields: list[dict], doc_type: str) -> dict:
    """Summarize confidence and verification state across all 10 clinical prescription dimensions."""
    dimensions = {
        "medicine_name": {"confidence": None, "status": "missing", "requires_review": True},
        "active_ingredient": {"confidence": None, "status": "missing", "requires_review": True},
        "strength": {"confidence": None, "status": "missing", "requires_review": True},
        "dosage": {"confidence": None, "status": "missing", "requires_review": True},
        "route": {"confidence": None, "status": "missing", "requires_review": True},
        "frequency": {"confidence": None, "status": "missing", "requires_review": True},
        "duration": {"confidence": None, "status": "missing", "requires_review": True},
        "formulation": {"confidence": None, "status": "missing", "requires_review": True},
        "prescription_date": {"confidence": None, "status": "missing", "requires_review": True},
        "treatment_relationships": {"confidence": None, "status": "missing", "requires_review": True},
    }
    if not reconciled_data or doc_type not in {"prescription", "discharge_summary"}:
        return dimensions

    meds = reconciled_data.get("medicines") or []
    med_dim_keys = (
        "medicine_name", "active_ingredient", "strength", "dosage",
        "route", "frequency", "duration", "formulation", "treatment_relationships",
    )
    for dim in med_dim_keys:
        confs = []
        statuses = []
        for m in meds:
            fc = m.get("field_confidence") or {}
            fs = m.get("field_status") or {}
            if dim in fc and fc[dim] is not None:
                confs.append(float(fc[dim]))
            if dim in fs and fs[dim]:
                statuses.append(fs[dim])
        if confs:
            avg_c = round(sum(confs) / len(confs), 1)
            worst_status = (
                "conflicting" if "conflicting" in statuses
                else "requires_review" if "requires_review" in statuses
                else "missing" if "missing" in statuses
                else "one_source" if "one_source" in statuses
                else "corroborated"
            )
            dimensions[dim] = {
                "confidence": avg_c,
                "status": worst_status,
                "requires_review": worst_status in ("conflicting", "requires_review", "missing", "one_source"),
            }

    date_status = reconciled_data.get("prescription_date_status") or "missing"
    date_conf = reconciled_data.get("prescription_date_confidence")
    dimensions["prescription_date"] = {
        "confidence": round(float(date_conf), 1) if date_conf is not None else 0.0,
        "status": date_status,
        "requires_review": date_status not in ("extracted", "patient_confirmed", "clinician_verified") or (float(date_conf or 0) < 85),
    }
    return dimensions


def build_evidence(text, doc_type, *, method="ocr_space", vision_text="", file_path=None,
                   image_quality=None, provider_status=None, classification_score=None,
                   page_methods=None, unread_pages=(), total_pages=None, reconciled_data=None):
    providers = provider_status or {}
    active_text = text or vision_text
    primary = method if text else "gemini_vision"
    expected, candidates = _collect(active_text, doc_type, primary, file_path, page_methods)
    independent = bool(text.strip() and vision_text.strip() and primary != "gemini_vision")
    if independent:
        other_expected, other = _collect(vision_text, doc_type, "gemini_vision")
        for key, labels in other_expected.items():
            # Medication keys are positional for the first row. Keep values from
            # separately transcribed rows visible as disagreements rather than merging doses.
            expected.setdefault(key, labels)
            candidates[key].extend(other.get(key, []))

    fields, reasons = [], []
    agree = compared = valid_count = present = 0
    for key, (label, critical) in expected.items():
        sources = candidates.get(key, [])
        values = {_normalize(source["value"]): source["value"] for source in sources}
        conflicting = len(values) > 1
        single = sources[0]["value"] if sources and not conflicting else None
        valid = bool(single and _plausible(key, single))
        if sources:
            present += 1
        valid_count += valid
        if len({source["method"] for source in sources}) > 1:
            compared += 1
            agree += not conflicting
        if conflicting:
            reasons.append(f"Conflicting values for {label}")
        elif not single:
            reasons.append(f"Missing {label}")
        elif not valid:
            reasons.append(f"Check format for {label}")
        level = "conflict" if conflicting else "missing" if not single else "review" if not valid else (
            "corroborated" if len({source["method"] for source in sources}) > 1 else "one_source"
        )
        fields.append({"key": key, "label": label, "value": single if valid else None, "sources": sources[:6],
                       "validation": "format_valid" if valid else "conflicting" if conflicting else "missing" if not single else "invalid_format",
                       "evidence_level": level, "conflicts": list(values.values()) if conflicting else [],
                       "requires_review": critical or not valid})

    # If reconciled prescription data is provided, add structured date and medicine field evidence cleanly
    if isinstance(reconciled_data, dict) and doc_type in {"prescription", "discharge_summary"}:
        date_val = reconciled_data.get("prescription_issue_date")
        date_status = reconciled_data.get("prescription_date_status") or "missing"
        date_raw = reconciled_data.get("prescription_date_raw")
        if not any(f["key"] == "prescription.issue_date" for f in fields):
            fields.append({
                "key": "prescription.issue_date",
                "label": "Prescription Issue Date",
                "value": date_val,
                "sources": [{"method": "reconciler", "value": date_raw or date_val or "", "source_text": date_raw or "Not detected"}] if date_raw else [],
                "validation": "format_valid" if date_val and date_status == "extracted" else "missing" if date_status == "missing" else "review",
                "evidence_level": "one_source" if date_val and date_status == "extracted" else "missing" if date_status == "missing" else "review",
                "conflicts": [],
                "requires_review": date_status != "extracted" or not date_val,
            })
        if date_status in ("missing", "requires_review"):
            msg = reconciled_data.get("prescription_date_reason") or "Prescription date requires review."
            if msg not in reasons:
                reasons.append(msg)

        for idx, med in enumerate(reconciled_data.get("medicines") or []):
            med_name = med.get("name") or f"Medicine {idx + 1}"
            slug = _slug(med_name) or f"item_{idx}"
            prefix = f"rx_med.{idx}.{slug}"
            for attr, label in (
                ("name", "Medicine Name"),
                ("active_ingredient", "Active Ingredient"),
                ("strength", "Strength"),
                ("dosage", "Dosage"),
                ("route", "Route"),
                ("frequency", "Frequency"),
                ("duration", "Duration"),
                ("formulation", "Formulation"),
                ("relationship_type", "Treatment Relationship"),
            ):
                val = med.get(attr)
                f_key = f"{prefix}.{attr}"
                f_stat = (med.get("field_status") or {}).get("medicine_name" if attr == "name" else "treatment_relationships" if attr == "relationship_type" else attr, "missing")
                f_conf_list = (med.get("field_conflicts") or {}).get(attr, [])
                fields.append({
                    "key": f_key,
                    "label": f"{med_name} / {label}",
                    "value": val,
                    "sources": med.get("source_evidence") or [],
                    "validation": "conflicting" if f_stat == "conflicting" else "format_valid" if val else "missing",
                    "evidence_level": "conflict" if f_stat == "conflicting" else f_stat,
                    "conflicts": f_conf_list,
                    "requires_review": f_stat in ("missing", "conflicting", "requires_review") or attr in ("name", "strength", "route", "formulation"),
                })

    letters = sum(char.isalnum() or unicodedata.category(char).startswith("M") for char in active_text)
    meaningful = sum(1 for char in active_text if not char.isspace())
    text_quality = min(100.0, (_percent(letters, meaningful) or 0)) if active_text.strip() else None
    completeness = _percent(present, len(expected))
    component_values = {
        "image_quality": image_quality, "text_quality": text_quality,
        "cross_source_agreement": _percent(agree, compared) if independent else None,
        "field_validation": _percent(valid_count, present),
        "source_evidence": _percent(sum(bool(field["sources"]) and field["value"] is not None for field in fields), present),
        "completeness": completeness,
    }
    components = {key: {"score": score, "weight": WEIGHTS[key]} for key, score in component_values.items()}
    available_weight = sum(WEIGHTS[key] for key, score in component_values.items() if score is not None)
    evidence_score = round(sum(WEIGHTS[key] * (score or 0) / 100 for key, score in component_values.items()), 1)
    field_dimensions = _build_field_dimensions(reconciled_data, fields, doc_type)
    critical_uncertainty = any(
        dim["status"] in ("missing", "conflicting", "requires_review")
        for key, dim in field_dimensions.items()
        if key in ("medicine_name", "strength", "route", "formulation", "prescription_date", "treatment_relationships")
    ) if isinstance(reconciled_data, dict) and doc_type in {"prescription", "discharge_summary"} else False

    if critical_uncertainty:
        evidence_score = min(evidence_score, 64.9)

    if any(field["requires_review"] for field in fields):
        reasons.insert(0, "Compare clinical fields with the original document before confirming")
    if not active_text.strip():
        reasons.append("No usable transcription was available")
    elif not fields:
        reasons.append("No structured clinical fields could be linked to the source")
    if unread_pages:
        reasons.append("Review unreadable or unavailable pages: " + ", ".join(map(str, unread_pages)))
    if total_pages and total_pages > 3:
        reasons.append(f"Only the first 3 of {total_pages} pages were processed")
    return {
        "version": "evidence-v1", "revision": 0, "score": evidence_score if available_weight else None, "available_weight": available_weight,
        "classification_score": classification_score, "readability": image_quality,
        "completeness": completeness, "components": components, "fields": fields,
        "field_dimensions": field_dimensions,
        "critical_uncertainty": critical_uncertainty,
        "disclaimer": "Extraction evidence scores reflect source legibility and cross-source alignment only, NOT the probability that a prescription is medically correct.",
        "review_reasons": reasons, "review_status": "requires_review" if reasons else "unreviewed", "providers": providers,
    }


def clinical_fields(evidence, reconciled_medicines=None):
    """Project substantiated fields onto the patient card, preserving reconciled structured fields when available."""
    medicines = defaultdict(dict)
    reports = {}
    conflicted_fields_by_med = defaultdict(set)
    for field in evidence["fields"]:
        key = field["key"]
        if key.startswith("medicine."):
            prefix, attribute = key.rsplit(".", 1)
            if field.get("conflicts"):
                conflicted_fields_by_med[prefix].add(attribute)
            if field["value"] is not None:
                medicines[prefix][attribute] = field["value"]
        elif field["value"] is not None and key in {"report.diagnosis", "report.findings", "report.impression"}:
            reports[key.split(".", 1)[1].capitalize()] = field["value"]

    # If reconciled_medicines were explicitly computed (e.g. from Gemini + OCR reconciler), preserve them
    # while ensuring any cross-source conflicted field detected in evidence stays null/unaccepted.
    if isinstance(reconciled_medicines, list) and reconciled_medicines:
        projected = []
        for med in reconciled_medicines:
            if not isinstance(med, dict) or not med.get("name"):
                continue
            item = dict(med)
            # Check if evidence detected a conflict for this medicine name
            med_slug = _slug(item["name"])
            for prefix, bad_attrs in conflicted_fields_by_med.items():
                if prefix == "medicine" or prefix.endswith(f".{med_slug}"):
                    for attr in bad_attrs:
                        item[attr] = None
                        item["requires_manual_review"] = True
                        item["unverified"] = True
            projected.append(item)
        return projected, [f"{label}: {value}" for label, value in reports.items()]

    projected_medicines = []
    for medicine in medicines.values():
        if not medicine.get("name"):
            continue
        projected = {**medicine, "requires_manual_review": True, "unverified": True}
        if medicine.get("dosage") and medicine.get("unit"):
            projected["dosage"] = f"{medicine['dosage']} {medicine['unit']}"
        projected_medicines.append(projected)
    return projected_medicines, [f"{label}: {value}" for label, value in reports.items()]
