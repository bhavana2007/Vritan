"""Multilingual, negation-aware clinical surveillance extraction & normalization engine."""

from __future__ import annotations

from datetime import date, datetime
import json
import os
import re
from typing import Any, Optional

from sqlalchemy.orm import Session

from surveillance_models import SurveillanceDisease


DEFAULT_SURVEILLANCE_DISEASES = [
    {
        "disease_code": "ICD11-1D60",
        "canonical_name": "Nipah Virus Disease",
        "category": "Viral Hemorrhagic / Zoonotic",
        "synonyms": [
            "nipah", "nipah virus", "nipah virus disease", "nipah encephalitis", "niv", "henipavirus",
            "నిపా", "నిపా వైరస్", "निपाह", "निपाह वायरस",
        ],
        "notifiable": True,
        "verification_rule": {"requires_lab_or_explicit_final": True, "lab_markers": ["rt-pcr", "pcr", "elisa", "igm", "niv", "positive", "detected"]},
        "reinfection_window_days": 120,
        "alert_threshold_daily": 3,
    },
    {
        "disease_code": "ICD10-A90",
        "canonical_name": "Dengue Fever",
        "category": "Vector-Borne",
        "synonyms": ["dengue", "dengue fever", "dengue hemorrhagic fever", "dhf", "డెంగ్యూ", "డెంగ్యూ జ్వరం", "डेंगू", "डेंगू बुखार"],
        "notifiable": True,
        "verification_rule": {"requires_lab_or_explicit_final": True, "lab_markers": ["ns1", "igm", "elisa", "positive", "detected"]},
        "reinfection_window_days": 90,
        "alert_threshold_daily": 5,
    },
    {
        "disease_code": "ICD10-B50",
        "canonical_name": "Malaria",
        "category": "Vector-Borne",
        "synonyms": ["malaria", "plasmodium", "p. falciparum", "p. vivax", "falciparum malaria", "మలేరియా", "मलेरिया"],
        "notifiable": True,
        "verification_rule": {"requires_lab_or_explicit_final": True, "lab_markers": ["smear", "rdt", "antigen", "positive"]},
        "reinfection_window_days": 90,
        "alert_threshold_daily": 5,
    },
    {
        "disease_code": "ICD10-A15",
        "canonical_name": "Tuberculosis",
        "category": "Respiratory / Bacterial",
        "synonyms": ["tuberculosis", "tb", "pulmonary tb", "pulmonary tuberculosis", "mdr-tb", "క్షయ", "క్షయ వ్యాధి", "टीबी", "तपेदिक", "क्षय रोग"],
        "notifiable": True,
        "verification_rule": {"requires_lab_or_explicit_final": True, "lab_markers": ["cbnaat", "genexpert", "afb", "sputum", "positive"]},
        "reinfection_window_days": 180,
        "alert_threshold_daily": 4,
    },
    {
        "disease_code": "ICD10-U07.1",
        "canonical_name": "COVID-19",
        "category": "Respiratory / Viral",
        "synonyms": ["covid", "covid-19", "sars-cov-2", "coronavirus", "కోవిడ్", "कोविड"],
        "notifiable": True,
        "verification_rule": {"requires_lab_or_explicit_final": True, "lab_markers": ["rt-pcr", "rat", "positive", "detected"]},
        "reinfection_window_days": 90,
        "alert_threshold_daily": 10,
    },
    {
        "disease_code": "ICD10-A01",
        "canonical_name": "Typhoid Fever",
        "category": "Water-Borne",
        "synonyms": ["typhoid", "typhoid fever", "enteric fever", "salmonella typhi", "టైఫాయిడ్", "टाइफाइड"],
        "notifiable": True,
        "verification_rule": {"requires_lab_or_explicit_final": True, "lab_markers": ["widal", "blood culture", "positive"]},
        "reinfection_window_days": 60,
        "alert_threshold_daily": 5,
    },
    {
        "disease_code": "ICD10-A00",
        "canonical_name": "Cholera",
        "category": "Water-Borne",
        "synonyms": ["cholera", "vibrio cholerae", "కలరా", "हैजा", "कॉलेरा"],
        "notifiable": True,
        "verification_rule": {"requires_lab_or_explicit_final": True, "lab_markers": ["stool culture", "hanging drop", "positive"]},
        "reinfection_window_days": 60,
        "alert_threshold_daily": 3,
    },
    {
        "disease_code": "ICD10-A92.0",
        "canonical_name": "Chikungunya",
        "category": "Vector-Borne",
        "synonyms": ["chikungunya", "chikungunya fever", "చికున్‌గున్యా", "चिकनगुनिया"],
        "notifiable": True,
        "verification_rule": {"requires_lab_or_explicit_final": False, "lab_markers": ["igm", "rt-pcr", "positive"]},
        "reinfection_window_days": 90,
        "alert_threshold_daily": 5,
    },
    {
        "disease_code": "ICD10-J18",
        "canonical_name": "Acute Respiratory Infection / Pneumonia",
        "category": "Respiratory",
        "synonyms": ["pneumonia", "pnumonia", "sari", "severe acute respiratory infection", "lri", "న్యుమోనియా", "निमोनिया"],
        "notifiable": False,
        "verification_rule": {"requires_lab_or_explicit_final": False, "lab_markers": ["cxr", "infiltrate", "positive"]},
        "reinfection_window_days": 45,
        "alert_threshold_daily": 8,
    },
    {
        "disease_code": "ICD10-A09",
        "canonical_name": "Acute Gastroenteritis",
        "category": "Water-Borne",
        "synonyms": ["acute gastroenteritis", "acute ge", "gastroenteritis", "gastroentritis"],
        "notifiable": False,
        "verification_rule": {"requires_lab_or_explicit_final": False, "lab_markers": []},
        "reinfection_window_days": 30,
        "alert_threshold_daily": 10,
    },
    {
        "disease_code": "ICD10-J11",
        "canonical_name": "Influenza (Seasonal / H1N1)",
        "category": "Respiratory / Viral",
        "synonyms": ["influenza", "h1n1", "swine flu", "flu", "ఫ్లూ", "इन्फ्लुएंजा", "स्वाइन फ्लू"],
        "notifiable": True,
        "verification_rule": {"requires_lab_or_explicit_final": True, "lab_markers": ["rt-pcr", "pcr", "swab", "positive"]},
        "reinfection_window_days": 60,
        "alert_threshold_daily": 6,
    },
    {
        "disease_code": "ICD10-G04.9",
        "canonical_name": "Acute Encephalitis Syndrome",
        "category": "Neurological / Vector & Viral",
        "synonyms": ["acute encephalitis syndrome", "aes", "viral encephalitis", "మెదడు వాపు", "दिमागी बुखार"],
        "notifiable": True,
        "verification_rule": {"requires_lab_or_explicit_final": True, "lab_markers": ["csf", "igm", "pcr", "positive"]},
        "reinfection_window_days": 90,
        "alert_threshold_daily": 3,
    },
]

