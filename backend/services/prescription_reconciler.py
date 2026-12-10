"""Source-evidence reconciliation, date parsing, and treatment group structuring for prescriptions."""

from __future__ import annotations

from datetime import date, datetime, timezone
import re
from typing import Any, Optional

from services.medicine_extractor import MedicineExtractor


FORMULATION_MODIFIER_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\bliposomal\b", "liposomal"),
    (r"\blipid\s+complex\b", "lipid_complex"),
    (r"\bcolloidal\s+dispersion\b", "colloidal_dispersion"),
    (r"\bconventional\b", "conventional_deoxycholate"),
    (r"\bdeoxycholate\b", "conventional_deoxycholate"),
    (r"\b(?:extended[\s\-]?release|xr|er)\b", "xr"),
    (r"\b(?:sustained[\s\-]?release|sr|retard)\b", "sr"),
    (r"\b(?:controlled[\s\-]?release|cr)\b", "cr"),
    (r"\b(?:modified[\s\-]?release|mr)\b", "mr"),
    (r"\b(?:enteric[\s\-]?coated|ec|gastro[\s\-]?resistant)\b", "ec"),
    (r"\b(?:delayed[\s\-]?release|dr)\b", "dr"),
    (r"\b(?:long[\s\-]?acting|la)\b", "la"),
)

DATE_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6,
    "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}


def _clean(val: Any) -> str:
    return re.sub(r"\s+", " ", str(val or "").strip())


def extract_formulation_modifier(text: str) -> str:
    """Return canonical formulation modifier key (e.g. 'liposomal', 'conventional_deoxycholate', 'sr', '')."""
    t = _clean(text).lower()
    if not t:
        return ""
    mods: list[str] = []
    for pattern, key in FORMULATION_MODIFIER_PATTERNS:
        if re.search(pattern, t, re.IGNORECASE) and key not in mods:
            mods.append(key)
    return "+".join(mods)


def extract_base_drug_key(name: str, formulation: str = "") -> tuple[str, str]:
    """Return (base_drug_lower, formulation_modifier) so distinct formulations never collide."""
    raw = _clean(name)
    mod = extract_formulation_modifier(f"{raw} {formulation}")
    stripped = re.sub(
        r"^(?:tab|tabs|tablet|tablets|cap|caps|capsule|capsules|syp|syrup|inj|injection|infusion|drop|drops)\.?\s+",
        "",
        raw,
        flags=re.IGNORECASE,
    )
    stripped = re.sub(
        r"\b(?:liposomal|lipid\s+complex|colloidal\s+dispersion|conventional|deoxycholate|extended[\s\-]?release|sustained[\s\-]?release|controlled[\s\-]?release|modified[\s\-]?release|enteric[\s\-]?coated|delayed[\s\-]?release|long[\s\-]?acting|xr|er|sr|cr|mr|ec|dr|la)\b",
        "",
        stripped,
        flags=re.IGNORECASE,
    )
    stripped = re.sub(
        r"\s+\d+(?:\.\d+)?\s*(?:mg/kg|iu/ml|mg|gm|g|ml|mcg|µg|μg|iu|%)\b.*$",
        "",
        stripped,
        flags=re.IGNORECASE,
    )
    stripped = re.sub(r"\s+", " ", stripped).strip(" .,-:;()[]").lower()
    return stripped, mod


