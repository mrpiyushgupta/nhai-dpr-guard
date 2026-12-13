# Technical Documentation — NHAI DPR-Guard

---

## 1. System Architecture & Offline Boundary

```text
┌────────────────────────────────────────────────────────────────────────────┐
│                   MULTI-FORMAT DPR PACKAGE INPUT                           │
│  PDFs (DPR, Schedules A-D, TCS, Drawings) | Excel (BOQ, Curve Reports)     │
│  Presentations (.pptx) | Alignment (.kmz) | ZIP Archives                   │
└───────────────────────────────────┬────────────────────────────────────────┘
                                    ▼
┌────────────────────────────────────────────────────────────────────────────┐
│                TIER 1: EXTRACTION & EVIDENCE LINKING                       │
│  • pdf_parser.py      (PyMuPDF streaming + selective pdfplumber tables)    │
│  • boq_parser.py      (openpyxl read_only=True BOQ & Recap auditor)        │
│  • aux_parsers.py     (Curve Report .xlsx, PPTX summary, KMZ polyline)     │
│  • evidence_crop.py   (PyMuPDF highlighted PDF page snippet renderer)      │
└───────────────────────────────────┬────────────────────────────────────────┘
                                    ▼
┌────────────────────────────────────────────────────────────────────────────┐
│           TIER 2: DETERMINISTIC VALIDATION & LIVING RULEBOOK               │
│  • cross_doc_validator.py  (1. Triangulation, 2. BOQ Audit, Completeness)  │
│  • irc_rules_engine.py     (3. Candidate IRC/MoRTH parameter checks)       │
│  • living_rulebook.py      (Circular text -> validated JSON rule)          │
└───────────────────────────────────┬────────────────────────────────────────┘
                                    ▼
┌────────────────────────────────────────────────────────────────────────────┐
│        TIER 3: OFFICER-IN-THE-LOOP DASHBOARD & DEFICIENCY EXPORTS          │
│  • app.py (Pending / Accepted / Modified / Dismissed + Officer Notes)      │
│  • export_memo.py -> JSON | Multi-Tab Excel (.xlsx) | PDF Deficiency Memo  │
└────────────────────────────────────────────────────────────────────────────┘
```

### What Runs Offline vs. Optional External API
- **Offline Local Execution (Default `Offline Mode = ON`):** PDF parsing, `pdfplumber` table extraction, Excel BOQ & Curve parsing, cross-document triangulation, candidate IRC threshold checks, BM25 + TF-IDF clause search, regex-based Living Rulebook compilation, highlighted PDF evidence cropping, and JSON/Excel/PDF exports run locally without outbound network calls.
- **Optional External API (`Offline Mode = OFF` + Session `GOOGLE_API_KEY`):** Invokes Gemini (`google-genai`) over HTTPS only for raster/scanned GAD extraction, AI-assisted Living Rulebook parsing, or semantic cross-chapter review.

---

## 2. Evaluation Methodology & Confidentiality Handling

### 2.1 Why NHAI Sample Material Is Excluded from This Public Repo
Per the Hackathon Terms & Notes (*"The sample DPR material is provided solely for the purpose of this Hackathon. It shall not be shared, published or used for any other purpose."*), neither the raw NHAI sample files nor outputs built from them are published in this public GitHub repository (`exports/` and `sample_data/generated/` are gitignored).

### 2.2 Evaluation Benchmarks (Synthetic Fixture + Local Verification Protocol)
- **Automated Synthetic Fixture (`tests/test_dpr_guard.py`):** Generates an 8-file synthetic package (`NH-44B` with synthetic `BR-04`, `TCS-I`, `Curve C-07`, `VUP-02`) containing seeded cross-document length mismatches, bridge span/width conflicts, BOQ row/abstract errors, duplicate BOQ rows, curve radius/superelevation violations, low CBR, and omitted RSA/geotech reports. `pytest` verifies all seeded detections, ZIP ingestion, wrong-data rejection, and JSON/XLSX/PDF export generation (`6/6` tests passing).
- **Local Real-Dataset Verification Protocol:** When evaluating locally against the official multi-hundred-page Hackathon sample dataset:
  1. Large CAD PDFs (`>= 40 MB`) are bounded to `MAX_TABLES_PAGES_LARGE_PDF = 25` sheets to prevent memory exhaustion; the Coverage Ledger reports exact pages/sheets parsed vs. sampled.
  2. Every reported finding is audited manually against source pages in an accuracy table tracking: **Findings Reported**, **Confirmed Against Source Pages**, **False Positives** (e.g., multi-column table linearization or segmented KMZ polylines), and **Documented Misses** (e.g., sheets beyond the 25-page large-PDF cap or non-standard summary spreadsheets).
  3. Outputs for official Hackathon submission are exported locally to `exports/` (`JSON`, `.xlsx`, `.pdf`) without committing them publicly.

---

## 3. Rule Provenance & Living Rulebook

### 3.1 IRC / MoRTH Threshold Provenance
To avoid unsupported code assertions, all pre-populated thresholds in `src/knowledge_base/irc_morth_rules.json` and `cross_doc_validator.py` carry:
- `"verification_status": "To be verified by officer"`
- `"clause_source_page": "To be verified by officer against official IRC/MoRTH publication"`

No unverified IRC section or page numbers are asserted as authoritative; officers verify candidate flags against their official IRC/MoRTH copies during appraisal.

### 3.2 Adding New Circulars via Living Rulebook
1. Open the **Living Rulebook** tab in the dashboard.
2. Paste the MoRTH/NHAI policy circular reference and text.
3. Click **Compile to JSON Rule** to generate a structured rule (`metric`, `operator`, `threshold`, `unit`, `severity`, bilingual actions) via deterministic pattern extraction (or optional Gemini structured output).
4. Inspect/edit the JSON preview and click **Activate Rule & Re-Audit** to persist it to `src/knowledge_base/custom_rules.json` and immediately re-evaluate the loaded DPR without modifying Python code.

---

## 4. Security & Deployment Hardening
- **API Scope (`api.py`):** Binds strictly to `127.0.0.1` (localhost). Arbitrary host filesystem path endpoints (`/audit/paths`) and unauthenticated disk-mutating rule endpoints were removed; only `/health`, `/audit/demo`, `/clauses/search`, and non-persisting `/rules/preview` are exposed.
- **No Machine-Specific Paths or Private Keys:** Core `requirements.txt`, `app.py`, and docs use relative paths and contain zero embedded API keys.
- **Deferred / Future Scope:** Camera/QR phone LAN server (`future_scope/camera_bridge.py`) and YOLO/OpenCV visual inspection (`future_scope/yolo_inspector.py`) are excluded from the default runtime UI and `requirements.txt` and off by default to avoid webcam, firewall, and ONNX weight setup risks on clean machines.