_NEGATION_RE = re.compile(
    r"\b(?:ruled\s+out|rule\s+out\s+(?:completed|achieved)|negative(?:\s+for)?|not\s+detected|"
    r"no\s+evidence\s+of|excluded|absent|free\s+of|non[-\s]?reactive|misdiagnosed\s+as|"
    r"discarded|not\s+confirmed)\b|"
    r"(?:లేదు|నిర్ధారణ\s+కాలేదు|నెగెటివ్|खारिज|नहीं\s+है|नहीं\s+मिला|नेगेटिव)",
    re.I,
)
_FAMILY_RE = re.compile(
    r"\b(?:father|mother|parent|brother|sister|sibling|uncle|aunt|spouse|husband|wife|grandparent|"
    r"grandfather|grandmother|family\s+history|f/h|fhx)\b|"
    r"(?:తండ్రి|తల్లి|కుటుంబ\s+చరిత్ర|पिता|माता|भाई|बहन|परिवार\s+में)",
    re.I,
)
_HISTORICAL_RE = re.compile(
    r"\b(?:history\s+of|h/o|past\s+history|previous(?:ly)?|years?\s+ago|months?\s+ago|"
    r"old\s+case|childhood|cured\s+in\s+20\d{2}|in\s+20(?:1\d|2[0-4])\s+treated)\b|"
    r"(?:గతంలో|సంవత్సరాల\s+క్రితం|पहले|साल\s+पहले|पुराना\s+इतिहास)",
    re.I,
)
_INVESTIGATION_RE = re.compile(
    r"\b(?:test\s+for|order(?:ed)?\s+(?:test|lab|ns1|rt-?pcr|elisa|widal|smear)?\s*(?:for)?|"
    r"rule\s+out|r/o|screen(?:ing)?\s+for|send\s+sample\s+for|workup\s+for|awaiting\s+test)\b|"
    r"(?:పరీక్ష\s+చేయాలి|పరీక్షకు|जांच\s+के\s+लिए|टेस्ट\s+कराएं|टेस्ट\s+के\s+लिए)",
    re.I,
)
_SUSPECTED_RE = re.compile(
    r"\b(?:suspected|suspect|suspicion|possible|probable|provisional|query|likely|"
    r"differential|under\s+evaluation|pending\s+confirmation|pending\s+rt-?pcr)\b|"
    r"(?:\?\s*|అనుమానం|సందేహం|संदिग्ध|संभावित|आशंका)",
    re.I,
)
_CONFIRMED_EVIDENCE_RE = re.compile(
    r"\b(?:confirmed|rt-?pcr\s+positive|pcr\s+positive|elisa\s+positive|igm\s+positive|"
    r"ns1\s+positive|smear\s+positive|culture\s+positive|cbnaat\s+positive|detected\s+by|"
    r"niv\s+pune\s+positive|lab[-\s]confirmed)\b|"
    r"(?:నిర్ధారించబడింది|నిర్ధారణ|पुष्टि|कन्फर्म)",
    re.I,
)
_SEVERITY_RE = re.compile(r"\b(critical|severe|moderate|mild)\b", re.I)
_SYMPTOM_TOKENS = [
    ("fever", "Fever"), ("high fever", "High Fever"), ("జ్వరం", "Fever"), ("बुखार", "Fever"),
    ("headache", "Headache"), ("తలనొప్పి", "Headache"), ("सिरदर्द", "Headache"),
    ("cough", "Cough"), ("దగ్గు", "Cough"), ("खांसी", "Cough"),
    ("vomiting", "Vomiting"), ("వాంతులు", "Vomiting"), ("उल्टी", "Vomiting"),
    ("altered sensorium", "Altered Sensorium"), ("encephalitis", "Encephalitis"),
    ("disorientation", "Disorientation"), ("seizures", "Seizures"),
    ("respiratory distress", "Respiratory Distress"), ("shortness of breath", "Dyspnea"),
    ("myalgia", "Myalgia"), ("sore throat", "Sore Throat"), ("rash", "Rash"),
    ("arthralgia", "Arthralgia"), ("diarrhea", "Diarrhea"), ("loose stools", "Diarrhea"),
]
_CLAUSE_SPLIT_RE = re.compile(r"[.;\n]+|\s+\b(?:but|however|whereas|and)\b\s+", re.I)


