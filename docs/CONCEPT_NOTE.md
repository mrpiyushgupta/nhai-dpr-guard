# Concept Note — NHAI DPR-Guard
**NHAI Innovation Hackathon 8.0 | AI-Enabled DPR Review & Validation System**

---

## 1. Officer-in-the-Loop Governance ("Assist, Not Replace")
Detailed Project Reports (DPRs) submitted to the National Highways Authority of India (NHAI) span hundreds of pages of reports, Technical Schedules (Schedules A–D), Typical Cross Sections (TCS), Plan & Profile drawings, Curve Reports, and multi-sheet Excel BOQs. Manual scrutiny is often sample-based and depends heavily on individual reviewer bandwidth.

**NHAI DPR-Guard** is a **Hybrid Deterministic + Document-AI Validation Engine** built explicitly to **assist—and never replace—NHAI Principal/Domain Experts and Appraisal Committees (PATSC / SFC / PIB)**. Every machine-generated finding carries:
- Mandatory tag: **`[AI-Assisted — For Officer Review]`**
- **Human Sign-Off Workflow:** Appraisal officers review each finding through four explicit states—**`Pending Review` → `Accepted` / `Modified` / `Dismissed`**—with an inline **Officer Note** field before exporting any Deficiency Memo.
- **No Unsupported Code Assertions:** Cross-document comparisons report exact extracted values alongside source-line snippets and cropped highlighted PDF page images. Candidate IRC/MoRTH thresholds carry an explicit **`To be verified by officer`** marker against official IRC/MoRTH publications.

---

## 2. Prioritized Validation Pipeline
1. **Cross-Document Triangulation (Primary Focus):**
   - Programmatically compares extracted parameters across Main DPR Reports, Technical Schedules (A–D), Typical Cross Sections (TCS), Engineering Drawings, Traffic Reports, PATSC PPTs, and KMZ alignments (project length/chainages, design speed, pavement crust thickness, carriageway widths, structure dimensions, and project cost revisions).
   - Checks mandatory DPR completeness (Geotech/Boreholes, Hydrology/HFL, Traffic Survey, Stage-1/2 Road Safety Audit, Clearances, Utility Shifting, GADs, BOQ).
2. **BOQ & Cost Arithmetic Audit (Secondary Focus):**
   - Streams multi-sheet Excel Cost Estimates (`openpyxl` `read_only=True`), checking row-level `Quantity × Unit Rate = Amount`, comparing audited Bill sums against Recap/Abstract totals in **₹ Crore**, and flagging same-sheet duplicate items.
3. **Candidate IRC / MoRTH Compliance & Living Rulebook (Tertiary Focus):**
   - Evaluates extracted speeds, speed-aware horizontal curve radii ($R_{\min} = \frac{V^2}{127(e_{\max}+f_{\max})}$), superelevation, clearances, and crust parameters against a JSON rulebook (`irc_morth_rules.json`).
   - **Living Rulebook:** Appraisal officers can paste newly issued MoRTH/NHAI circulars into the UI to compile and activate JSON validation rules (`custom_rules.json`) without editing Python code.
4. **Evidence-Locked Bilingual Output & Deficiency Exports:**
   - Displays extracted conflict side-by-side with the verbatim source line and a cropped, highlighted PDF page snippet (`PyMuPDF`), bilingual **English + Hindi (हिन्दी)** draft compliance actions, and one-click exports to **JSON**, **Excel (.xlsx)**, and **PDF Deficiency Memo**.

---

## 3. Technology Stack
| Layer | Technology | Role |
| :--- | :--- | :--- |
| **PDF & Table Extraction** | `PyMuPDF (fitz)`, `pdfplumber` | Fast text/block parsing, memory-bounded large drawing handling, table extraction, and highlighted evidence crops |
| **Spreadsheet & Curve Audit** | `openpyxl`, `pandas` | Streaming BOQ arithmetic verification, Recap/Abstract checks, and horizontal curve extraction |
| **Multi-Format Support** | `python-pptx`, `zipfile` + XML | PATSC PPTX slide summary extraction & KMZ alignment parsing |
| **Clause Retrieval** | `rank-bm25`, `numpy` | Local hybrid BM25 + TF-IDF search over JSON rulebook |
| **Dashboard & Exports** | `Streamlit`, `ReportLab`, `FastAPI` | Officer review portal, formatted PDF/Excel/JSON Deficiency Memos, and optional localhost API (`127.0.0.1`) |
| **Optional Document-AI** | `pytesseract`, `google-genai` | Opt-in OCR / Vision-LLM fallback when enabled by officer for scanned drawings |

---

## 4. Future Scope
- **Mobile QR & Camera Drawing Capture + YOLO11n/v8 Inspection:** Prototype capture modules (`camera_bridge.py` and `yolo_inspector.py`) for photographing physical GADs/schedules via webcam or phone QR are deferred to future scope to keep clean-machine deployment lightweight and firewall-free.
- **Native CAD / Civil 3D Ingestion:** Direct `.dwg`/`.dxf` and LandXML parsing for full bridge/culvert dimension extraction without PDF text-layer ambiguity.
- **MoRTH SOR Rate Benchmarking:** Automated unit-rate comparison against state-wise Schedule of Rates.
