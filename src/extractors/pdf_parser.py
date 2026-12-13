"""Layout-aware PDF text and table extractor for NHAI DPRs and Technical Schedules.

Uses PyMuPDF (fitz) for fast streaming text/metadata extraction and pdfplumber
for structured table parsing, with bounded memory guards for large CAD PDFs.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pymupdf as fitz  # PyMuPDF
import pdfplumber
from pdfplumber.utils.pdfinternals import resolve, resolve_and_decode

from src.models import (
    DocumentCoverageRecord,
    ExtractedFact,
    StructureRecord,
)


LARGE_DRAWING_PDF_MB = 40.0
MAX_TABLES_PAGES_LARGE_PDF = 25

# Regex patterns calibrated for Indian NHAI DPR & Technical Schedule conventions
RE_NH = re.compile(r"\b(NH[-\s]?\d+[A-Z]?)\b", re.IGNORECASE)
RE_LENGTH_KM = re.compile(
    r"(?:total\s+(?:project\s+)?length|design\s+length|length\s+of\s+(?:the\s+)?project(?:\s+highway)?|net\s+length)"
    r"[^\d\n]{0,40}(\d{1,4}(?:\.\d{1,3})?)\s*(?:km|kms)\b",
    re.IGNORECASE,
)
RE_CHAINAGE_RANGE = re.compile(
    r"(?:from\s+)?(?:km|ch\.?|chainage)\s*[:.]?\s*(\d{1,4}(?:\+\d{3}(?:\.\d+)?|\.\d{1,3}))"
    r"\s*(?:to|[-–—])\s*(?:km|ch\.?)?\s*(\d{1,4}(?:\+\d{3}(?:\.\d+)?|\.\d{1,3}))",
    re.IGNORECASE,
)
RE_DESIGN_SPEED = re.compile(
    r"(?:design\s+speed|ruling\s+speed)[^\d\n]{0,35}(\d{2,3})\s*(?:kmph|km/h|km/hr)\b",
    re.IGNORECASE,
)
RE_CARRIAGEWAY_WIDTH = re.compile(
    r"(?:carriageway\s+width|width\s+of\s+carriageway|main\s+carriageway)[^\d\n]{0,35}(\d{1,2}(?:\.\d{1,2})?)\s*m\b",
    re.IGNORECASE,
)
RE_PAVED_SHOULDER = re.compile(
    r"(?:paved\s+shoulder(?:\s+width)?)[^\d\n]{0,35}(?:2\s*[x×]\s*)?(\d(?:\.\d{1,2})?)\s*m\b",
    re.IGNORECASE,
)
RE_FORMATION_WIDTH = re.compile(
    r"(?:formation\s+width|roadway\s+width)[^\d\n]{0,35}(\d{1,2}(?:\.\d{1,2})?)\s*m\b",
    re.IGNORECASE,
)
RE_CBR = re.compile(
    r"(?:(\d{1,2}(?:\.\d{1,2})?)\s*%\s*(?:effective\s+|design\s+|subgrade\s+)?cbr\b"
    r"|(?:design|subgrade|effective)?\s*cbr(?:\s+value)?\s*[:=-]?\s*(\d{1,2}(?:\.\d{1,2})?)\s*%)",
    re.IGNORECASE,
)
RE_MSA = re.compile(
    r"(?:design\s+traffic|cumulative\s+standard\s+axles|msa)[^\d\n]{0,35}(\d{1,4}(?:\.\d{1,2})?)\s*msa\b",
    re.IGNORECASE,
)
RE_COST_CRORE = re.compile(
    r"(?:total\s+(?:project|civil|estimated)\s+cost|estimated\s+cost\s+of\s+civil\s+works|civil\s+cost)"
    r"[^\d\n]{0,45}(?:rs\.?|inr|₹)?\s*(\d{1,6}(?:,\d{2,3})*(?:\.\d{1,2})?)\s*(?:crore|cr\.?|crores)\b",
    re.IGNORECASE,
)

# Crust layers in mm (supports both '40 mm BC' CAD callouts and 'BC 40 mm' tables)
RE_BC = re.compile(
    r"(?:(\d{2,3})\s*mm\s+(?:BC|Bituminous\s+Concrete)\b|\b(?:BC|Bituminous\s+Concrete)\s*[-:=]?\s*(\d{2,3})\s*mm\b)",
    re.IGNORECASE,
)
RE_DBM = re.compile(
    r"(?:(\d{2,3})\s*mm\s+(?:DBM|Dense\s+Bituminous\s+Macadam)\b|\b(?:DBM|Dense\s+Bituminous\s+Macadam)\s*[-:=]?\s*(\d{2,3})\s*mm\b)",
    re.IGNORECASE,
)
RE_WMM = re.compile(
    r"(?:(\d{2,3})\s*mm\s+(?:Reinforced\s+)?(?:WMM|Wet\s+Mix\s+Macadam)\b|\b(?:WMM|Wet\s+Mix\s+Macadam)\s*[-:=]?\s*(\d{2,3})\s*mm\b)",
    re.IGNORECASE,
)
RE_GSB = re.compile(
    r"(?:(\d{2,3})\s*mm\s+(?:GSB|Granular\s+Sub[-\s]?Base)\b|\b(?:GSB|Granular\s+Sub[-\s]?Base)\s*[-:=]?\s*(\d{2,3})\s*mm\b)",
    re.IGNORECASE,
)

# Structure prose extraction
RE_STRUCTURE_LINE = re.compile(
    r"\b((?:BR|MJB|MNB|ROB|RUB|VUP|LVUP|SVUP|CUL)[- ]?\d{1,3})?\s*"
    r"(Major\s+Bridge|Minor\s+Bridge|ROB|RUB|VUP|Vehicular\s+Underpass|LVUP|SVUP|Box\s+Culvert|Pipe\s+Culvert)\b"
    r"[^\n]{0,160}",
    re.IGNORECASE,
)


def parse_chainage_km(raw: str) -> Optional[float]:
    """Converts '12+450' or '12.450' into float km (12.450)."""
    cleaned = raw.strip().replace(",", "")
    if "+" in cleaned:
        parts = cleaned.split("+", 1)
        try:
            km_part = float(parts[0])
            m_part = float(parts[1])
            return round(km_part + (m_part / 1000.0), 4)
        except ValueError:
            return None
    try:
        return round(float(cleaned), 4)
    except ValueError:
        return None


def classify_pdf_role(filename: str, first_pages_text: str) -> str:
    name_l = filename.lower()
    text_l = first_pages_text[:4000].lower()

    if "schedule a" in name_l or "schedule-a" in name_l or "schedule - a" in text_l:
        return "Schedule-A"
    if "schedule b" in name_l or "schedule-b" in name_l or "schedule - b" in text_l:
        return "Schedule-B"
    if "schedule c" in name_l or "schedule-c" in name_l or "schedule - c" in text_l:
        return "Schedule-C"
    if "schedule d" in name_l or "schedule-d" in name_l or "schedule - d" in text_l:
        return "Schedule-D"
    if "pavement" in name_l or "pavement design" in text_l:
        return "Pavement Design Report"
    if "traffic" in name_l or "traffic survey" in text_l:
        return "Traffic Survey Report"
    if "tcs schedule" in name_l:
        return "TCS Schedule"
    if "tcs" in name_l or "typical cross section" in name_l:
        return "Typical Cross Sections"
    if "gad" in name_l or "general arrangement" in text_l:
        return "GAD Drawing"
    if "plan & profile" in name_l or "plan and profile" in name_l or "furniture" in name_l:
        return "Engineering Drawing"
    if "dpr" in name_l or "main report" in name_l or "detailed project report" in text_l:
        return "Main DPR Report"
    return "Supporting PDF"


def _detect_chapter(page_text: str, default_role: str) -> str:
    for line in page_text.splitlines()[:12]:
        s = line.strip()
        if re.match(r"^(?:chapter|section|schedule|annexure|appendix)\s*[-:A-Z0-9.]+", s, re.IGNORECASE):
            return s[:80]
    return default_role


def _extract_structures_from_table(
    table: List[List[Optional[str]]],
    filename: str,
    chapter: str,
    page_no: int,
    table_idx: int,
) -> List[StructureRecord]:
    if not table or len(table) < 2:
        return []

    header_row = [str(c or "").strip().lower() for c in table[0]]
    header_joined = " ".join(header_row)
    if not any(k in header_joined for k in ["chainage", "span", "bridge", "culvert", "structure", "vup", "clearance"]):
        return []

    def find_col(keywords: List[str]) -> Optional[int]:
        for idx, h in enumerate(header_row):
            if any(k in h for k in keywords):
                return idx
        return None

    col_id = find_col(["str", "id", "sr", "sl", "no."])
    col_type = find_col(["type", "structure", "description", "category"])
    col_ch = find_col(["chainage", "km", "location"])
    col_span = find_col(["span", "arrangement", "vent", "opening"])
    col_width = find_col(["width", "carriageway", "deck"])
    col_skew = find_col(["skew"])
    col_vc = find_col(["clearance", "vertical", "vc"])

    records: List[StructureRecord] = []
    for r_idx, row in enumerate(table[1:], start=2):
        cells = [str(c or "").replace("\n", " ").strip() for c in row]
        row_text = " ".join(cells)
        if not row_text.strip():
            continue

        s_type = cells[col_type] if col_type is not None and col_type < len(cells) else ""
        if not s_type:
            m_t = re.search(r"(Major\s+Bridge|Minor\s+Bridge|ROB|RUB|VUP|LVUP|SVUP|Box\s+Culvert|Pipe\s+Culvert)", row_text, re.I)
            s_type = m_t.group(1) if m_t else ""
        if not s_type:
            continue

        s_id = cells[col_id] if col_id is not None and col_id < len(cells) else f"STR-P{page_no}-{r_idx}"
        if not s_id or s_id.isdigit():
            m_code = re.search(r"\b((?:BR|MJB|MNB|ROB|RUB|VUP|LVUP|SVUP|CUL)[-\s]?\d{1,3})\b", row_text, re.I)
            s_id = m_code.group(1).upper().replace(" ", "-") if m_code else f"{s_type[:3].upper()}-P{page_no}-{r_idx}"

        ch_raw = cells[col_ch] if col_ch is not None and col_ch < len(cells) else ""
        ch_km = parse_chainage_km(ch_raw) if ch_raw else None
        if ch_km is None:
            m_ch = re.search(r"(\d{1,3}\+\d{3}|\d{1,3}\.\d{3})", row_text)
            if m_ch:
                ch_raw = m_ch.group(1)
                ch_km = parse_chainage_km(ch_raw)

        span_raw = cells[col_span] if col_span is not None and col_span < len(cells) else ""
        span_len = None
        if span_raw:
            m_sp = re.search(r"(?:\d+\s*[x×]\s*)?(\d{1,3}(?:\.\d{1,2})?)\s*m?", span_raw, re.I)
            if m_sp:
                span_len = float(m_sp.group(1))

        width_m = None
        if col_width is not None and col_width < len(cells):
            m_w = re.search(r"(\d{1,2}(?:\.\d{1,2})?)", cells[col_width])
            if m_w:
                width_m = float(m_w.group(1))

        skew_deg = None
        if col_skew is not None and col_skew < len(cells):
            m_sk = re.search(r"(\d{1,2}(?:\.\d{1,2})?)", cells[col_skew])
            if m_sk:
                skew_deg = float(m_sk.group(1))

        vc_m = None
        if col_vc is not None and col_vc < len(cells):
            m_vc = re.search(r"(\d{1,2}(?:\.\d{1,2})?)", cells[col_vc])
            if m_vc:
                vc_m = float(m_vc.group(1))

        records.append(
            StructureRecord(
                structure_id=s_id,
                structure_type=s_type.strip(),
                chainage_km=ch_km,
                chainage_raw=ch_raw,
                span_arrangement=span_raw,
                span_length_m=span_len,
                carriageway_width_m=width_m,
                skew_angle_deg=skew_deg,
                vertical_clearance_m=vc_m,
                source_file=filename,
                chapter_or_sheet=chapter,
                page_no=str(page_no),
                table_or_drawing_id=f"Table {page_no}.{table_idx}",
            )
        )
    return records


def _extract_structures_from_text(
    text: str,
    filename: str,
    chapter: str,
    page_no: int,
) -> List[StructureRecord]:
    found: List[StructureRecord] = []
    for idx, line in enumerate(text.splitlines(), start=1):
        m = RE_STRUCTURE_LINE.search(line)
        if not m:
            continue
        snippet = m.group(0)
        s_id = (m.group(1) or "").strip().upper()
        s_type = m.group(2).strip()
        m_ch = re.search(r"(?:km|ch\.?|at)\s*[:.]?\s*(\d{1,3}\+\d{3}|\d{1,3}\.\d{3})", snippet, re.I)
        ch_raw = m_ch.group(1) if m_ch else ""
        ch_km = parse_chainage_km(ch_raw) if ch_raw else None

        m_sp = re.search(r"span\s*[:=]?\s*(?:\d+\s*[x×]\s*)?(\d{1,3}(?:\.\d{1,2})?)\s*m", snippet, re.I)
        span_m = float(m_sp.group(1)) if m_sp else None

        m_w = re.search(r"(?:width|cw|deck)\s*[:=]?\s*(\d{1,2}(?:\.\d{1,2})?)\s*m", snippet, re.I)
        width_m = float(m_w.group(1)) if m_w else None

        m_vc = re.search(r"(?:vc|vertical\s+clearance|clearance)\s*[:=]?\s*(\d{1,2}(?:\.\d{1,2})?)\s*m", snippet, re.I)
        vc_m = float(m_vc.group(1)) if m_vc else None

        m_sk = re.search(r"skew\s*[:=]?\s*(\d{1,2}(?:\.\d{1,2})?)\s*(?:deg|°)", snippet, re.I)
        skew_deg = float(m_sk.group(1)) if m_sk else None

        if any(v is not None for v in (ch_km, span_m, width_m, vc_m)):
            if not s_id:
                s_id = f"{s_type[:3].upper()}-L{page_no}-{idx}"
            found.append(
                StructureRecord(
                    structure_id=s_id,
                    structure_type=s_type,
                    chainage_km=ch_km,
                    chainage_raw=ch_raw,
                    span_arrangement=m_sp.group(0) if m_sp else "",
                    span_length_m=span_m,
                    carriageway_width_m=width_m,
                    skew_angle_deg=skew_deg,
                    vertical_clearance_m=vc_m,
                    source_file=filename,
                    chapter_or_sheet=chapter,
                    page_no=str(page_no),
                    table_or_drawing_id=f"Text Line {idx}",
                )
            )
    return found


def parse_pdf_document(
    filepath: str | Path,
    max_pages_for_tables: int = 80,
) -> Tuple[DocumentCoverageRecord, List[ExtractedFact], List[StructureRecord], Dict[str, bool], str]:
    """Parses a single PDF file using PyMuPDF + pdfplumber with bounded table extraction.

    Returns: (coverage_record, facts, structures, completeness_signals, text_preview)
    """
    path = Path(filepath)
    filename = path.name
    size_mb = round(path.stat().st_size / (1024 * 1024), 2)

    facts: List[ExtractedFact] = []
    structures: List[StructureRecord] = []
    signals: Dict[str, bool] = {
        "geotech": False,
        "hydrology": False,
        "traffic_survey": False,
        "road_safety_audit": False,
        "environmental_clearance": False,
        "utility_shifting": False,
        "gad_included": False,
    }

    doc = fitz.open(str(path))
    total_pages = len(doc)
    first_pages_text = "\n".join(doc[i].get_text("text") for i in range(min(4, total_pages)))
    doc_role = classify_pdf_role(filename, first_pages_text)

    is_large_drawing = size_mb >= LARGE_DRAWING_PDF_MB
    page_limit = min(total_pages, MAX_TABLES_PAGES_LARGE_PDF) if is_large_drawing else total_pages

    parsed_pages = 0
    preview_chunks: List[str] = []
    candidate_table_pages: List[int] = []
    fact_seq = 0

    def add_fact(domain: str, metric: str, value: Any, unit: str, snippet: str, chapter: str, page_no: int, ref: str) -> None:
        nonlocal fact_seq
        fact_seq += 1
        facts.append(
            ExtractedFact(
                fact_id=f"{path.stem[:12]}-{fact_seq:04d}",
                domain=domain,
                metric=metric,
                value=value,
                unit=unit,
                raw_snippet=snippet[:180],
                source_file=filename,
                chapter_or_sheet=chapter,
                page_no=str(page_no),
                table_or_drawing_id=ref,
                extraction_method="PyMuPDF + Regex",
            )
        )

    for p_idx in range(page_limit):
        page_no = p_idx + 1
        text = doc[p_idx].get_text("text") or ""
        parsed_pages += 1
        if len(preview_chunks) < 6 and text.strip():
            preview_chunks.append(f"--- Page {page_no} ---\n{text[:1000]}")

        chapter = _detect_chapter(text, doc_role)
        norm_text = re.sub(r"\s+", " ", text)
        text_l = norm_text.lower()

        if any(k in text_l for k in ["bridge", "culvert", "vup", "lvup", "svup", "rob", "rub", "span", "chainage"]):
            candidate_table_pages.append(p_idx)

        # Completeness signals
        if any(k in text_l for k in ["geotechnical", "borehole", "soil investigation", "sbc", "spt value"]):
            signals["geotech"] = True
        if any(k in text_l for k in ["hydrology", "hfl", "highest flood level", "catchment", "discharge"]):
            signals["hydrology"] = True
        if any(k in text_l for k in ["traffic survey", "adt", "aadt", "pcu", "classified volume count"]):
            signals["traffic_survey"] = True
        if any(k in text_l for k in ["road safety audit", "irc:sp:88", "rsa stage", "safety audit report"]):
            signals["road_safety_audit"] = True
        if any(k in text_l for k in ["environmental clearance", "forest clearance", "wildlife clearance"]):
            signals["environmental_clearance"] = True
        if any(k in text_l for k in ["utility shifting", "electrical line", "water pipeline"]):
            signals["utility_shifting"] = True
        if any(k in text_l for k in ["general arrangement drawing", "gad", "drg. no.", "drawing no."]):
            signals["gad_included"] = True

        # Extract scalar engineering metrics (on whitespace-normalized text to survive PDF line wraps)
        if p_idx < 15:
            m_nh = RE_NH.search(norm_text)
            if m_nh and not any(f.metric == "highway_id" for f in facts):
                add_fact("project_meta", "highway_id", m_nh.group(1).upper().replace(" ", "-"), "", m_nh.group(0), chapter, page_no, "Text")

        for m in RE_LENGTH_KM.finditer(norm_text):
            val = float(m.group(1))
            if 0.5 <= val <= 1000.0:
                add_fact("chainage", "project_length_km", val, "km", m.group(0), chapter, page_no, "Text")
                break

        for m in RE_CHAINAGE_RANGE.finditer(norm_text):
            c1 = parse_chainage_km(m.group(1))
            c2 = parse_chainage_km(m.group(2))
            if c1 is not None and c2 is not None and c2 > c1:
                add_fact("chainage", "chainage_span_km", round(c2 - c1, 3), "km", m.group(0), chapter, page_no, "Text")
                add_fact("chainage", "start_chainage_km", c1, "km", m.group(1), chapter, page_no, "Text")
                add_fact("chainage", "end_chainage_km", c2, "km", m.group(2), chapter, page_no, "Text")
                break

        m_spd = RE_DESIGN_SPEED.search(norm_text)
        if m_spd:
            add_fact("geometry", "design_speed_kmph", float(m_spd.group(1)), "km/h", m_spd.group(0), chapter, page_no, "Text")

        m_cw = RE_CARRIAGEWAY_WIDTH.search(norm_text)
        if m_cw:
            add_fact("geometry", "carriageway_width_m", float(m_cw.group(1)), "m", m_cw.group(0), chapter, page_no, "Text")

        m_ps = RE_PAVED_SHOULDER.search(norm_text)
        if m_ps:
            add_fact("geometry", "paved_shoulder_width_m", float(m_ps.group(1)), "m", m_ps.group(0), chapter, page_no, "Text")

        m_fw = RE_FORMATION_WIDTH.search(norm_text)
        if m_fw:
            add_fact("geometry", "formation_width_m", float(m_fw.group(1)), "m", m_fw.group(0), chapter, page_no, "Text")

        m_cbr = RE_CBR.search(norm_text)
        if m_cbr:
            cbr_str = m_cbr.group(1) or m_cbr.group(2)
            if cbr_str:
                add_fact("pavement", "subgrade_cbr_pct", float(cbr_str), "%", m_cbr.group(0), chapter, page_no, "Text")

        m_msa = RE_MSA.search(norm_text)
        if m_msa:
            add_fact("pavement", "design_traffic_msa", float(m_msa.group(1)), "MSA", m_msa.group(0), chapter, page_no, "Text")

        m_cost = RE_COST_CRORE.search(norm_text)
        if m_cost:
            val_cr = float(m_cost.group(1).replace(",", ""))
            add_fact("boq", "reported_project_cost_crore", val_cr, "INR Crore", m_cost.group(0), chapter, page_no, "Text")

        # Crust layers (first non-None group from prefix or suffix capture)
        bc_m = RE_BC.search(norm_text)
        dbm_m = RE_DBM.search(norm_text)
        wmm_m = RE_WMM.search(norm_text)
        gsb_m = RE_GSB.search(norm_text)
        bc_v = (bc_m.group(1) or bc_m.group(2)) if bc_m else None
        dbm_v = (dbm_m.group(1) or dbm_m.group(2)) if dbm_m else None
        wmm_v = (wmm_m.group(1) or wmm_m.group(2)) if wmm_m else None
        gsb_v = (gsb_m.group(1) or gsb_m.group(2)) if gsb_m else None
        if bc_v:
            add_fact("pavement", "bc_thickness_mm", float(bc_v), "mm", bc_m.group(0), chapter, page_no, "Text")
        if dbm_v:
            add_fact("pavement", "dbm_thickness_mm", float(dbm_v), "mm", dbm_m.group(0), chapter, page_no, "Text")
        if wmm_v:
            add_fact("pavement", "wmm_thickness_mm", float(wmm_v), "mm", wmm_m.group(0), chapter, page_no, "Text")
        if gsb_v:
            add_fact("pavement", "gsb_thickness_mm", float(gsb_v), "mm", gsb_m.group(0), chapter, page_no, "Text")
        if bc_v and dbm_v and wmm_v and gsb_v:
            total_crust = float(bc_v) + float(dbm_v) + float(wmm_v) + float(gsb_v)
            add_fact(
                "pavement",
                "total_crust_thickness_mm",
                total_crust,
                "mm",
                f"BC {bc_v} + DBM {dbm_v} + WMM {wmm_v} + GSB {gsb_v} = {total_crust} mm",
                chapter,
                page_no,
                "Pavement Crust",
            )

        # Prose structures
        structures.extend(_extract_structures_from_text(text, filename, chapter, page_no))

    doc.close()

    # Layout-aware table extraction + AcroForm inspection with pdfplumber on non-huge PDFs
    if not is_large_drawing:
        try:
            with pdfplumber.open(str(path)) as pdf:
                # 1. Extract AcroForm fields if PDF contains fillable clearance/checklist forms
                try:
                    acro = pdf.doc.catalog.get("AcroForm")
                    if acro:
                        form_fields = resolve(resolve(acro).get("Fields", []))
                        def _walk_form(field_obj: Any, prefix: str = "") -> None:
                            rf = field_obj.resolve()
                            fname = ".".join(filter(None, [prefix, resolve_and_decode(rf.get("T")) if rf.get("T") else ""]))
                            if "Kids" in rf:
                                for kid in rf["Kids"]:
                                    _walk_form(kid, fname)
                            if ("T" in rf or "TU" in rf) and "V" in rf:
                                fval = resolve_and_decode(rf["V"])
                                if fval:
                                    add_fact("project_meta", f"form_{fname or 'field'}", str(fval), "", f"{fname}={fval}", doc_role, 1, "AcroForm")
                        for fld in form_fields:
                            _walk_form(fld)
                except Exception:
                    pass

                # 2. Extract tables only on candidate pages (cuts pdfplumber overhead 5-10x on long reports)
                target_pages = candidate_table_pages[:max_pages_for_tables]
                for p_idx in target_pages:
                    page = pdf.pages[p_idx]
                    page_no = p_idx + 1
                    try:
                        tables = page.extract_tables() or []
                        if not tables and doc_role.startswith("Schedule"):
                            tables = page.extract_tables(
                                {"vertical_strategy": "text", "horizontal_strategy": "text"}
                            ) or []
                        for t_idx, tbl in enumerate(tables, start=1):
                            extracted = _extract_structures_from_table(tbl, filename, doc_role, page_no, t_idx)
                            structures.extend(extracted)
                    finally:
                        # Explicitly flush pdfplumber page cache to release memory on multi-hundred-page DPRs
                        page.close()
        except Exception:
            # Keep PyMuPDF extraction intact even if pdfplumber hits an exotic PDF stream
            pass

    status = "Parsed"
    notes = ""
    if is_large_drawing and total_pages > page_limit:
        status = f"Parsed (Sampled {page_limit}/{total_pages} Drawing Sheets)"
        notes = f"Large CAD PDF ({size_mb} MB) bounded to {page_limit} sheets for memory safety"

    cov = DocumentCoverageRecord(
        filename=filename,
        filepath=str(path),
        doc_role=doc_role,
        file_ext=".pdf",
        file_size_mb=size_mb,
        total_units=total_pages,
        parsed_units=parsed_pages,
        unit_label="Pages",
        status=status,
        extraction_method="PyMuPDF + pdfplumber",
        notes=notes,
    )
    return cov, facts, structures, signals, "\n\n".join(preview_chunks)