def ensure_disease_catalog(db: Session) -> dict[str, SurveillanceDisease]:
    existing = {row.canonical_name.casefold(): row for row in db.query(SurveillanceDisease).all()}
    changed = False
    for entry in DEFAULT_SURVEILLANCE_DISEASES:
        key = entry["canonical_name"].casefold()
        if key not in existing:
            row = SurveillanceDisease(
                disease_code=entry["disease_code"],
                canonical_name=entry["canonical_name"],
                category=entry["category"],
                synonyms_json=json.dumps(entry["synonyms"], ensure_ascii=False),
                notifiable=entry["notifiable"],
                verification_rule_json=json.dumps(entry["verification_rule"]),
                reinfection_window_days=entry["reinfection_window_days"],
                alert_threshold_daily=entry["alert_threshold_daily"],
            )
            db.add(row)
            existing[key] = row
            changed = True
    if changed:
        db.flush()
    return existing


def _extract_explicit_severity(text: str) -> str | None:
    matches = _SEVERITY_RE.findall(text or "")
    if not matches:
        return None
    rank = {"mild": 1, "moderate": 2, "severe": 3, "critical": 4}
    best = max(matches, key=lambda item: rank.get(item.lower(), 0))
    return best.capitalize()


def _extract_symptoms(text: str) -> list[str]:
    low = (text or "").lower()
    seen: list[str] = []
    for needle, label in _SYMPTOM_TOKENS:
        if needle in low and label not in seen:
            seen.append(label)
    return seen


def _parse_optional_date(val: Any) -> date | None:
    if isinstance(val, date) and not isinstance(val, datetime):
        return val
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, str) and val.strip():
        try:
            return date.fromisoformat(val.strip()[:10])
        except ValueError:
            return None
    return None


