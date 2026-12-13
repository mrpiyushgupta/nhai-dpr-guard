"""General Arrangement Drawing (GAD) & Typical Cross Section (TCS) Extractor.

Combines:
1. PyMuPDF vector/CAD text layer & title-block parsing (fast, deterministic)
2. Optional pytesseract OCR fallback for scanned drawing sheets
3. Optional Gemini Vision-LLM structured JSON extraction hook (when enabled by officer)
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pymupdf as fitz  # PyMuPDF
from PIL import Image

from src.extractors.pdf_parser import parse_chainage_km
from src.models import ExtractedFact, StructureRecord


RE_DRG_NO = re.compile(r"(?:DRG\.?\s*NO\.?|DRAWING\s*(?:NO\.?|ID)|GAD\s*NO\.?)\s*[:=-]?\s*([A-Z0-9/_-]{3,30})", re.IGNORECASE)
RE_SPAN = re.compile(r"(?:SPAN(?:\s*ARRANGEMENT)?|CLEAR\s*SPAN)\s*[:=-]?\s*(?:(\d+)\s*[x×]\s*)?(\d{1,3}(?:\.\d{1,2})?)\s*m", re.IGNORECASE)
RE_CW = re.compile(r"(?:CARRIAGEWAY\s*WIDTH|CLEAR\s*ROADWAY|DECK\s*WIDTH|OVERALL\s*WIDTH)\s*[:=-]?\s*(\d{1,2}(?:\.\d{1,2})?)\s*m", re.IGNORECASE)
RE_SKEW = re.compile(r"(?:SKEW\s*ANGLE|SKEW)\s*[:=-]?\s*(\d{1,2}(?:\.\d{1,2})?)\s*(?:°|deg|degrees)?", re.IGNORECASE)
RE_VC = re.compile(r"(?:VERTICAL\s*CLEARANCE|MIN\.?\s*CLEARANCE|V\.?C\.?)\s*[:=-]?\s*(\d{1,2}(?:\.\d{1,2})?)\s*m", re.IGNORECASE)
RE_CH = re.compile(r"(?:CHAINAGE|CH\.?|KM)\s*[:=-]?\s*(\d{1,3}(?:\+\d{3}|\.\d{3}))", re.IGNORECASE)
RE_STR_ID = re.compile(r"\b((?:BR|MJB|MNB|ROB|RUB|VUP|LVUP|SVUP)[-\s]?\d{1,3})\b", re.IGNORECASE)


def _try_ocr_page(page: fitz.Page) -> str:
    try:
        import pytesseract
    except ImportError:
        return ""
    try:
        pix = page.get_pixmap(dpi=150)
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        return pytesseract.image_to_string(img) or ""
    except Exception:
        return ""


def _try_gemini_vision_gad(page_bytes: bytes, filename: str, page_no: int, api_key: str) -> Optional[Dict[str, Any]]:
    """Optional Vision-LLM hook using google-genai SDK for rasterized GADs."""
    if not api_key:
        return None
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        prompt = (
            "You are inspecting an Indian National Highway (NHAI) General Arrangement Drawing (GAD) or Typical Cross Section (TCS). "
            "Extract ONLY values explicitly printed in the drawing. Return valid JSON with keys: "
            "drawing_id, structure_id, structure_type, chainage_raw, span_length_m, carriageway_width_m, "
            "skew_angle_deg, vertical_clearance_m, formation_width_m. Use null if not visible."
        )
        response = client.models.generate_content(
            model=os.environ.get("GEMINI_MODEL", "gemini-2.5-flash"),
            contents=[
                types.Part.from_bytes(data=page_bytes, mime_type="image/png"),
                prompt,
            ],
            config=types.GenerateContentConfig(
                temperature=0.0,
                response_mime_type="application/json",
            ),
        )
        raw = response.text or "{}"
        return json.loads(raw)
    except Exception:
        return None


def extract_gad_dimensions(
    filepath: str | Path,
    use_ai_vision: bool = False,
    api_key: str = "",
    max_pages: int = 12,
) -> Tuple[List[StructureRecord], List[ExtractedFact]]:
    """Extracts bridge/culvert/cross-section dimensions from GAD/TCS PDFs or images."""
    path = Path(filepath)
    filename = path.name
    structures: List[StructureRecord] = []
    facts: List[ExtractedFact] = []

    if path.suffix.lower() in {".png", ".jpg", ".jpeg"}:
        if use_ai_vision and api_key:
            data = _try_gemini_vision_gad(path.read_bytes(), filename, 1, api_key)
            if data:
                structures.append(
                    StructureRecord(
                        structure_id=str(data.get("structure_id") or data.get("drawing_id") or path.stem),
                        structure_type=str(data.get("structure_type") or "Bridge / Structure"),
                        chainage_km=parse_chainage_km(str(data.get("chainage_raw") or "")) if data.get("chainage_raw") else None,
                        chainage_raw=str(data.get("chainage_raw") or ""),
                        span_length_m=data.get("span_length_m"),
                        carriageway_width_m=data.get("carriageway_width_m"),
                        skew_angle_deg=data.get("skew_angle_deg"),
                        vertical_clearance_m=data.get("vertical_clearance_m"),
                        source_file=filename,
                        chapter_or_sheet="GAD Drawing (Vision-AI)",
                        page_no="1",
                        table_or_drawing_id=str(data.get("drawing_id") or filename),
                    )
                )
        return structures, facts

    doc = fitz.open(str(path))
    for p_idx in range(min(len(doc), max_pages)):
        page = doc[p_idx]
        page_no = p_idx + 1
        text = page.get_text("text") or ""
        method = "PyMuPDF CAD Vector Text"

        if len(text.strip()) < 40:
            ocr_text = _try_ocr_page(page)
            if ocr_text.strip():
                text = ocr_text
                method = "pytesseract OCR"

        if not text.strip() and use_ai_vision and api_key:
            pix = page.get_pixmap(dpi=150)
            vdata = _try_gemini_vision_gad(pix.tobytes("png"), filename, page_no, api_key)
            if vdata:
                drg_id = str(vdata.get("drawing_id") or f"GAD-P{page_no}")
                structures.append(
                    StructureRecord(
                        structure_id=str(vdata.get("structure_id") or drg_id),
                        structure_type=str(vdata.get("structure_type") or "Bridge / Structure"),
                        chainage_km=parse_chainage_km(str(vdata.get("chainage_raw") or "")) if vdata.get("chainage_raw") else None,
                        chainage_raw=str(vdata.get("chainage_raw") or ""),
                        span_length_m=vdata.get("span_length_m"),
                        carriageway_width_m=vdata.get("carriageway_width_m"),
                        skew_angle_deg=vdata.get("skew_angle_deg"),
                        vertical_clearance_m=vdata.get("vertical_clearance_m"),
                        source_file=filename,
                        chapter_or_sheet="GAD Drawing (Vision-LLM)",
                        page_no=str(page_no),
                        table_or_drawing_id=drg_id,
                    )
                )
                continue

        if not text.strip():
            continue

        drg_m = RE_DRG_NO.search(text)
        drg_id = drg_m.group(1) if drg_m else f"DRG-P{page_no}"

        str_m = RE_STR_ID.search(text)
        s_id = str_m.group(1).upper().replace(" ", "-") if str_m else drg_id

        ch_m = RE_CH.search(text)
        ch_raw = ch_m.group(1) if ch_m else ""
        ch_km = parse_chainage_km(ch_raw) if ch_raw else None

        span_m = RE_SPAN.search(text)
        span_len = float(span_m.group(2)) if span_m else None
        span_arr = span_m.group(0) if span_m else ""

        cw_m = RE_CW.search(text)
        cw_val = float(cw_m.group(1)) if cw_m else None

        skew_m = RE_SKEW.search(text)
        skew_val = float(skew_m.group(1)) if skew_m else None

        vc_m = RE_VC.search(text)
        vc_val = float(vc_m.group(1)) if vc_m else None

        s_type = "Bridge / Structure"
        t_l = text.lower()
        for label in ["Major Bridge", "Minor Bridge", "ROB", "RUB", "VUP", "LVUP", "Box Culvert", "TCS"]:
            if label.lower() in t_l:
                s_type = label
                break

        if any(v is not None for v in (span_len, cw_val, skew_val, vc_val)) and s_type != "TCS":
            structures.append(
                StructureRecord(
                    structure_id=s_id,
                    structure_type=s_type,
                    chainage_km=ch_km,
                    chainage_raw=ch_raw,
                    span_arrangement=span_arr,
                    span_length_m=span_len,
                    carriageway_width_m=cw_val,
                    skew_angle_deg=skew_val,
                    vertical_clearance_m=vc_val,
                    source_file=filename,
                    chapter_or_sheet="GAD Drawing",
                    page_no=str(page_no),
                    table_or_drawing_id=drg_id,
                )
            )

        # Emit road carriageway width fact only for TCS / cross-section drawings (not bridge decks)
        if cw_val is not None and (s_type == "TCS" or "tcs" in filename.lower() or "cross section" in t_l):
            facts.append(
                ExtractedFact(
                    fact_id=f"GAD-{len(facts)+1:04d}",
                    domain="geometry",
                    metric="carriageway_width_m",
                    value=cw_val,
                    unit="m",
                    raw_snippet=cw_m.group(0) if cw_m else "",
                    source_file=filename,
                    chapter_or_sheet="Drawing Title/Layer",
                    page_no=str(page_no),
                    table_or_drawing_id=drg_id,
                    extraction_method=method,
                )
            )

    doc.close()
    return structures, facts