def is_malformed_medicine_candidate(name: str) -> bool:
    """Reject obvious OCR fragments, connectors, dates, and non-pharmaceutical noise."""
    cleaned = _clean(name)
    if not cleaned or len(cleaned) < 3:
        return True
    lowered = cleaned.lower()
    if re.search(r"\b(?:or|and)\b", lowered):
        return True
    if re.search(r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b", lowered):
        return True
    alpha = sum(1 for c in cleaned if c.isalpha())
    if alpha < 3 or alpha < len(cleaned.replace(" ", "")) * 0.45:
        return True
    if lowered in MedicineExtractor.NON_MEDICINE_TERMS or lowered in MedicineExtractor.BODY_PARTS or lowered in MedicineExtractor.EXAMINATION_TERMS:
        return True
    if re.fullmatch(r"(?:liposomal|conventional|lipid\s+complex|deoxycholate|injection|tablet|capsule|syrup|oral|iv|im|mg|ml|mcg)", lowered):
        return True
    return False


def _parse_single_date_token(raw: str) -> tuple[Optional[date], bool]:
    """Parse a date string safely. Returns (parsed_date, is_ambiguous)."""
    s = _clean(raw)
    if not s:
        return None, False

    # ISO YYYY-MM-DD
    m_iso = re.fullmatch(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
    if m_iso:
        y, mo, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        try:
            return date(y, mo, d), False
        except ValueError:
            return None, True

    # DD/MM/YYYY or DD-MM-YYYY or DD.MM.YYYY (Indian convention default; flag if invalid)
    m_dmy = re.fullmatch(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})", s)
    if m_dmy:
        a, b, y = int(m_dmy.group(1)), int(m_dmy.group(2)), int(m_dmy.group(3))
        if y < 100:
            y += 2000 if y < 50 else 1900
        # If a > 12, definitely DD/MM/YYYY
        if a > 12 and 1 <= b <= 12:
            try:
                return date(y, b, a), False
            except ValueError:
                return None, True
        # If b > 12, definitely MM/DD/YYYY
        if b > 12 and 1 <= a <= 12:
            try:
                return date(y, a, b), False
            except ValueError:
                return None, True
        # Both <= 12: use DD/MM/YYYY when a <= 31 and b <= 12, mark non-ISO ambiguous if a != b?
        # Keep DD/MM/YYYY parsed cleanly in India, unless year out of range
        if 1 <= a <= 31 and 1 <= b <= 12:
            try:
                return date(y, b, a), False
            except ValueError:
                return None, True
        return None, True

    # DD Mon YYYY or Mon DD, YYYY
    m_txt = re.fullmatch(r"(\d{1,2})\s+([A-Za-z]{3,9})[,\s]+(\d{2,4})", s)
    if m_txt:
        d = int(m_txt.group(1))
        mo = DATE_MONTHS.get(m_txt.group(2).lower())
        y = int(m_txt.group(3))
        if y < 100:
            y += 2000 if y < 50 else 1900
        if mo:
            try:
                return date(y, mo, d), False
            except ValueError:
                return None, True

    m_txt2 = re.fullmatch(r"([A-Za-z]{3,9})\s+(\d{1,2})[,\s]+(\d{2,4})", s)
    if m_txt2:
        mo = DATE_MONTHS.get(m_txt2.group(1).lower())
        d = int(m_txt2.group(2))
        y = int(m_txt2.group(3))
        if y < 100:
            y += 2000 if y < 50 else 1900
        if mo:
            try:
                return date(y, mo, d), False
            except ValueError:
                return None, True

    return None, True


def _extract_date_candidates_from_text(text: str) -> list[tuple[str, str]]:
    """Return list of (label_context, raw_date_string) from OCR/vision lines, excluding DOB/follow-up."""
    if not text:
        return []
    candidates: list[tuple[str, str]] = []
    date_token = r"(\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}[,\s]+\d{2,4}|[A-Za-z]{3,9}\s+\d{1,2}[,\s]+\d{2,4})"
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        low = line.lower()
        if any(skip in low for skip in ("dob", "date of birth", "birth", "follow up", "follow-up", "next visit", "expiry", "exp:")):
            continue
        ctx = "consultation" if "consult" in low else ("issue" if any(k in low for k in ("date", "issued", "prescribed", "rx")) else "unlabeled")
        for m in re.finditer(date_token, line):
            candidates.append((ctx, m.group(1).strip()))
    return candidates


def reconcile_prescription_dates(
    extracted_data: dict[str, Any],
    *,
    ocr_text: str = "",
    vision_text: str = "",
) -> dict[str, Any]:
    """
    Separate prescription issue date and consultation date without EVER using upload date.
    Marks unparseable, missing, conflicting, or future dates as requires_review.
    """
    gemini_raw = _clean(
        extracted_data.get("prescription_date")
        or extracted_data.get("prescription_issue_date")
        or extracted_data.get("date")
        or ""
    )
    consult_raw = _clean(extracted_data.get("consultation_date") or "")

    ocr_candidates = _extract_date_candidates_from_text(ocr_text)
    vision_candidates = _extract_date_candidates_from_text(vision_text)

    parsed_sources: list[tuple[str, date, str]] = []
    if gemini_raw:
        g_date, g_ambig = _parse_single_date_token(gemini_raw)
        if g_date and not g_ambig:
            parsed_sources.append(("gemini", g_date, gemini_raw))
    for ctx, raw in ocr_candidates:
        if ctx in ("issue", "unlabeled"):
            d, ambig = _parse_single_date_token(raw)
            if d and not ambig:
                parsed_sources.append(("ocr", d, raw))
                break
    for ctx, raw in vision_candidates:
        if ctx in ("issue", "unlabeled"):
            d, ambig = _parse_single_date_token(raw)
            if d and not ambig:
                parsed_sources.append(("vision", d, raw))
                break

    today = datetime.now(timezone.utc).date()
    unique_dates = {d for _, d, _ in parsed_sources}
    issue_date: Optional[date] = None
    date_status = "missing"
    date_confidence = 0.0
    date_reason = "Prescription date was not found in the document."
    raw_display = gemini_raw or (ocr_candidates[0][1] if ocr_candidates else None) or (vision_candidates[0][1] if vision_candidates else None)

    if len(unique_dates) > 1:
        date_status = "requires_review"
        date_confidence = 30.0
        date_reason = "Conflicting prescription dates detected across sources."
    elif len(unique_dates) == 1:
        candidate = next(iter(unique_dates))
        if candidate > today or candidate.year < 1950:
            date_status = "requires_review"
            date_confidence = 25.0
            date_reason = "Extracted prescription date is implausible or in the future and requires review."
        else:
            issue_date = candidate
            sources_agree = len({src for src, _, _ in parsed_sources}) >= 2
            gem_date_conf = extracted_data.get("field_confidence", {}).get("prescription_date") if isinstance(extracted_data.get("field_confidence"), dict) else None
            if sources_agree:
                date_status = "extracted"
                date_confidence = 92.0
                date_reason = "Prescription issue date corroborated across sources."
            elif gem_date_conf is not None and float(gem_date_conf) < 60:
                date_status = "requires_review"
                date_confidence = float(gem_date_conf)
                date_reason = "Handwritten prescription date has low legibility and requires review."
            else:
                date_status = "extracted"
                date_confidence = 75.0
                date_reason = "Prescription issue date extracted from single source; verify against original."
    elif raw_display:
        date_status = "requires_review"
        date_confidence = 20.0
        date_reason = "Prescription date text could not be unambiguously parsed."

    consult_date: Optional[date] = None
    if consult_raw:
        cd, c_ambig = _parse_single_date_token(consult_raw)
        if cd and not c_ambig and cd <= today:
            consult_date = cd
    else:
        for ctx, raw in ocr_candidates + vision_candidates:
            if ctx == "consultation":
                cd, c_ambig = _parse_single_date_token(raw)
                if cd and not c_ambig and cd <= today:
                    consult_date = cd
                    break

    return {
        "prescription_issue_date": issue_date.isoformat() if issue_date else None,
        "prescription_date_raw": raw_display or None,
        "prescription_date_status": date_status,
        "prescription_date_confidence": date_confidence,
        "prescription_date_reason": date_reason,
        "consultation_date": consult_date.isoformat() if consult_date else None,
    }


def _normalize_candidate_dict(raw: dict[str, Any], default_source: str) -> Optional[dict[str, Any]]:
    name = _clean(raw.get("name") or raw.get("medicine_name") or "")
    if is_malformed_medicine_candidate(name):
        return None
    strength = _clean(raw.get("strength") or "")
    dosage = _clean(raw.get("dosage") or "")
    # Keep strength and dosage separate; if only dosage has a numeric strength, mirror to strength without overwriting distinct dose info
    if not strength and dosage and re.search(r"\d", dosage):
        strength = dosage
    formulation = _clean(raw.get("formulation") or raw.get("release_mechanism") or "")
    if not formulation:
        formulation = MedicineExtractor._extract_formulation(name)
    dosage_form = _clean(raw.get("dosage_form") or "")
    route = _clean(raw.get("route") or "")
    frequency = _clean(raw.get("frequency") or "")
    duration = _clean(raw.get("duration") or "")
    instructions = _clean(raw.get("instructions") or raw.get("food_instructions") or raw.get("special_instruction") or "")
    rel = _clean(raw.get("relationship_type") or "required").lower()
    if rel not in {"required", "alternative_option", "conditional", "optional", "uncertain"}:
        rel = "required"
    gid = _clean(raw.get("treatment_group_id") or "") or None
    active_ingredients = raw.get("active_ingredients")
    if isinstance(active_ingredients, list):
        active_ingredients = [_clean(x) for x in active_ingredients if _clean(x)]
    else:
        active_ingredients = []

    return {
        "name": name,
        "active_ingredient": _clean(raw.get("active_ingredient") or (active_ingredients[0] if active_ingredients else "")),
        "active_ingredients": active_ingredients,
        "strength": strength or None,
        "dosage": dosage or None,
        "frequency": frequency or None,
        "route": route or None,
        "duration": duration or None,
        "dosage_form": dosage_form or None,
        "formulation": formulation or None,
        "release_mechanism": _clean(raw.get("release_mechanism") or "") or None,
        "food_instructions": _clean(raw.get("food_instructions") or "") or None,
        "instructions": instructions or None,
        "relationship_type": rel,
        "treatment_group_id": gid,
        "condition_trigger": _clean(raw.get("condition_trigger") or "") or None,
        "source_text": _clean(raw.get("source_text") or ""),
        "source": raw.get("source") or default_source,
        "field_confidence": raw.get("field_confidence") if isinstance(raw.get("field_confidence"), dict) else {},
    }


def _find_matching_source_line(med_name: str, text: str) -> str:
    if not text or not med_name:
        return ""
    base, mod = extract_base_drug_key(med_name)
    for line in text.splitlines():
        low = line.lower()
        if base and base in low:
            if not mod or any(token in low for token in mod.split("+")[0].split("_")):
                return line.strip()
    return ""


def reconcile_medicines_with_evidence(
    *,
    gemini_medicines: list[dict[str, Any]],
    ocr_medicines: list[dict[str, Any]],
    vision_medicines: list[dict[str, Any]] | None = None,
    ocr_text: str = "",
    vision_text: str = "",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Reconcile medicines across Gemini and OCR using source evidence.
    - Deduplicates corroborated items (same base drug + formulation modifier).
    - Removes redundant generic substrings when a specific formulation from the same line exists
      (e.g. drops plain 'Amphotericin B' when 'Liposomal Amphotericin B' or 'Conventional Amphotericin B'
       already covers that line, while NEVER merging Liposomal and Conventional into one).
    - Preserves cross-source conflicts (e.g. differing strength) instead of guessing.
    - Builds structured treatment_groups for OR / conditional / optional / required items.
    """
    raw_candidates: list[dict[str, Any]] = []
    for item in (gemini_medicines or []):
        if isinstance(item, dict):
            norm = _normalize_candidate_dict(item, "gemini")
            if norm:
                raw_candidates.append(norm)
    for item in (ocr_medicines or []):
        if isinstance(item, dict):
            norm = _normalize_candidate_dict(item, "ocr_regex")
            if norm:
                raw_candidates.append(norm)
    for item in (vision_medicines or []):
        if isinstance(item, dict):
            norm = _normalize_candidate_dict(item, "vision_regex")
            if norm:
                raw_candidates.append(norm)

    # Identify specific (base_drug, non_empty_mod) entries vs unqualified Gemini entries so an
    # unqualified partial OCR match on the SAME line isn't duplicated, while distinct IR + SR lines stay intact.
    specific_bases_by_source_line: set[tuple[str, str]] = set()
    specific_bases_overall: set[str] = set()
    unqualified_gemini_bases: set[str] = set()
    for c in raw_candidates:
        base, mod = extract_base_drug_key(c["name"], c.get("formulation") or "")
        if not base:
            continue
        if mod:
            specific_bases_overall.add(base)
            if c.get("source_text"):
                specific_bases_by_source_line.add((base, c["source_text"].lower()))
        elif c["source"] == "gemini":
            unqualified_gemini_bases.add(base)

    buckets: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for c in raw_candidates:
        base, mod = extract_base_drug_key(c["name"], c.get("formulation") or "")
        if not base:
            continue
        src_low = (c.get("source_text") or "").lower()
        if not mod:
            if src_low and (base, src_low) in specific_bases_by_source_line:
                continue
            if (
                base in specific_bases_overall
                and base not in unqualified_gemini_bases
                and c["source"] in ("ocr_regex", "vision_regex")
            ):
                continue
        buckets.setdefault((base, mod), []).append(c)

    # Also detect OR context in raw text if Gemini missed relationship_type
    combined_source_text = "\n".join(p for p in (ocr_text, vision_text) if p)
    or_detected_bases: set[str] = set()
    if combined_source_text:
        for clause_text, rel, _gid in MedicineExtractor._split_or_clauses(combined_source_text.splitlines()):
            if rel == "alternative_option":
                med_hit = MedicineExtractor._extract_medicine_from_clause(clause_text)
                if med_hit:
                    b, _m = extract_base_drug_key(med_hit["name"], med_hit.get("formulation") or "")
                    if b:
                        or_detected_bases.add(b)

    reconciled: list[dict[str, Any]] = []
    auto_or_group_id = "alt-group-1" if or_detected_bases else None

    for (base, mod), group in buckets.items():
        # Choose display name: prefer Gemini/most specific name with formulation qualifier
        def _name_rank(cand: dict[str, Any]) -> tuple[int, int]:
            src_score = 3 if cand["source"] == "gemini" else 2 if cand["source"] == "vision_regex" else 1
            return (src_score, len(cand["name"]))

        ordered = sorted(group, key=_name_rank, reverse=True)
        primary = ordered[0]

        sources_list: list[dict[str, Any]] = []
        seen_src: set[tuple[str, str]] = set()
        for cand in ordered:
            src_line = cand.get("source_text") or _find_matching_source_line(cand["name"], ocr_text if "ocr" in cand["source"] else vision_text or ocr_text)
            sig = (cand["source"], src_line)
            if sig not in seen_src:
                seen_src.add(sig)
                sources_list.append({
                    "method": cand["source"],
                    "value": cand["name"],
                    "source_text": src_line or cand["name"],
                })

        # Reconcile scalar clinical fields & detect conflicts
        scalar_fields = ("strength", "dosage", "route", "frequency", "duration", "dosage_form", "formulation")
        merged_fields: dict[str, Any] = {}
        field_conflicts: dict[str, list[str]] = {}
        field_status: dict[str, str] = {}
        field_confidence: dict[str, float] = {}

        source_methods = {c["source"] for c in group}
        multi_source = len(source_methods) > 1 or bool(
            _find_matching_source_line(primary["name"], ocr_text) and _find_matching_source_line(primary["name"], vision_text)
        )

        # Medicine name confidence
        gem_fc = primary.get("field_confidence") or {}
        field_status["medicine_name"] = "corroborated" if multi_source else "one_source"
        field_confidence["medicine_name"] = float(gem_fc.get("medicine_name") or (88.0 if multi_source else 72.0))

        # Active ingredient
        active_ing = primary.get("active_ingredient") or (base.title() if base else "")
        merged_fields["active_ingredient"] = active_ing or None
        field_status["active_ingredient"] = "corroborated" if (active_ing and multi_source) else ("one_source" if active_ing else "missing")
        field_confidence["active_ingredient"] = float(gem_fc.get("active_ingredient") or (85.0 if active_ing and multi_source else 70.0 if active_ing else 0.0))

        for fname in scalar_fields:
            vals = []
            for cand in ordered:
                v = _clean(cand.get(fname) or "")
                if v and v.lower() not in {x.lower() for x in vals}:
                    vals.append(v)

            if fname == "strength":
                # Normalize spacing like "50mg" vs "50 mg" before declaring conflict
                norm_map: dict[str, str] = {}
                for v in vals:
                    nk = re.sub(r"\s+", "", v.lower())
                    norm_map.setdefault(nk, v)
                vals = list(norm_map.values())

            if len(vals) > 1:
                field_conflicts[fname] = vals
                merged_fields[fname] = None
                field_status[fname] = "conflicting"
                field_confidence[fname] = 25.0
            elif len(vals) == 1:
                merged_fields[fname] = vals[0]
                agreeing = sum(1 for cand in group if _clean(cand.get(fname) or "").lower().replace(" ", "") == vals[0].lower().replace(" ", ""))
                field_status[fname] = "corroborated" if agreeing > 1 else "one_source"
                field_confidence[fname] = float(gem_fc.get(fname) or (85.0 if agreeing > 1 else 70.0))
            else:
                merged_fields[fname] = None
                field_status[fname] = "missing"
                field_confidence[fname] = 0.0

        # Relationship type reconciliation (OR / conditional / optional / required)
        rels = [c["relationship_type"] for c in ordered if c.get("relationship_type")]
        gids = [c["treatment_group_id"] for c in ordered if c.get("treatment_group_id")]
        if "alternative_option" in rels or base in or_detected_bases:
            rel_type = "alternative_option"
            group_id = gids[0] if gids else (auto_or_group_id or "alt-group-1")
        elif "conditional" in rels:
            rel_type = "conditional"
            group_id = gids[0] if gids else None
        elif "optional" in rels:
            rel_type = "optional"
            group_id = gids[0] if gids else None
        elif "uncertain" in rels:
            rel_type = "uncertain"
            group_id = gids[0] if gids else None
        else:
            rel_type = "required"
            group_id = gids[0] if gids else None

        field_status["treatment_relationships"] = "corroborated" if (rel_type != "required" and multi_source) else "one_source"
        field_confidence["treatment_relationships"] = float(gem_fc.get("treatment_relationships") or (85.0 if rel_type == "required" or multi_source else 65.0))

        # Flag manual review if any clinically critical field is missing or conflicting
        critical_missing = [f for f in ("strength", "route", "formulation") if field_status.get(f) in ("missing", "conflicting")]
        # Plain Amphotericin B without liposomal/conventional qualifier is always uncertain
        ambig_formulation = base == "amphotericin b" and not mod
        if ambig_formulation:
            critical_missing.append("formulation")
            field_status["formulation"] = "requires_review"
            field_confidence["formulation"] = min(field_confidence.get("formulation", 0.0), 30.0)

        requires_review = bool(field_conflicts or critical_missing or rel_type == "uncertain")

        reconciled.append({
            "name": primary["name"],
            "active_ingredient": merged_fields["active_ingredient"],
            "active_ingredients": primary.get("active_ingredients") or ([merged_fields["active_ingredient"]] if merged_fields["active_ingredient"] else []),
            "strength": merged_fields["strength"],
            "dosage": merged_fields["dosage"],
            "frequency": merged_fields["frequency"],
            "route": merged_fields["route"],
            "duration": merged_fields["duration"],
            "dosage_form": merged_fields["dosage_form"],
            "formulation": merged_fields["formulation"],
            "release_mechanism": primary.get("release_mechanism"),
            "food_instructions": primary.get("food_instructions"),
            "instructions": primary.get("instructions"),
            "relationship_type": rel_type,
            "treatment_group_id": group_id,
            "condition_trigger": primary.get("condition_trigger"),
            "source_evidence": sources_list,
            "field_confidence": field_confidence,
            "field_status": field_status,
            "field_conflicts": field_conflicts,
            "requires_manual_review": requires_review,
            "unverified": requires_review,
            "verification_status": "requires_review" if requires_review else "extracted",
        })

    # Build treatment_groups summary
    groups_map: dict[str, dict[str, Any]] = {}
    for idx, med in enumerate(reconciled):
        rel = med["relationship_type"]
        gid = med.get("treatment_group_id")
        if rel == "alternative_option":
            gid = gid or "alt-group-1"
            med["treatment_group_id"] = gid
            grp = groups_map.setdefault(gid, {
                "group_id": gid,
                "group_type": "alternative_or",
                "label": "Alternative Treatment Options (OR)",
                "instruction": "Do NOT take these options together. Confirm with your prescribing doctor which single option applies.",
                "requires_clinician_selection": True,
                "selected_option_index": None,
                "medicines": [],
            })
            grp["medicines"].append({"index": idx, "name": med["name"], "strength": med.get("strength"), "route": med.get("route")})
        elif rel == "conditional":
            cgid = gid or "conditional-group"
            grp = groups_map.setdefault(cgid, {
                "group_id": cgid,
                "group_type": "conditional",
                "label": "Conditional / As-Needed Medicines",
                "instruction": "Take only under the specified clinical condition or as directed (SOS/PRN).",
                "requires_clinician_selection": False,
                "medicines": [],
            })
            grp["medicines"].append({"index": idx, "name": med["name"], "condition_trigger": med.get("condition_trigger")})
        elif rel == "optional":
            ogid = gid or "optional-group"
            grp = groups_map.setdefault(ogid, {
                "group_id": ogid,
                "group_type": "optional",
                "label": "Optional / Supportive Medicines",
                "instruction": "Optional supportive treatment.",
                "requires_clinician_selection": False,
                "medicines": [],
            })
            grp["medicines"].append({"index": idx, "name": med["name"]})
        elif rel == "uncertain":
            ugid = gid or "uncertain-group"
            grp = groups_map.setdefault(ugid, {
                "group_id": ugid,
                "group_type": "uncertain",
                "label": "Uncertain Instructions",
                "instruction": "Relationship or instructions could not be verified from handwriting. Review against original.",
                "requires_clinician_selection": True,
                "medicines": [],
            })
            grp["medicines"].append({"index": idx, "name": med["name"]})
        else:
            rgid = "required-group"
            grp = groups_map.setdefault(rgid, {
                "group_id": rgid,
                "group_type": "required",
                "label": "Required Medicines",
                "instruction": "Standard prescribed medicines.",
                "requires_clinician_selection": False,
                "medicines": [],
            })
            grp["medicines"].append({"index": idx, "name": med["name"]})

    return reconciled, list(groups_map.values())
