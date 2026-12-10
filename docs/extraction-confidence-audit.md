# Historical VRITAN extraction confidence

This audit refers to the application immediately before the evidence-score changes. References below use line numbers from that snapshot. The seven synthetic templates are independent of stored historical patient scores. A stored score lacks the original provider response and processing duration in some records, so individual historical results cannot be reconstructed from the number alone.

## Calculation before the upgrade

`backend/routers/auth.py` lines 3468–3748 prepared a separate OCR working file and called `extract_text_from_file` and `structure_medical_text`. The router used 35 as an OCR quality threshold and 45 as an extraction threshold. It reset the stored extraction and classification scores to zero in the manual review path and cleared structured fields and extracted text. Lines 3852–3862 and 4114–4123 saved the upload and retry results. Lines 559–597 serialized them. `frontend/src/components/MedicalRecordCard.jsx` lines 161 and 374–377 used the database score or a structured fallback and displayed the rounded number as `Conf: N%`.

`backend/services/gemini_service.py` lines 987–1339 orchestrated classification, extraction, validation, fallback and normalization. The final historical formula was implemented in `backend/services/confidence_calculator.py` lines 103–149. With inputs on a 0–100 scale, it was

```
clip(0.20 × OCR + 0.15 × classification + 15 × schema_pass
     + 0.20 × completeness + 0.15 × consistency
     + speed_points + 0.10 × type_keyword_match, 0, 100)
```

| Input | Historical definition |
| --- | --- |
| OCR | Local text quality from `ocr_cleaner.py` lines 242–289. Starts at 50 for nonempty text, with length, medical-keyword, noise and average line-length adjustments. `confidence_calculator.py` lines 216–229 then adds 5 when cleaned text retains over 80% of input length and subtracts 20 below 50 characters. |
| Classification | Local keyword heuristic or Gemini classification. Gemini classifications without a score used 80 in `gemini_service.py` line 1129. |
| Schema pass | 15 points for syntactically valid required fields and types, otherwise 0. |
| Completeness | `confidence_calculator.py` lines 232–267. For prescriptions, 80% from presence of medicines, doctor, facility, date and patient, plus 20% optional. Other schemas used 70% required and 30% optional. An unknown schema used 50. |
| Consistency | Lines 270–303. Starts at 100. Missing medicines, blood results or bill amount can subtract 50. Invalid-looking bill amounts subtract 30 and medicines in incompatible categories subtract 40. |
| Speed points | 5 below 30 seconds, 4 below 60, 3 below 120, otherwise 2. |
| Type keyword match | Lines 306–342. Percentage of a document-type keyword list present in OCR text. Types without a list receive 80. |

The OCR.Space integration read `ParsedText` and ignored provider confidence. The final number could change because Gemini changed classification and the fields reaching schema validation, completeness and consistency. Vision-only mode also used Gemini's self-reported legibility or confidence as a quality proxy. Gemini field estimates for doctors, facilities, diagnoses and medicines appeared as separate components but did not directly enter the weighted overall formula. The code also returned hardcoded values for those components based on field presence and string length. The local decision to skip Gemini used a different heuristic, 25 points each for patient, clinician, facility and medicines, plus a 40% OCR and 60% deterministic blend on the scanned path. `gemini_service.py` lines 1049–1073 and 1127–1140 implemented those steps.

The formula rewarded filled fields, document-type vocabulary and speed. Cross-source contradictions were not measured. Provider failure could still leave a positive deterministic score. Native text extraction, OCR.Space output, and Gemini transcription were different inputs that shared the same public percentage. Internally generated digital prescriptions also carried `100.0` from a separate serializer at `auth.py` lines 648–661. That value never represented OCR or validation of a patient's upload.
