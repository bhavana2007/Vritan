"""Deterministic medicine extraction normalization & uncertainty gating.

Gemini may assist with upstream OCR extraction, but normalization into active
ingredients, exact strength, dosage form, route, and release mechanism here is
strictly deterministic and backed by database catalogue records.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any, Optional

from sqlalchemy import inspect
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from medicine_models import MedicineFormulation, MedicineIngredient, MedicineProduct
from models import MedicineMaster


RELEASE_MARKERS: tuple[tuple[str, str], ...] = (
    (r"\b(?:extended[\s\-]?release|xr|er)\b", "XR"),
    (r"\b(?:sustained[\s\-]?release|sr|retard)\b", "SR"),
    (r"\b(?:controlled[\s\-]?release|cr)\b", "CR"),
    (r"\b(?:modified[\s\-]?release|mr)\b", "MR"),
    (r"\b(?:long[\s\-]?acting|la)\b", "LA"),
    (r"\b(?:delayed[\s\-]?release|dr)\b", "DR"),
    (r"\b(?:enteric[\s\-]?coated|ec|gastro[\s\-]?resistant)\b", "EC"),
)

DOSAGE_FORM_PATTERNS: tuple[tuple[str, str, Optional[str]], ...] = (
    (r"\b(?:tab|tabs|tablet|tablets)\b", "Tablet", "Oral"),
    (r"\b(?:cap|caps|capsule|capsules)\b", "Capsule", "Oral"),
    (r"\b(?:syp|syrup)\b", "Syrup", "Oral"),
    (r"\b(?:susp|suspension)\b", "Suspension", "Oral"),
    (r"\b(?:infusion)\b", "Infusion", "IV"),
    (r"\b(?:inj|injection|vial|ampoule)\b", "Injection", None),
    (r"\b(?:drop|drops)\b", "Drops", None),
    (r"\b(?:cream)\b", "Cream", "Topical"),
    (r"\b(?:ointment|oint)\b", "Ointment", "Topical"),
    (r"\b(?:gel)\b", "Gel", "Topical"),
    (r"\b(?:inhaler|mdi|rotacap)\b", "Inhaler", "Inhalation"),
    (r"\b(?:spray)\b", "Spray", "Nasal"),
)

UNIT_ALIASES: dict[str, str] = {
    "mcg": "mcg",
    "ug": "mcg",
    "µg": "mcg",
    "μg": "mcg",
    "mg": "mg",
    "g": "g",
    "gm": "g",
    "ml": "ml",
    "iu": "IU",
    "iu/ml": "IU/ml",
    "%": "%",
}

FREQUENCY_PER_DAY: dict[str, int] = {
    "od": 1,
    "once daily": 1,
    "once a day": 1,
    "q24h": 1,
    "qhs": 1,
    "hs": 1,
    "1-0-0": 1,
    "0-0-1": 1,
    "0-1-0": 1,
    "bd": 2,
    "bid": 2,
    "twice daily": 2,
    "twice a day": 2,
    "q12h": 2,
    "1-0-1": 2,
    "tds": 3,
    "tid": 3,
    "thrice daily": 3,
    "three times daily": 3,
    "q8h": 3,
    "1-1-1": 3,
    "qid": 4,
    "four times daily": 4,
    "q6h": 4,
    "1-1-1-1": 4,
}

# Known Indian brand / formulation aliases -> deterministic salt & defaults.
# Only used for normalization when brand explicitly matches; prices and substitutes
# always come from verified catalogue / inventory tables.
KNOWN_BRAND_SIGNATURES: dict[str, dict[str, Any]] = {
    "dolo": {"ingredients": [("Paracetamol", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "dolo 650": {"ingredients": [("Paracetamol", 650.0, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "crocin": {"ingredients": [("Paracetamol", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "calpol": {"ingredients": [("Paracetamol", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "paracetamol": {"ingredients": [("Paracetamol", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "acetaminophen": {"ingredients": [("Paracetamol", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "augmentin": {"ingredients": [("Amoxicillin", 500.0, "mg"), ("Clavulanic Acid", 125.0, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "augmentin 625": {"ingredients": [("Amoxicillin", 500.0, "mg"), ("Clavulanic Acid", 125.0, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "augmentin 625 duo": {"ingredients": [("Amoxicillin", 500.0, "mg"), ("Clavulanic Acid", 125.0, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "clavam 625": {"ingredients": [("Amoxicillin", 500.0, "mg"), ("Clavulanic Acid", 125.0, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "amoxyclav 625": {"ingredients": [("Amoxicillin", 500.0, "mg"), ("Clavulanic Acid", 125.0, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "glycomet": {"ingredients": [("Metformin", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "glycomet sr": {"ingredients": [("Metformin", None, "mg")], "form": "Tablet", "route": "Oral", "release": "SR"},
    "metformin": {"ingredients": [("Metformin", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "amlong": {"ingredients": [("Amlodipine", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "amlodipine": {"ingredients": [("Amlodipine", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "lipitor": {"ingredients": [("Atorvastatin", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "atorva": {"ingredients": [("Atorvastatin", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "atorvastatin": {"ingredients": [("Atorvastatin", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "pan 40": {"ingredients": [("Pantoprazole", 40.0, "mg")], "form": "Tablet", "route": "Oral", "release": "EC"},
    "pan-40": {"ingredients": [("Pantoprazole", 40.0, "mg")], "form": "Tablet", "route": "Oral", "release": "EC"},
    "pantocid": {"ingredients": [("Pantoprazole", None, "mg")], "form": "Tablet", "route": "Oral", "release": "EC"},
    "pantoprazole": {"ingredients": [("Pantoprazole", None, "mg")], "form": "Tablet", "route": "Oral", "release": "EC"},
    "azithral": {"ingredients": [("Azithromycin", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "azee": {"ingredients": [("Azithromycin", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "azithromycin": {"ingredients": [("Azithromycin", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "okacet": {"ingredients": [("Cetirizine", 10.0, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "cetirizine": {"ingredients": [("Cetirizine", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "brufen": {"ingredients": [("Ibuprofen", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "ibuprofen": {"ingredients": [("Ibuprofen", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "ecosprin": {"ingredients": [("Aspirin", None, "mg")], "form": "Tablet", "route": "Oral", "release": "EC"},
    "aspirin": {"ingredients": [("Aspirin", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "warf": {"ingredients": [("Warfarin", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "warfarin": {"ingredients": [("Warfarin", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "lanoxin": {"ingredients": [("Digoxin", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "digoxin": {"ingredients": [("Digoxin", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "eltroxin": {"ingredients": [("Levothyroxine", None, "mcg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "thyronorm": {"ingredients": [("Levothyroxine", None, "mcg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "levothyroxine": {"ingredients": [("Levothyroxine", None, "mcg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "tegretol": {"ingredients": [("Carbamazepine", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "carbamazepine": {"ingredients": [("Carbamazepine", None, "mg")], "form": "Tablet", "route": "Oral", "release": "IR"},
    "lantus": {"ingredients": [("Insulin Glargine", 100.0, "IU/ml")], "form": "Injection", "route": "Subcutaneous", "release": "LA"},
    "insulin glargine": {"ingredients": [("Insulin Glargine", None, "IU/ml")], "form": "Injection", "route": "Subcutaneous", "release": "LA"},
    "liposomal amphotericin b": {"ingredients": [("Amphotericin B", None, "mg")], "form": "Injection", "route": "IV", "release": "IR", "formulation_modifier": "liposomal"},
    "ambisome": {"ingredients": [("Amphotericin B", 50.0, "mg")], "form": "Injection", "route": "IV", "release": "IR", "formulation_modifier": "liposomal"},
    "fungisome": {"ingredients": [("Amphotericin B", None, "mg")], "form": "Injection", "route": "IV", "release": "IR", "formulation_modifier": "liposomal"},
    "conventional amphotericin b": {"ingredients": [("Amphotericin B", None, "mg")], "form": "Injection", "route": "IV", "release": "IR", "formulation_modifier": "conventional_deoxycholate"},
    "amphotericin b deoxycholate": {"ingredients": [("Amphotericin B", None, "mg")], "form": "Injection", "route": "IV", "release": "IR", "formulation_modifier": "conventional_deoxycholate"},
    "fungizone": {"ingredients": [("Amphotericin B", 50.0, "mg")], "form": "Injection", "route": "IV", "release": "IR", "formulation_modifier": "conventional_deoxycholate"},
    "abelcet": {"ingredients": [("Amphotericin B", 100.0, "mg")], "form": "Injection", "route": "IV", "release": "IR", "formulation_modifier": "lipid_complex"},
    "amphotericin b": {"ingredients": [("Amphotericin B", None, "mg")], "form": "Injection", "route": "IV", "release": "IR"},
}


FORMULATION_MODIFIER_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\bliposomal\b", "liposomal"),
    (r"\blipid\s+complex\b", "lipid_complex"),
    (r"\bcolloidal\s+dispersion\b", "colloidal_dispersion"),
    (r"\bconventional\b", "conventional_deoxycholate"),
    (r"\bdeoxycholate\b", "conventional_deoxycholate"),
)


def detect_formulation_modifier(text: str) -> str:
    if not text:
        return ""
    for pattern, code in FORMULATION_MODIFIER_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            return code
    return ""


@dataclass
class NormalizedMedicineSpec:
    original_name: str
    canonical_name: str
    active_ingredients: list[dict[str, Any]]
    strength_display: str
    dosage_form: Optional[str]
    route: Optional[str]
    release_mechanism: str
    prescribed_quantity: Optional[int]
    frequency: str = ""
    duration: str = ""
    instructions: str = ""
    uncertain: bool = False
    uncertainty_reasons: list[str] = field(default_factory=list)
    formulation_key: Optional[str] = None
    formulation_modifier: str = ""


def _clean_space(val: str | None) -> str:
    return re.sub(r"\s+", " ", str(val or "").strip())


def _format_num(val: float) -> str:
    return str(int(val)) if float(val).is_integer() else f"{val:g}"


def parse_strength_tokens(text: str) -> list[tuple[float, str]]:
    """Extract numeric strength+unit pairs from text, e.g. '500mg + 125mg' or '650 mg'."""
    if not text:
        return []
    pattern = re.compile(r"(\d+(?:\.\d+)?)\s*(iu/ml|mcg|µg|μg|ug|mg|gm|g|ml|iu|%)\b", re.IGNORECASE)
    matches = []
    for num_str, unit_raw in pattern.findall(text):
        unit = UNIT_ALIASES.get(unit_raw.lower(), unit_raw)
        matches.append((float(num_str), unit))
    return matches


def detect_release_mechanism(text: str, default: str = "IR") -> str:
    if not text:
        return default
    for pattern, code in RELEASE_MARKERS:
        if re.search(pattern, text, re.IGNORECASE):
            return code
    return default


def detect_dosage_form_and_route(text: str) -> tuple[Optional[str], Optional[str]]:
    if not text:
        return None, None
    for pattern, form, route in DOSAGE_FORM_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            return form, route
    return None, None


def compute_prescribed_quantity(
    explicit_qty: Any,
    frequency: str | None,
    duration: str | None,
    dosage_form: str | None,
) -> Optional[int]:
    """Compute discrete unit quantity only when unambiguous."""
    if explicit_qty is not None:
        try:
            q = int(explicit_qty)
            if q > 0:
                return q
        except (TypeError, ValueError):
            pass

    if dosage_form and dosage_form.lower() not in {"tablet", "capsule", "rotacap"}:
        return None

    freq_clean = _clean_space(frequency).lower()
    per_day = FREQUENCY_PER_DAY.get(freq_clean)
    if not per_day:
        return None

    dur_clean = _clean_space(duration).lower()
    m = re.search(r"\b(\d+)\s*(day|days|week|weeks|month|months)\b", dur_clean)
    if not m:
        return None
    count = int(m.group(1))
    unit = m.group(2)
    days = count if "day" in unit else count * 7 if "week" in unit else count * 30
    total = per_day * days
    return total if 0 < total <= 10000 else None


def build_formulation_key(
    ingredients: list[dict[str, Any]],
    dosage_form: str,
    route: str,
    release_mechanism: str,
    formulation_modifier: str = "",
) -> str:
    formatted_parts: list[str] = []
    for ing in ingredients:
        if not ing.get("name") or ing.get("strength_value") is None or not ing.get("strength_unit"):
            continue
        try:
            num_val = float(ing["strength_value"])
        except (TypeError, ValueError):
            continue
        formatted_parts.append(
            f"{_clean_space(ing['name']).lower()}:{_format_num(num_val)}{_clean_space(ing['strength_unit']).lower()}"
        )
    parts = sorted(formatted_parts)
    ing_part = "+".join(parts)
    base = f"{ing_part}|{(dosage_form or '').strip().lower()}|{(route or '').strip().lower()}|{(release_mechanism or 'IR').strip().upper()}"
    mod = (formulation_modifier or "").strip().lower()
    return f"{base}|{mod}" if mod else base


def _normalize_route_display(raw_route: str | None) -> Optional[str]:
    val = _clean_space(raw_route)
    if not val:
        return None
    upper = val.upper()
    if upper in {"IV", "IM", "SC", "PO", "SL", "PR", "ID"}:
        return upper
    if upper in {"INTRAVENOUS", "INTRAVENOUSLY"}:
        return "IV"
    if upper in {"INTRAMUSCULAR", "INTRAMUSCULARLY"}:
        return "IM"
    return val.title()


def normalize_medicine_item(
    db: Session,
    item: dict[str, Any],
    *,
    record_requires_review: bool = False,
    record_confirmed: bool = True,
) -> NormalizedMedicineSpec:
    """Normalize a prescribed medicine dictionary into canonical deterministic fields."""
    raw_name = _clean_space(item.get("medicine_name") or item.get("name") or "")
    raw_dosage = _clean_space(item.get("strength") or item.get("dosage") or "")
    raw_unit = _clean_space(item.get("unit") or "")
    combined_strength_text = f"{raw_dosage} {raw_unit}".strip()
    raw_form = _clean_space(item.get("dosage_form") or "")
    raw_route = _clean_space(item.get("route") or "")
    raw_release = _clean_space(item.get("release_mechanism") or "")
    raw_formulation = _clean_space(item.get("formulation") or "")
    raw_freq = _clean_space(item.get("frequency") or "")
    raw_dur = _clean_space(item.get("duration") or "")
    raw_inst = _clean_space(item.get("special_instruction") or item.get("instructions") or item.get("food_instruction") or item.get("food_instructions") or "")

    uncertainty_reasons: list[str] = []
    if not raw_name:
        uncertainty_reasons.append("Medicine name is missing.")
    if record_requires_review and not record_confirmed:
        uncertainty_reasons.append("Prescription extraction requires patient/clinician confirmation.")
    if (item.get("requires_manual_review") or item.get("unverified")) and not record_confirmed:
        uncertainty_reasons.append("Medicine extraction confidence is uncertain and requires confirmation.")

    combined_text = " ".join(part for part in (raw_name, combined_strength_text, raw_form, raw_formulation, raw_inst) if part)

    # Detect form & explicit route from fields or unambiguous descriptors
    detected_form, detected_route = detect_dosage_form_and_route(combined_text)
    if not raw_route and not detected_route:
        explicit_route_m = re.search(
            r"\b(IV|IM|SC|PO|SL|Intravenous|Intramuscular|Subcutaneous|Intrathecal|Oral|Topical|Inhalation|Nasal|Ophthalmic|Otic)\b",
            combined_text,
            re.IGNORECASE,
        )
        if explicit_route_m:
            detected_route = explicit_route_m.group(1)
    dosage_form = raw_form.title() if raw_form else detected_form
    route = _normalize_route_display(raw_route) if raw_route else _normalize_route_display(detected_route)
    formulation_modifier = detect_formulation_modifier(combined_text)

    # Strip prefix words like Tab, Cap, Syp for brand lookup
    cleaned_lookup = re.sub(
        r"^(?:tab|tabs|tablet|tablets|cap|caps|capsule|capsules|syp|syrup|inj|injection)\.?\s+",
        "",
        raw_name,
        flags=re.IGNORECASE,
    ).strip()

    # Check DB MedicineProduct first for exact brand or generic match (only if migrated table exists)
    db_product = None
    has_products_table = False
    has_master_table = False
    try:
        schema_insp = inspect(db.connection())
        has_products_table = schema_insp.has_table(MedicineProduct.__tablename__)
        has_master_table = schema_insp.has_table(MedicineMaster.__tablename__)
    except SQLAlchemyError:
        has_products_table = False
        has_master_table = False

    if cleaned_lookup and has_products_table:
        try:
            db_product = (
                db.query(MedicineProduct)
                .filter(
                    MedicineProduct.is_active.is_(True),
                    (MedicineProduct.brand_name.ilike(cleaned_lookup))
                    | (MedicineProduct.generic_name.ilike(cleaned_lookup)),
                )
                .first()
            )
            if not db_product:
                # Try stripping trailing strength like "Dolo 650" -> "Dolo 650" or "Dolo"
                no_unit = re.sub(r"\s+\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml|iu)\b.*$", "", cleaned_lookup, flags=re.IGNORECASE).strip()
                if no_unit and no_unit != cleaned_lookup:
                    db_product = (
                        db.query(MedicineProduct)
                        .filter(
                            MedicineProduct.is_active.is_(True),
                            (MedicineProduct.brand_name.ilike(cleaned_lookup))
                            | (MedicineProduct.brand_name.ilike(f"{no_unit}%"))
                            | (MedicineProduct.generic_name.ilike(no_unit)),
                        )
                        .first()
                    )
        except SQLAlchemyError:
            db_product = None

    # Check known brand table
    lookup_lower = cleaned_lookup.lower()
    lookup_base = re.sub(r"\s+(?:sr|xr|er|cr|mr|ec|dr|la|tablet|tab|capsule|cap)\b", "", lookup_lower).strip()
    lookup_no_strength = re.sub(r"\s+\d+(?:\.\d+)?(?:\s*(?:mg|mcg|g|ml|iu))?$", "", lookup_base).strip()

    sig = (
        KNOWN_BRAND_SIGNATURES.get(lookup_lower)
        or KNOWN_BRAND_SIGNATURES.get(lookup_base)
        or KNOWN_BRAND_SIGNATURES.get(lookup_no_strength)
    )

    # Check MedicineMaster for generic fallback
    master = None
    if not sig and not db_product and cleaned_lookup and has_master_table:
        try:
            master = (
                db.query(MedicineMaster)
                .filter(
                    (MedicineMaster.name.ilike(cleaned_lookup))
                    | (MedicineMaster.brand_name.ilike(f"%{cleaned_lookup}%"))
                    | (MedicineMaster.generic_name.ilike(cleaned_lookup))
                )
                .first()
            )
        except SQLAlchemyError:
            master = None

    # Determine release mechanism (NEVER downgrade SR/XR/EC to IR)
    explicit_rel = raw_release.upper() if raw_release else None
    detected_rel = detect_release_mechanism(combined_text, default="")
    if explicit_rel:
        release_mechanism = explicit_rel
    elif detected_rel:
        release_mechanism = detected_rel
    elif sig and sig.get("release"):
        release_mechanism = sig["release"]
    elif db_product and db_product.release_mechanism:
        release_mechanism = db_product.release_mechanism
    else:
        release_mechanism = "IR"

    if not dosage_form:
        if sig and sig.get("form"):
            dosage_form = sig["form"]
        elif db_product:
            dosage_form = db_product.dosage_form
        elif master and master.dosage_form:
            dosage_form = master.dosage_form
        elif formulation_modifier in ("liposomal", "lipid_complex", "colloidal_dispersion", "conventional_deoxycholate"):
            dosage_form = "Injection"
        else:
            dosage_form = "Tablet" if raw_route.lower() == "oral" else None

    if not route:
        if sig and sig.get("route"):
            route = _normalize_route_display(sig["route"])
        elif db_product:
            route = _normalize_route_display(db_product.route)
        elif master and master.route:
            route = _normalize_route_display(master.route)
        elif dosage_form in ("Tablet", "Capsule", "Syrup", "Suspension"):
            route = "Oral"

    if sig and sig.get("formulation_modifier") and not formulation_modifier:
        formulation_modifier = sig["formulation_modifier"]

    # Parse strengths
    strength_tokens = parse_strength_tokens(combined_strength_text) or parse_strength_tokens(raw_name)

    # Resolve active ingredients & strengths
    active_ingredients: list[dict[str, Any]] = []
    explicit_ingredients = item.get("active_ingredients")
    if isinstance(explicit_ingredients, list) and explicit_ingredients and not sig and not db_product:
        for idx, ing_entry in enumerate(explicit_ingredients):
            if isinstance(ing_entry, dict):
                ing_n = _clean_space(str(ing_entry.get("name") or ""))
                val = ing_entry.get("strength_value")
                unit = ing_entry.get("strength_unit")
                if val is None and idx < len(strength_tokens):
                    val, unit = strength_tokens[idx]
                if ing_n:
                    active_ingredients.append({"name": ing_n, "strength_value": val, "strength_unit": unit})
            else:
                val, unit = strength_tokens[idx] if idx < len(strength_tokens) else (None, None)
                ing_n = _clean_space(str(ing_entry))
                if ing_n:
                    active_ingredients.append({"name": ing_n, "strength_value": val, "strength_unit": unit})
    elif sig:
        ing_defs = sig["ingredients"]
        if len(ing_defs) == 1:
            ing_name, default_val, default_unit = ing_defs[0]
            if strength_tokens:
                val, unit = strength_tokens[0]
            elif default_val is not None:
                val, unit = default_val, default_unit
            else:
                val, unit = None, default_unit
            active_ingredients.append({"name": ing_name, "strength_value": val, "strength_unit": unit})
        else:
            # Combination product (e.g. Amoxicillin + Clavulanic Acid)
            if len(strength_tokens) == len(ing_defs):
                for (ing_name, _, _), (val, unit) in zip(ing_defs, strength_tokens):
                    active_ingredients.append({"name": ing_name, "strength_value": val, "strength_unit": unit})
            elif len(strength_tokens) == 1 and all(d[1] is not None for d in ing_defs):
                # Combined total like "625 mg" for Augmentin 625 (500 + 125)
                total_sig = sum(d[1] for d in ing_defs)
                if abs(strength_tokens[0][0] - total_sig) < 0.01:
                    for ing_name, def_val, def_unit in ing_defs:
                        active_ingredients.append({"name": ing_name, "strength_value": def_val, "strength_unit": def_unit})
                else:
                    for ing_name, _, def_unit in ing_defs:
                        active_ingredients.append({"name": ing_name, "strength_value": None, "strength_unit": def_unit})
            else:
                for ing_name, def_val, def_unit in ing_defs:
                    active_ingredients.append({"name": ing_name, "strength_value": def_val, "strength_unit": def_unit})
    elif db_product and db_product.formulation:
        active_ingredients = list(db_product.formulation.active_ingredients or [])
    else:
        # Fallback: split '+' in name if combination generic written explicitly
        base_name = re.sub(r"\s+\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml|iu|%)\b.*$", "", cleaned_lookup, flags=re.IGNORECASE).strip()
        if "+" in base_name:
            parts = [_clean_space(p) for p in base_name.split("+") if _clean_space(p)]
            for idx, part in enumerate(parts):
                val, unit = strength_tokens[idx] if idx < len(strength_tokens) else (None, None)
                active_ingredients.append({"name": part.title(), "strength_value": val, "strength_unit": unit})
        elif base_name:
            val, unit = strength_tokens[0] if strength_tokens else (None, None)
            canon = master.generic_name if (master and master.generic_name) else base_name.title()
            active_ingredients.append({"name": canon, "strength_value": val, "strength_unit": unit})

    # Validate completeness of active ingredients & strengths
    if not active_ingredients:
        uncertainty_reasons.append("Active ingredient could not be identified.")
    elif any(ing.get("strength_value") is None or not ing.get("strength_unit") for ing in active_ingredients):
        uncertainty_reasons.append("Exact strength is missing or ambiguous.")
    if not dosage_form:
        uncertainty_reasons.append("Dosage form could not be verified.")
    if not route:
        uncertainty_reasons.append("Administration route is missing or requires confirmation.")

    # Plain Amphotericin B without formulation qualifier is unsafe to match automatically
    if any("amphotericin" in str(ing.get("name") or "").lower() for ing in active_ingredients) and not formulation_modifier:
        uncertainty_reasons.append(
            "Amphotericin B formulation (Liposomal vs Lipid Complex vs Conventional Deoxycholate) is unspecified — specialist confirmation required."
        )

    strength_display = " + ".join(
        f"{_format_num(float(ing['strength_value']))} {ing['strength_unit']}"
        for ing in active_ingredients
        if ing.get("strength_value") is not None and ing.get("strength_unit")
    ) or combined_strength_text

    base_canonical = " + ".join(ing["name"] for ing in active_ingredients if ing.get("name")) or raw_name
    if formulation_modifier == "liposomal" and "liposomal" not in base_canonical.lower():
        canonical_name = f"Liposomal {base_canonical}"
    elif formulation_modifier == "conventional_deoxycholate" and "conventional" not in base_canonical.lower():
        canonical_name = f"Conventional {base_canonical} (Deoxycholate)"
    elif formulation_modifier == "lipid_complex" and "lipid complex" not in base_canonical.lower():
        canonical_name = f"{base_canonical} Lipid Complex"
    else:
        canonical_name = base_canonical

    prescribed_quantity = compute_prescribed_quantity(
        item.get("quantity") if item.get("quantity") is not None else item.get("prescribed_quantity"),
        raw_freq,
        raw_dur,
        dosage_form,
    )

    formulation_key = None
    if not uncertainty_reasons and dosage_form and route:
        formulation_key = build_formulation_key(
            active_ingredients,
            dosage_form,
            route,
            release_mechanism,
            formulation_modifier=formulation_modifier,
        )

    return NormalizedMedicineSpec(
        original_name=raw_name,
        canonical_name=canonical_name,
        active_ingredients=active_ingredients,
        strength_display=strength_display,
        dosage_form=dosage_form,
        route=route,
        release_mechanism=release_mechanism,
        prescribed_quantity=prescribed_quantity,
        frequency=raw_freq,
        duration=raw_dur,
        instructions=raw_inst,
        uncertain=bool(uncertainty_reasons),
        uncertainty_reasons=uncertainty_reasons,
        formulation_key=formulation_key,
        formulation_modifier=formulation_modifier,
    )
