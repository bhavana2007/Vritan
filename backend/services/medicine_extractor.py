"""
Advanced Line-Aware Medicine Extraction with Heuristics
Extracts medicines only from appropriate document types with strict validation,
separate clinical fields, and treatment-relationship awareness (OR / AND / conditional).
"""

from settings import local_debug
import re
from typing import Any, List, Dict, Optional, Set, Tuple
from .medical_dictionary import MedicalDictionary


class MedicineExtractor:
    """Advanced medicine extraction with strict heuristics to avoid false positives."""

    # Medicine prefixes (form types)
    MEDICINE_PREFIXES = {
        'tab', 'tablet', 'tablets', 'cap', 'capsule', 'capsules',
        'syp', 'syrup', 'inj', 'injection', 'drop', 'drops',
        'cream', 'ointment', 'gel', 'lotion', 'spray', 'powder',
        'granules', 'solution', 'suspension', 'emulsion', 'infusion', 'iv',
    }

    PREFIX_TO_FORM_ROUTE: Dict[str, Tuple[str, Optional[str]]] = {
        'tab': ('Tablet', 'Oral'),
        'tablet': ('Tablet', 'Oral'),
        'tablets': ('Tablet', 'Oral'),
        'cap': ('Capsule', 'Oral'),
        'capsule': ('Capsule', 'Oral'),
        'capsules': ('Capsule', 'Oral'),
        'syp': ('Syrup', 'Oral'),
        'syrup': ('Syrup', 'Oral'),
        'inj': ('Injection', None),
        'injection': ('Injection', None),
        'infusion': ('Infusion', 'IV'),
        'drop': ('Drops', None),
        'drops': ('Drops', None),
        'cream': ('Cream', 'Topical'),
        'ointment': ('Ointment', 'Topical'),
        'gel': ('Gel', 'Topical'),
        'lotion': ('Lotion', 'Topical'),
        'spray': ('Spray', None),
        'solution': ('Solution', None),
        'suspension': ('Suspension', 'Oral'),
    }

    # Dosage units
    DOSAGE_UNITS = {
        'mg', 'g', 'gm', 'ml', 'mcg', 'iu', 'ug', 'ng', '%', 'units', 'mg/kg'
    }

    # Common dosage frequency patterns
    DOSAGE_FREQUENCY_PATTERNS = [
        (r'\b(once\s+daily|once\s+a\s+day|od|q24h|1-0-0|0-0-1|0-1-0)\b', 'OD'),
        (r'\b(twice\s+daily|twice\s+a\s+day|bd|bid|q12h|1-0-1)\b', 'BD'),
        (r'\b(thrice\s+daily|three\s+times\s+daily|tds|tid|q8h|1-1-1)\b', 'TDS'),
        (r'\b(four\s+times\s+daily|qid|q6h|1-1-1-1)\b', 'QID'),
        (r'\b(qhs|hs|at\s+bedtime)\b', 'QHS'),
        (r'\b(prn|sos|as\s+needed|when\s+required)\b', 'PRN/SOS'),
        (r'\b(stat|immediately)\b', 'STAT'),
        (r'\b(q\d+h|every\s+\d+\s+hours?)\b', None),
    ]

    DOSAGE_FREQUENCY = {
        'od', 'bd', 'tds', 'qid', 'qhs', 'prn', 'sos', 'stat',
        '1-0-1', '1-0-0', '0-0-1', '0-1-0', '1-1-1', 'once daily',
        'twice daily', 'thrice daily', 'four times daily', 'q8h', 'q6h', 'q4h'
    }

    ROUTE_PATTERNS = [
        (r'\b(?:i\.?v\.?|intravenous(?:ly)?)\b', 'IV'),
        (r'\b(?:i\.?m\.?|intramuscular(?:ly)?)\b', 'IM'),
        (r'\b(?:s\.?c\.?|subcutaneous(?:ly)?)\b', 'Subcutaneous'),
        (r'\b(?:p\.?o\.?|oral(?:ly)?|by\s+mouth)\b', 'Oral'),
        (r'\b(?:topical(?:ly)?|external\s+use)\b', 'Topical'),
        (r'\b(?:sublingual(?:ly)?)\b', 'Sublingual'),
        (r'\b(?:inhal(?:ed|ation)|nebuli[sz](?:ed|ation))\b', 'Inhalation'),
        (r'\b(?:ophthalmic|eye\s+drops?)\b', 'Ophthalmic'),
        (r'\b(?:otic|ear\s+drops?)\b', 'Otic'),
        (r'\b(?:nasal)\b', 'Nasal'),
    ]

    FORMULATION_MODIFIERS = [
        (r'\bliposomal\b', 'Liposomal'),
        (r'\blipid\s+complex\b', 'Lipid Complex'),
        (r'\bcolloidal\s+dispersion\b', 'Colloidal Dispersion'),
        (r'\bconventional\b', 'Conventional'),
        (r'\bdeoxycholate\b', 'Deoxycholate'),
        (r'\b(?:extended[\s\-]?release|xr|er)\b', 'Extended Release (XR/ER)'),
        (r'\b(?:sustained[\s\-]?release|sr|retard)\b', 'Sustained Release (SR)'),
        (r'\b(?:controlled[\s\-]?release|cr)\b', 'Controlled Release (CR)'),
        (r'\b(?:enteric[\s\-]?coated|ec|gastro[\s\-]?resistant)\b', 'Enteric Coated (EC)'),
        (r'\b(?:modified[\s\-]?release|mr)\b', 'Modified Release (MR)'),
    ]

    # Body parts and examination terms (NEVER extract as medicines)
    BODY_PARTS = MedicalDictionary.BODY_PARTS
    EXAMINATION_TERMS = MedicalDictionary.EXAMINATION_TERMS
    NON_MEDICINE_TERMS = MedicalDictionary.OCR_GARBAGE

    # Common medicine names (longest phrases first to prevent partial substring collisions)
    KNOWN_MEDICINES = {
        'liposomal amphotericin b', 'conventional amphotericin b', 'amphotericin b deoxycholate',
        'amphotericin b', 'amphotericin',
        'azithromycin', 'amoxicillin', 'amoxiclav', 'augmentin', 'cefuroxime',
        'ceftriaxone', 'ciprofloxacin', 'levofloxacin', 'moxifloxacin',
        'doxycycline', 'metronidazole', 'clarithromycin', 'erythromycin',
        'paracetamol', 'acetaminophen', 'ibuprofen', 'diclofenac', 'naproxen',
        'ketorolac', 'tramadol', 'morphine', 'codeine', 'omeprazole',
        'pantoprazole', 'rabeprazole', 'esomeprazole', 'ranitidine',
        'famotidine', 'metformin', 'glimepiride', 'sitagliptin', 'vildagliptin',
        'insulin', 'glipizide', 'glyburide', 'atorvastatin', 'simvastatin',
        'rosuvastatin', 'fenofibrate', 'amlodipine', 'nifedipine', 'enalapril',
        'lisinopril', 'ramipril', 'losartan', 'telmisartan', 'valsartan',
        'hydrochlorothiazide', 'furosemide', 'spironolactone', 'digoxin',
        'aspirin', 'clopidogrel', 'warfarin', 'dabigatran', 'rivaroxaban',
        'montelukast', 'salbutamol', 'formoterol', 'budesonide', 'fluticasone',
        'prednisone', 'dexamethasone', 'methylprednisolone', 'hydrocortisone',
        'levothyroxine', 'thyroxine', 'carbamazepine', 'phenytoin', 'valproate',
        'gabapentin', 'pregabalin', 'duloxetine', 'venlafaxine', 'sertraline',
        'fluoxetine', 'escitalopram', 'citalopram', 'paroxetine', 'alprazolam',
        'clonazepam', 'diazepam', 'lorazepam', 'zolpidem', 'eszopiclone',
        'donepezil', 'rivastigmine', 'memantine', 'piracetam', 'citicolin',
        'multivitamin', 'calcium', 'folic acid', 'probiotic', 'lactobacillus',
        'voriconazole', 'posaconazole', 'fluconazole', 'itraconazole',
        'caspofungin', 'micafungin', 'vancomycin', 'meropenem', 'colistin',
    }

    @staticmethod
    def _extract_route(text: str) -> str:
        for pattern, label in MedicineExtractor.ROUTE_PATTERNS:
            if re.search(pattern, text, re.IGNORECASE):
                return label
        return ""

    @staticmethod
    def _extract_formulation(text: str) -> str:
        found: List[str] = []
        for pattern, label in MedicineExtractor.FORMULATION_MODIFIERS:
            if re.search(pattern, text, re.IGNORECASE) and label not in found:
                found.append(label)
        return ", ".join(found)

    @staticmethod
    def _extract_strength(text: str) -> str:
        matches = re.findall(
            r'\b(\d+(?:\.\d+)?\s*(?:mg/kg|iu/ml|mg|gm|g|ml|mcg|µg|μg|iu|%))\b',
            text,
            flags=re.IGNORECASE,
        )
        if not matches:
            return ""
        # Deduplicate preserving order
        seen: Set[str] = set()
        parts: List[str] = []
        for m in matches:
            norm = re.sub(r'\s+', ' ', m.strip())
            if norm.lower() not in seen:
                seen.add(norm.lower())
                parts.append(norm)
        return " + ".join(parts)

    @staticmethod
    def _split_or_clauses(lines: List[str]) -> List[Tuple[str, str, Optional[str]]]:
        """
        Inspect lines and detect OR / alternative clauses across single lines or adjacent lines
        where one line is 'OR' or ends/starts with 'OR'.
        Returns list of (clause_text, relationship_type, treatment_group_id).
        """
        results: List[Tuple[str, str, Optional[str]]] = []
        # First merge standalone "OR" / "/" connector lines with surrounding lines
        merged_blocks: List[Tuple[List[str], bool]] = []
        i = 0
        while i < len(lines):
            line = lines[i].strip()
            if not line:
                i += 1
                continue
            if re.fullmatch(r'(?:or|either|/)', line, re.IGNORECASE):
                if merged_blocks and i + 1 < len(lines) and lines[i + 1].strip():
                    prev_clauses, _ = merged_blocks[-1]
                    prev_clauses.append(lines[i + 1].strip())
                    merged_blocks[-1] = (prev_clauses, True)
                    i += 2
                    continue
                i += 1
                continue
            # Inline "A OR B" on a single line
            if re.search(r'\s+(?:OR|or)\s+|(?:\s+/\s+)', line):
                parts = [p.strip() for p in re.split(r'\s+\bOR\b\s+|\s+/\s+', line, flags=re.IGNORECASE) if p.strip()]
                if len(parts) > 1:
                    merged_blocks.append((parts, True))
                    i += 1
                    continue
            # Line ending with " OR"
            if re.search(r'\s+\bOR\b\s*$', line, re.IGNORECASE) and i + 1 < len(lines) and lines[i + 1].strip():
                first = re.sub(r'\s+\bOR\b\s*$', '', line, flags=re.IGNORECASE).strip()
                second = lines[i + 1].strip()
                merged_blocks.append(([first, second], True))
                i += 2
                continue
            # Line starting with "OR "
            if re.match(r'^\bOR\b\s+', line, re.IGNORECASE) and merged_blocks:
                second = re.sub(r'^\bOR\b\s+', '', line, flags=re.IGNORECASE).strip()
                prev_clauses, _ = merged_blocks[-1]
                prev_clauses.append(second)
                merged_blocks[-1] = (prev_clauses, True)
                i += 1
                continue

            merged_blocks.append(([line], False))
            i += 1

        alt_group_counter = 0
        for clauses, is_alt in merged_blocks:
            if is_alt and len(clauses) > 1:
                alt_group_counter += 1
                gid = f"alt-group-{alt_group_counter}"
                for c in clauses:
                    results.append((c, "alternative_option", gid))
            else:
                for c in clauses:
                    rel = "required"
                    if re.search(r'\b(?:sos|prn|as\s+needed|if\s+needed|if\s+fever|if\s+pain|when\s+required)\b', c, re.IGNORECASE):
                        rel = "conditional"
                    elif re.search(r'\b(?:optional|if\s+tolerated|may\s+take)\b', c, re.IGNORECASE):
                        rel = "optional"
                    results.append((c, rel, None))
        return results

    @staticmethod
    def _clean_candidate_name(raw_name: str) -> str:
        name = re.sub(r'\s+', ' ', (raw_name or "").strip(" \t\r\n.,;:-()[]"))
        # Strip trailing/leading connector words
        name = re.sub(r'^(?:or|and|with|either)\s+', '', name, flags=re.IGNORECASE)
        name = re.sub(r'\s+(?:or|and)$', '', name, flags=re.IGNORECASE)
        # Strip leading numbering like "1)" or "1." or "-" or "Rx"
        name = re.sub(r'^(?:\d+[.)]\s*|[-*•]\s*|rx\s*:?\s*)', '', name, flags=re.IGNORECASE)
        # Strip trailing route/frequency/duration/strength fragments from name
        name = re.sub(
            r'\s+(?:\d+(?:\.\d+)?\s*(?:mg/kg|iu/ml|mg|gm|g|ml|mcg|µg|μg|iu|%)|(?:od|bd|tds|qid|qhs|prn|sos|stat|iv|im|po|oral|once\s+daily|twice\s+daily)\b).*$',
            '',
            name,
            flags=re.IGNORECASE,
        ).strip(" .,-:;")
        return name

    @staticmethod
    def _extract_medicine_from_clause(clause: str) -> Optional[Dict[str, Any]]:
        """Extract at most one primary structured medicine specification from a single clause."""
        if not clause or len(clause.strip()) < 3:
            return None

        # Skip obvious non-medicine header/date/patient lines
        if re.match(r'^(?:patient|name|age|sex|gender|date|rx\s*date|diagnosis|symptoms|advice|hospital|clinic|dr\.?|doctor|phone|address|allergies|history)\b\s*[:\-]?', clause, re.IGNORECASE):
            # Unless line explicitly starts with "Medicine:"
            if not re.match(r'^medicine\s*:', clause, re.IGNORECASE):
                return None

        dosage_form = ""
        inferred_route_from_form = ""
        prefix_match = re.match(
            r'^(?:\d+[.)]\s*|[-*•]\s*)?(?:medicine\s*:\s*)?(?P<prefix>' + '|'.join(MedicineExtractor.MEDICINE_PREFIXES) + r')\.?\s+(?P<rest>.+)$',
            clause.strip(),
            flags=re.IGNORECASE,
        )
        working = clause.strip()
        if prefix_match:
            prefix_lower = prefix_match.group('prefix').lower()
            form_route = MedicineExtractor.PREFIX_TO_FORM_ROUTE.get(prefix_lower)
            if form_route:
                dosage_form = form_route[0]
                inferred_route_from_form = form_route[1] or ""
            working = prefix_match.group('rest').strip()

        strength = MedicineExtractor._extract_strength(clause)
        frequency = MedicineExtractor.extract_dosage_frequency(clause)
        duration = MedicineExtractor.extract_duration(clause)
        explicit_route = MedicineExtractor._extract_route(clause)
        route = explicit_route or inferred_route_from_form
        formulation = MedicineExtractor._extract_formulation(clause)

        # Try matching longest known medicine phrase first (preserves Liposomal/Conventional qualifiers!)
        candidate_name = ""
        sorted_known = sorted(MedicineExtractor.KNOWN_MEDICINES, key=len, reverse=True)
        for known in sorted_known:
            m = re.search(r'\b' + re.escape(known) + r'\b', working, flags=re.IGNORECASE)
            if m:
                # Preserve exact casing/qualifiers around the match (e.g. Liposomal Amphotericin B)
                matched_text = m.group(0)
                # Check if a formulation qualifier immediately precedes known name (e.g. "Liposomal " before "Amphotericin B")
                prefix_ctx = working[:m.start()].strip()
                qual_match = re.search(r'\b(liposomal|conventional|lipid\s+complex|colloidal\s+dispersion)\s*$', prefix_ctx, re.IGNORECASE)
                if qual_match and qual_match.group(1).lower() not in matched_text.lower():
                    candidate_name = f"{qual_match.group(1)} {matched_text}"
                else:
                    candidate_name = matched_text
                # Check trailing release suffix like SR/XR/ER/EC
                suffix_ctx = working[m.end():].strip()
                rel_match = re.match(r'^(\b(?:SR|XR|ER|CR|MR|EC|DR|LA|Duo|Plus)\b)', suffix_ctx)
                if rel_match:
                    candidate_name = f"{candidate_name} {rel_match.group(1)}"
                break

        if not candidate_name:
            # Extract name before strength/frequency/route
            cleaned = MedicineExtractor._clean_candidate_name(working)
            if cleaned and MedicineExtractor._is_valid_medicine(cleaned):
                candidate_name = cleaned

        if not candidate_name:
            return None

        candidate_name = re.sub(r'\s+', ' ', candidate_name).strip()
        if not MedicineExtractor._is_valid_medicine(candidate_name):
            return None

        return {
            "name": candidate_name,
            "strength": strength,
            "dosage": strength,
            "frequency": frequency,
            "route": route,
            "duration": duration,
            "dosage_form": dosage_form,
            "formulation": formulation,
            "source_text": clause.strip(),
            "source": "ocr_regex",
        }

    @staticmethod
    def extract_medicines(ocr_text: str, document_type: str) -> List[Dict[str, Any]]:
        """
        Extract medicines line-by-line from OCR text based on document type,
        preserving OR/alternative treatment groups and avoiding duplicate spans.
        """
        if document_type not in ["prescription", "discharge_summary"]:
            local_debug(f"[MEDICINE EXTRACTOR] Skipping medicine extraction for document type: {document_type}")
            return []

        if not ocr_text or not str(ocr_text).strip():
            return []

        lines = [line.strip() for line in str(ocr_text).splitlines() if line.strip()]
        clauses = MedicineExtractor._split_or_clauses(lines)

        medicines: List[Dict[str, Any]] = []
        seen: Set[tuple[str, str, Optional[str]]] = set()

        for clause_text, relationship_type, group_id in clauses:
            med = MedicineExtractor._extract_medicine_from_clause(clause_text)
            if not med:
                continue
            med["relationship_type"] = relationship_type
            med["treatment_group_id"] = group_id

            key = (med["name"].lower(), (med["strength"] or "").lower(), group_id)
            if key in seen:
                continue
            seen.add(key)
            medicines.append(med)

        local_debug(f"[MEDICINE EXTRACTOR] Extracted {len(medicines)} medicines for document type: {document_type}")
        return medicines

    @staticmethod
    def _is_valid_medicine(name: str) -> bool:
        """
        Validate if a word is likely a medicine name using heuristics and medical dictionary.
        """
        if not name or len(name.strip()) < 3:
            return False

        cleaned = re.sub(r'\s+', ' ', name.strip())
        lowered = cleaned.lower()

        # Reject strings containing connector tokens like " or " or pure numbers/dates
        if re.search(r'\b(?:or|and)\b', lowered):
            return False
        if re.search(r'\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b', lowered):
            return False
        if lowered in MedicineExtractor.NON_MEDICINE_TERMS or lowered in MedicineExtractor.BODY_PARTS or lowered in MedicineExtractor.EXAMINATION_TERMS:
            return False

        # Multi-word names (e.g. "Liposomal Amphotericin B")
        if " " in cleaned:
            if lowered in MedicineExtractor.KNOWN_MEDICINES:
                return True
            tokens = [t.strip(".,;:-") for t in cleaned.split() if t.strip(".,;:-")]
            if any(t.lower() in MedicineExtractor.KNOWN_MEDICINES for t in tokens):
                return True
            # Reject multi-word phrases composed mostly of garbage/non-medicine words
            if all(t.lower() in MedicineExtractor.NON_MEDICINE_TERMS for t in tokens):
                return False

        is_valid, reason = MedicalDictionary.is_valid_medicine(cleaned)

        if reason in ["body_part", "examination_term", "ocr_garbage", "common_english", "too_short", "mostly_symbols"]:
            return False

        if reason == "brand_name_pattern":
            has_medical_indicator = (
                any(suffix in lowered for suffix in MedicalDictionary.MEDICINE_SUFFIXES) or
                any(root in lowered for root in MedicalDictionary.MEDICINE_ROOTS) or
                lowered in MedicineExtractor.KNOWN_MEDICINES or
                lowered in MedicalDictionary.INDIAN_MEDICINES or
                lowered in MedicalDictionary.WHO_ESSENTIAL
            )
            if not has_medical_indicator:
                return False

        if is_valid:
            return True

        if lowered in MedicineExtractor.KNOWN_MEDICINES:
            return True

        # Reject unknown multi-word strings that have no pharmaceutical indicator
        if " " in cleaned:
            return any(
                part.lower() in MedicalDictionary.INDIAN_MEDICINES
                or part.lower() in MedicalDictionary.WHO_ESSENTIAL
                or part.lower() in MedicineExtractor.KNOWN_MEDICINES
                for part in cleaned.split()
            )

        return False

    @staticmethod
    def extract_dosage_frequency(text: str) -> str:
        """Extract dosage frequency from text."""
        for pattern, normalized in MedicineExtractor.DOSAGE_FREQUENCY_PATTERNS:
            m = re.search(pattern, text, re.IGNORECASE)
            if m:
                return normalized if normalized else m.group(1).strip()
        return ""

    @staticmethod
    def extract_duration(text: str) -> str:
        """Extract duration from text."""
        duration_pattern = r'(\d+)\s*(day|week|month)s?'
        match = re.search(duration_pattern, text, re.IGNORECASE)
        if match:
            return f"{match.group(1)} {match.group(2)}{'s' if int(match.group(1)) > 1 else ''}"
        return ""