def _match_disease_in_clause(clause: str, catalog: list[SurveillanceDisease]) -> SurveillanceDisease | None:
    low = clause.lower()
    best: tuple[int, SurveillanceDisease] | None = None
    for dis in catalog:
        syns = json.loads(dis.synonyms_json or "[]")
        candidates = [dis.canonical_name.lower(), dis.disease_code.lower(), *[str(s).lower() for s in syns]]
        for alias in sorted(set(candidates), key=len, reverse=True):
            if not alias:
                continue
            # ASCII aliases use word boundaries to prevent substring false positives ("tb" in "tablet")
            if alias.isascii():
                if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", low):
                    if best is None or len(alias) > best[0]:
                        best = (len(alias), dis)
                    break
            else:
                if alias in low:
                    if best is None or len(alias) > best[0]:
                        best = (len(alias), dis)
                    break
    return best[1] if best else None


def _classify_clause(clause: str, field_name: str, lab_findings_text: str) -> tuple[str | None, float]:
    """Classify a matched disease clause respecting clinical negation, family, history & test orders."""
    if _FAMILY_RE.search(clause):
        return None, 0.0  # Family history belongs to relatives, never the patient
    if _HISTORICAL_RE.search(clause):
        return "historical", 0.90
    if _NEGATION_RE.search(clause):
        return "ruled_out", 0.95
    if _INVESTIGATION_RE.search(clause):
        # "Test for dengue" is an investigation request, NOT a diagnosis unless separately diagnosed
        if not _CONFIRMED_EVIDENCE_RE.search(clause):
            return None, 0.0
    if _SUSPECTED_RE.search(clause):
        return "suspected", 0.82
    if field_name == "differential_diagnosis":
        return "suspected", 0.72
    if field_name == "preliminary_diagnosis":
        return ("confirmed" if _CONFIRMED_EVIDENCE_RE.search(lab_findings_text or "") else "suspected"), 0.84
    if field_name in {"final_diagnosis", "laboratory_findings"}:
        if _CONFIRMED_EVIDENCE_RE.search(clause) or _CONFIRMED_EVIDENCE_RE.search(lab_findings_text or ""):
            return "confirmed", 0.96
        if field_name == "final_diagnosis":
            # Clinician explicit final diagnosis (without uncertainty markers)
            return "confirmed", 0.90
        return "suspected", 0.78
    if _CONFIRMED_EVIDENCE_RE.search(clause):
        # Free-text positive mention alongside confirmed evidence keyword
        return ("confirmed" if _CONFIRMED_EVIDENCE_RE.search(lab_findings_text or "") else "probable"), 0.85
    # Unqualified mention in clinical description/chief complaint requires clinical verification
    return "suspected", 0.75


