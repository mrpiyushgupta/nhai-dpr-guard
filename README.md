# NHAI DPR-Guard — DPR Appraisal & Validation System

**NHAI Innovation Hackathon 8.0** | Hybrid Deterministic + Document-AI Validation Prototype for National Highway Detailed Project Reports (DPRs)

NHAI DPR-Guard assists (and does not replace) NHAI Principal/Domain Experts and Appraisal Committees by cross-checking DPR reports, technical schedules, Bills of Quantities (BOQs), and candidate IRC/MoRTH thresholds with source-locked citations, verbatim source lines, and highlighted PDF page snippets.

> **Confidentiality & Sample Material Notice:** In accordance with the Hackathon Terms & Notes (*"The sample DPR material is provided solely for the purpose of this Hackathon. It shall not be shared, published or used for any other purpose."*), **no official NHAI sample PDFs, Excel files, or outputs built from them are published in this public repository**. Both `exports/` and `sample_data/generated/` are excluded via `.gitignore`. Only the synthetic offline demo generator (`src/demo/sample_generator.py`) is included here.

---

## 1. Prioritized Validation Scope

1. **Cross-Document Triangulation (Primary):** Compares project length/chainage, design speed, pavement crust thickness, carriageway widths, structure dimensions, and project cost revisions across Main DPR Reports, Technical Schedules (A–D), Typical Cross Sections (TCS), Engineering Drawings, Traffic Reports, presentations (`.pptx`), and `.kmz` alignments, plus mandatory completeness checks.
2. **BOQ & Cost Arithmetic Audit (Secondary):** Streams multi-sheet Excel/CSV BOQs (`openpyxl` `read_only=True`), checking `Quantity × Unit Rate = Amount`, comparing audited Bill sums against Recap/Abstract totals in **₹ Crore**, and flagging same-sheet duplicate items.
3. **Candidate IRC / MoRTH Screening & Living Rulebook (Tertiary):** Evaluates geometric, pavement, and structure parameters (including speed-aware curve radius $R_{\min} = \frac{V^2}{127(e_{\max}+f_{\max})}$) against `src/knowledge_base/irc_morth_rules.json`. Because official IRC/MoRTH publications are not bundled in this repository, pre-populated rule thresholds are explicitly marked **`To be verified by officer`**. Officers can also paste new MoRTH/NHAI circulars in the **Living Rulebook** tab to compile and activate JSON rules without editing source code.
4. **Officer-in-the-Loop Workflow & Bilingual Exports:** Every finding carries **`[AI-Assisted — For Officer Review]`**, verbatim source lines, a cropped highlighted PDF page preview, **`Pending Review` / `Accepted` / `Modified` / `Dismissed`** sign-off controls, English/Hindi compliance action drafts, and one-click export to **JSON**, **Excel (.xlsx)**, and **PDF Deficiency Memo**.

---

## 2. Clean-Clone Setup & Launch (Windows, Linux & macOS)

Requires **Python 3.11+**. All commands below use relative paths from the repository root.

### Linux / macOS
```bash
git clone <repository-url>
cd nhai-dpr-guard
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m streamlit run app.py
```
Or run `./run.sh`.

### Windows (PowerShell / CMD)
```powershell
git clone <repository-url>
cd nhai-dpr-guard
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m streamlit run app.py
```
Or double-click `run.bat`. Open `http://localhost:8501` in your browser.

---

## 3. Running on Real NHAI Files vs. Synthetic Demo

- **Real NHAI DPR Dataset (Local Only — Not Committed):** Point **Local DPR Folder Path** (or **Upload Folder** / **Upload Files / ZIP**) to your locally downloaded Hackathon DPR folders and export the resulting JSON, Excel, and PDF Deficiency Memo into the gitignored `exports/` directory for private Hackathon submission.
- **Synthetic Offline Demo (`src/demo/sample_generator.py`):** When you choose **Synthetic Demo (Offline Fixture)** in the UI (or run `pytest`), the generator creates synthetic test files (`NH-44B`, `BR-04`, `TCS-I`, `Curve C-07`, `VUP-02`) inside `sample_data/generated/` (also gitignored) with seeded discrepancies for repeatable automated testing.

### Automated Tests & Optional Localhost API
```bash
# Run automated pytest suite (inside activated .venv)
python -m pytest -v

# Optional localhost-only REST API (binds strictly to 127.0.0.1)
python -m uvicorn api:app --host 127.0.0.1 --port 8000
```

---

## 4. Deliverables & Repository Structure

- [docs/CONCEPT_NOTE.md](docs/CONCEPT_NOTE.md) — Concept Note (Officer-in-the-Loop governance on Page 1, methodology, stack, Future Scope)
- [docs/TECHNICAL_DOCUMENTATION.md](docs/TECHNICAL_DOCUMENTATION.md) — Architecture, offline vs. optional API boundary, evaluation methodology, and Living Rulebook workflow
- `src/extractors/` — `pdf_parser.py`, `boq_parser.py`, `gad_extractor.py`, `aux_parsers.py`, `evidence_crop.py`, `pipeline.py`
- `src/validators/` — `cross_doc_validator.py`, `irc_rules_engine.py`, `living_rulebook.py`, `ai_verifier.py`
- `src/knowledge_base/` — `irc_morth_rules.json`, `clause_retriever.py`
- `src/reporters/` — `export_memo.py`
- `future_scope/` — Deferred camera/QR and YOLO prototype modules (off by default and excluded from `app.py` and `requirements.txt`)
- *Demo Video:* Record a 2–3 minute screen walkthrough locally showing folder ingestion, reviewing observations with cropped PDF highlights, adding a Living Rulebook circular, and exporting the Deficiency Memo PDF.

---

## 5. Offline Boundary, Security & Future Scope
- **What Runs Offline:** When `Offline Mode` is ON (default), PDF/Excel/PPTX/KMZ extraction, cross-document triangulation, BOQ audits, BM25/TF-IDF clause search, regex Living Rulebook compilation, PDF evidence cropping, and JSON/Excel/PDF exports run locally without outbound network calls.
- **Optional External API:** When `Offline Mode` is toggled OFF and a session `GOOGLE_API_KEY` is provided, Gemini (`google-genai`) is called over HTTPS for raster GAD extraction, AI-assisted circular compilation, or semantic review.
- **API & Network Security:** `api.py` binds strictly to `127.0.0.1` (localhost) and exposes no arbitrary filesystem path endpoints or unauthenticated disk rule mutations (`/health`, `/audit/demo`, `/clauses/search`, and read-only `/rules/preview`). The experimental `future_scope/camera_bridge.py` LAN server is excluded from the active application and off by default.