def extract_surveillance_signals(
    db: Session,
    clinical_payload: dict[str, Any],
    *,
    allow_gemini: bool = False,
    patient_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Extract structured disease surveillance signals from consultation reports, labs & prescriptions.
    Never sends patient identifiers to external AI providers and never lets AI independently confirm cases.
    """
    ensure_disease_catalog(db)
    catalog = db.query(SurveillanceDisease).all()

    lab_text = str(clinical_payload.get("laboratory_findings") or "")
    combined_all = " ".join(
        str(clinical_payload.get(k) or "")
        for k in (
            "final_diagnosis", "preliminary_diagnosis", "differential_diagnosis",
            "clinical_description", "chief_complaints", "clinical_observations",
            "prescribed_investigations", "laboratory_findings", "follow_up_recommendations",
        )
    )

    priority_fields = (
        ("final_diagnosis", 4),
        ("laboratory_findings", 4),
        ("preliminary_diagnosis", 3),
        ("clinical_description", 3),
        ("clinical_observations", 2),
        ("chief_complaints", 2),
        ("differential_diagnosis", 1),
        ("prescribed_investigations", 1),
    )

    # Track per-disease best classification using precedence:
    # ruled_out (explicit final/lab negation overrides earlier suspicion) > confirmed > probable > suspected > historical
    rank = {"historical": 1, "suspected": 2, "probable": 3, "confirmed": 4, "ruled_out": 5}
    signals_by_disease: dict[int, dict[str, Any]] = {}
    lab_clauses = _CLAUSE_SPLIT_RE.split(lab_text)

    for field_name, weight in priority_fields:
        raw_val = str(clinical_payload.get(field_name) or "").strip()
        if not raw_val:
            continue
        for clause in _CLAUSE_SPLIT_RE.split(raw_val):
            clause_clean = clause.strip()
            if not clause_clean:
                continue
            dis = _match_disease_in_clause(clause_clean, catalog)
            if not dis:
                continue
            rule = json.loads(dis.verification_rule_json or "{}")
            markers = [value for value in rule.get("lab_markers", []) if value not in {"positive", "detected"}]
            disease_lab = " ".join(
                evidence for evidence in lab_clauses
                if _match_disease_in_clause(evidence, [dis]) is not None
                and any(marker in evidence.lower() for marker in markers)
                and not _NEGATION_RE.search(evidence)
            )
            classification, base_conf = _classify_clause(clause_clean, field_name, disease_lab)
            if classification is None:
                continue

            # Rule-based confirmation guard: notifiable diseases requiring lab/explicit final diagnosis cannot confirm from notes alone
            has_final_or_lab = (
                field_name == "final_diagnosis"
                or bool(_CONFIRMED_EVIDENCE_RE.search(disease_lab))
                or (
                    bool(str(clinical_payload.get("final_diagnosis") or "").strip())
                    and _match_disease_in_clause(str(clinical_payload.get("final_diagnosis")), [dis]) is not None
                    and not _NEGATION_RE.search(str(clinical_payload.get("final_diagnosis")))
                    and not _SUSPECTED_RE.search(str(clinical_payload.get("final_diagnosis")))
                )
            )
            if classification == "confirmed" and rule.get("requires_lab_or_explicit_final") and not has_final_or_lab:
                classification = "probable"
                base_conf = min(base_conf, 0.80)

            existing = signals_by_disease.get(dis.id)
            if existing is None or rank[classification] > rank[existing["classification"]] or (
                rank[classification] == rank[existing["classification"]] and weight > existing["_weight"]
            ):
                signals_by_disease[dis.id] = {
                    "disease_id": dis.id,
                    "disease_code": dis.disease_code,
                    "disease_name": dis.canonical_name,
                    "classification": classification,
                    "confidence_score": round(base_conf, 3),
                    "requires_clinical_verification": classification in {"suspected", "probable"},
                    "source_field": field_name,
                    "source_text": clause_clean[:400],
                    "_weight": weight,
                }

    extraction_model = "deterministic-clinical-nlp-v1"
    used_gemini = False

    # Optional scrubbed Gemini augmentation only when deterministic NLP found no active disease
    # AND caller explicitly opted in AND budget permits; AI alone NEVER confirms a disease.
    if allow_gemini and not signals_by_disease and len(combined_all.strip()) >= 15:
        ai_candidates, model_used = _gemini_scrubbed_extract(combined_all, catalog, patient_context=patient_context)
        if model_used:
            extraction_model = model_used
            used_gemini = True
        for cand in ai_candidates:
            # Mandatory guardrail: AI extraction alone can NEVER classify a case as "confirmed"
            cls = cand.get("classification")
            if cls == "confirmed":
                cls = "suspected"
            if cls in {"suspected", "probable", "ruled_out", "historical"}:
                dis_id = cand["disease_id"]
                signals_by_disease[dis_id] = {
                    "disease_id": dis_id,
                    "disease_code": cand["disease_code"],
                    "disease_name": cand["disease_name"],
                    "classification": cls,
                    "confidence_score": min(0.80, float(cand.get("confidence_score") or 0.70)),
                    "requires_clinical_verification": True,
                    "source_field": "ai_assisted_scrubbed_clinical_text",
                    "source_text": cand.get("source_text", "")[:300],
                    "_weight": 1,
                }

    signals = [{k: v for k, v in item.items() if k != "_weight"} for item in signals_by_disease.values()]
    return {
        "signals": signals,
        "symptoms": _extract_symptoms(combined_all),
        "severity": _extract_explicit_severity(combined_all),
        "onset_date": _parse_optional_date(clinical_payload.get("disease_onset_date")),
        "diagnosis_date": _parse_optional_date(clinical_payload.get("diagnosis_date")),
        "confirmation_date": _parse_optional_date(clinical_payload.get("confirmation_date")),
        "clinical_outcome": str(clinical_payload.get("clinical_outcome") or "Under Treatment").strip() or "Under Treatment",
        "lab_evidence_summary": lab_text[:480] if lab_text.strip() else None,
        "extraction_model": extraction_model,
        "confidence_methodology": "clinical_field_precedence + negation_uncertainty_history_scope_rules",
        "used_gemini": used_gemini,
    }


def _scrub_pii_for_ai(text: str, patient_context: dict[str, Any] | None = None) -> str:
    """Strip names, exact addresses, PINs, phone numbers, emails, Aadhaar & VRITAN IDs before external AI dispatch."""
    cleaned = str(text or "")
    if patient_context:
        raw_name = str(patient_context.get("full_name") or "").strip()
        if len(raw_name) >= 3:
            cleaned = re.sub(re.escape(raw_name), "[PATIENT_NAME]", cleaned, flags=re.I)
            for part in re.split(r"[\s.,]+", raw_name):
                if len(part) >= 3:
                    cleaned = re.sub(rf"\b{re.escape(part)}\b", "[PATIENT_NAME]", cleaned, flags=re.I)
        raw_addr = str(patient_context.get("address") or "").strip()
        if len(raw_addr) >= 4:
            cleaned = re.sub(re.escape(raw_addr), "[ADDRESS]", cleaned, flags=re.I)
            for seg in re.split(r"[,;\n]+", raw_addr):
                seg = seg.strip()
                if len(seg) >= 4:
                    cleaned = re.sub(re.escape(seg), "[ADDRESS]", cleaned, flags=re.I)
        raw_pin = str(patient_context.get("pin_code") or "").strip()
        if len(raw_pin) >= 5 and raw_pin.isdigit():
            cleaned = re.sub(rf"\b{re.escape(raw_pin)}\b", "[PIN]", cleaned)
        raw_mob = str(patient_context.get("mobile") or "").strip()
        if len(raw_mob) >= 8:
            cleaned = cleaned.replace(raw_mob, "[PHONE]").replace(raw_mob[-10:], "[PHONE]")

    cleaned = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "[EMAIL]", cleaned)
    cleaned = re.sub(r"\b(?:\+91[-\s]?)?[6-9]\d{9}\b", "[PHONE]", cleaned)
    cleaned = re.sub(r"\b(?:H\.?\s*No\.?|House\s*No\.?|Flat\s*No\.?|Door\s*No\.?|Plot\s*No\.?|Street|Lane|Road)\s*[:#-]?\s*[A-Za-z0-9/\-]{1,20}\b", "[ADDRESS]", cleaned, flags=re.I)
    cleaned = re.sub(r"\b[1-9]\d{5}\b", "[PIN]", cleaned)
    cleaned = re.sub(r"\bVR-[A-Z0-9-]+\b", "[VRITAN_ID]", cleaned)
    cleaned = re.sub(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b", "[ID]", cleaned)
    return cleaned[:2500]


def _gemini_scrubbed_extract(
    clinical_text: str,
    catalog: list[SurveillanceDisease],
    patient_context: dict[str, Any] | None = None,
) -> tuple[list[dict], str | None]:
    """Call Gemini strictly with scrubbed clinical narrative when budget/config permits; never confirms."""
    from services.provider_budget import provider_block_reason, take_provider_request

    if provider_block_reason("gemini", document=False) is not None:
        return [], None
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or not take_provider_request("gemini", document=False):
        return [], None

    import requests

    model = os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite")
    scrubbed = _scrub_pii_for_ai(clinical_text, patient_context=patient_context)
    disease_names = ", ".join(d.canonical_name for d in catalog)
    prompt = (
        f"Extract disease signals from this de-identified clinical note against catalog [{disease_names}]. "
        "Return strict JSON array of {disease_name, classification(suspected|ruled_out|historical), confidence_score, source_text}. "
        "Never mark confirmed, never treat family history or bare lab test orders as patient cases.\n"
        f"Clinical note:\n{scrubbed}"
    )
    try:
        resp = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}",
            json={"contents": [{"parts": [{"text": prompt}]}]},
            timeout=(3, 8),
            allow_redirects=False,
        )
        if not resp.ok:
            return [], None
        txt = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
        m = re.search(r"\[.*\]", txt, re.S)
        if not m:
            return [], None
        parsed = json.loads(m.group(0))
        by_name = {d.canonical_name.lower(): d for d in catalog}
        out = []
        for item in parsed if isinstance(parsed, list) else []:
            dis = by_name.get(str(item.get("disease_name") or "").lower())
            if dis:
                out.append({
                    "disease_id": dis.id,
                    "disease_code": dis.disease_code,
                    "disease_name": dis.canonical_name,
                    "classification": item.get("classification", "suspected"),
                    "confidence_score": item.get("confidence_score", 0.7),
                    "source_text": str(item.get("source_text") or "")[:300],
                })
        return out, model
    except Exception:
        return [], None
