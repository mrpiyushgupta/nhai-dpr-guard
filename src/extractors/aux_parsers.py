"""Auxiliary extractors for Highway Curve Reports (.xlsx), PATSC PPTX (.pptx), and KMZ Alignment (.kmz)."""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import List, Optional, Tuple

import openpyxl
from pptx import Presentation

from src.extractors.boq_parser import _to_float
from src.extractors.pdf_parser import RE_COST_CRORE, RE_LENGTH_KM, parse_chainage_km
from src.models import CurveRecord, DocumentCoverageRecord, ExtractedFact


def parse_curve_report_excel(
    filepath: str | Path,
) -> Tuple[DocumentCoverageRecord, List[CurveRecord], List[ExtractedFact]]:
    """Extracts horizontal curve radius, design speed, and superelevation from Curve Report Excel."""
    path = Path(filepath)
    filename = path.name
    size_mb = round(path.stat().st_size / (1024 * 1024), 2)

    wb = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
    curves: List[CurveRecord] = []
    facts: List[ExtractedFact] = []

    for s_name in wb.sheetnames:
        ws = wb[s_name]
        header_row_idx: Optional[int] = None
        col_map: dict[str, int] = {}

        for r_idx, row in enumerate(ws.iter_rows(min_row=1, max_row=30, values_only=True), start=1):
            cells = [str(c or "").strip().lower() for c in row[:20]]
            joined = " ".join(cells)
            if "radius" in joined and any(k in joined for k in ["curve", "chainage", "hip", "pi", "speed"]):
                header_row_idx = r_idx
                for c_idx, h in enumerate(cells):
                    if any(k in h for k in ["curve", "hip", "pi no", "sr"]) and "id" not in col_map:
                        col_map["id"] = c_idx
                    elif "radius" in h and "radius" not in col_map:
                        col_map["radius"] = c_idx
                    elif "speed" in h and "speed" not in col_map:
                        col_map["speed"] = c_idx
                    elif ("superelevation" in h or "super" in h or h == "e%") and "se" not in col_map:
                        col_map["se"] = c_idx
                    elif "transition" in h and "trans" not in col_map:
                        col_map["trans"] = c_idx
                    elif ("from" in h or "start" in h or "chainage" in h) and "ch_from" not in col_map:
                        col_map["ch_from"] = c_idx
                    elif ("to" in h or "end" in h) and "ch_to" not in col_map:
                        col_map["ch_to"] = c_idx
                break

        if header_row_idx is None or "radius" not in col_map:
            continue

        for r_idx, row in enumerate(ws.iter_rows(min_row=header_row_idx + 1, values_only=True), start=header_row_idx + 1):
            radius = _to_float(row[col_map["radius"]]) if col_map["radius"] < len(row) else None
            if radius is None or radius <= 0 or radius > 50000:
                continue

            cid = str(row[col_map["id"]] or f"C-{r_idx}") if "id" in col_map and col_map["id"] < len(row) else f"C-{r_idx}"
            speed = None
            if "speed" in col_map and col_map["speed"] < len(row):
                raw_spd = row[col_map["speed"]]
                speed = _to_float(raw_spd)
                if speed is None and raw_spd is not None:
                    m_sp = re.search(r"(\d{2,3}(?:\.\d+)?)", str(raw_spd))
                    if m_sp:
                        speed = float(m_sp.group(1))
            se = _to_float(row[col_map["se"]]) if "se" in col_map and col_map["se"] < len(row) else None
            trans = _to_float(row[col_map["trans"]]) if "trans" in col_map and col_map["trans"] < len(row) else None
            ch1_raw = str(row[col_map["ch_from"]] or "") if "ch_from" in col_map and col_map["ch_from"] < len(row) else ""
            ch2_raw = str(row[col_map["ch_to"]] or "") if "ch_to" in col_map and col_map["ch_to"] < len(row) else ""

            curves.append(
                CurveRecord(
                    curve_id=cid.strip(),
                    chainage_from_km=parse_chainage_km(ch1_raw) if ch1_raw else None,
                    chainage_to_km=parse_chainage_km(ch2_raw) if ch2_raw else None,
                    radius_m=radius,
                    design_speed_kmph=speed,
                    superelevation_pct=se,
                    transition_length_m=trans,
                    source_file=filename,
                    sheet_name=s_name,
                    row_no=r_idx,
                )
            )

    if curves:
        min_curve = min(curves, key=lambda c: c.radius_m or 999999.0)
        facts.append(
            ExtractedFact(
                fact_id="CURVE-MIN-001",
                domain="geometry",
                metric="min_curve_radius_m",
                value=min_curve.radius_m,
                unit="m",
                raw_snippet=f"Curve {min_curve.curve_id} radius = {min_curve.radius_m} m",
                source_file=filename,
                chapter_or_sheet=min_curve.sheet_name,
                page_no=f"Row {min_curve.row_no}",
                table_or_drawing_id=f"Curve {min_curve.curve_id}",
                extraction_method="openpyxl",
            )
        )
        se_vals = [c for c in curves if c.superelevation_pct is not None]
        if se_vals:
            max_se = max(se_vals, key=lambda c: c.superelevation_pct or 0.0)
            facts.append(
                ExtractedFact(
                    fact_id="CURVE-SE-001",
                    domain="geometry",
                    metric="max_superelevation_pct",
                    value=max_se.superelevation_pct,
                    unit="%",
                    raw_snippet=f"Curve {max_se.curve_id} superelevation = {max_se.superelevation_pct}%",
                    source_file=filename,
                    chapter_or_sheet=max_se.sheet_name,
                    page_no=f"Row {max_se.row_no}",
                    table_or_drawing_id=f"Curve {max_se.curve_id}",
                    extraction_method="openpyxl",
                )
            )

    cov = DocumentCoverageRecord(
        filename=filename,
        filepath=str(path),
        doc_role="Geometric Curve Report",
        file_ext=path.suffix.lower(),
        file_size_mb=size_mb,
        total_units=len(wb.sheetnames),
        parsed_units=len(wb.sheetnames),
        unit_label="Sheets",
        status="Parsed",
        extraction_method="openpyxl",
        notes=f"{len(curves)} horizontal curves extracted",
    )
    wb.close()
    return cov, curves, facts


def parse_pptx_summary(filepath: str | Path) -> Tuple[DocumentCoverageRecord, List[ExtractedFact]]:
    """Extracts project length, cost, and key parameters from PATSC PPTX decks."""
    path = Path(filepath)
    filename = path.name
    size_mb = round(path.stat().st_size / (1024 * 1024), 2)
    prs = Presentation(str(path))
    facts: List[ExtractedFact] = []

    for s_idx, slide in enumerate(prs.slides, start=1):
        texts: List[str] = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                texts.append(shape.text_frame.text)
            if shape.has_table:
                for row in shape.table.rows:
                    texts.append(" ".join(c.text.strip() for c in row.cells))
        slide_text = "\n".join(texts)

        m_len = RE_LENGTH_KM.search(slide_text)
        if m_len:
            val = float(m_len.group(1))
            if 0.5 <= val <= 1000.0:
                facts.append(
                    ExtractedFact(
                        fact_id=f"PPTX-LEN-{s_idx:03d}",
                        domain="chainage",
                        metric="project_length_km",
                        value=val,
                        unit="km",
                        raw_snippet=m_len.group(0),
                        source_file=filename,
                        chapter_or_sheet="PATSC Presentation",
                        page_no=str(s_idx),
                        table_or_drawing_id=f"Slide {s_idx}",
                        extraction_method="python-pptx",
                    )
                )

        m_cost = RE_COST_CRORE.search(slide_text)
        if m_cost:
            val_cr = float(m_cost.group(1).replace(",", ""))
            facts.append(
                ExtractedFact(
                    fact_id=f"PPTX-COST-{s_idx:03d}",
                    domain="boq",
                    metric="reported_project_cost_crore",
                    value=val_cr,
                    unit="INR Crore",
                    raw_snippet=m_cost.group(0),
                    source_file=filename,
                    chapter_or_sheet="PATSC Presentation",
                    page_no=str(s_idx),
                    table_or_drawing_id=f"Slide {s_idx}",
                    extraction_method="python-pptx",
                )
            )

    cov = DocumentCoverageRecord(
        filename=filename,
        filepath=str(path),
        doc_role="PATSC Appraisal PPT",
        file_ext=".pptx",
        file_size_mb=size_mb,
        total_units=len(prs.slides),
        parsed_units=len(prs.slides),
        unit_label="Slides",
        status="Parsed",
        extraction_method="python-pptx",
        notes=f"{len(facts)} executive metrics extracted",
    )
    return cov, facts


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0088
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def parse_kmz_alignment(filepath: str | Path) -> Tuple[DocumentCoverageRecord, List[ExtractedFact]]:
    """Parses KMZ alignment polyline coordinates to compute true GIS alignment length."""
    path = Path(filepath)
    filename = path.name
    size_mb = round(path.stat().st_size / (1024 * 1024), 2)
    facts: List[ExtractedFact] = []
    kml_count = 0
    longest_km = 0.0

    with zipfile.ZipFile(str(path), "r") as zf:
        for member in zf.namelist():
            if not member.lower().endswith(".kml"):
                continue
            kml_count += 1
            xml_bytes = zf.read(member)
            root = ET.fromstring(xml_bytes)
            for elem in root.iter():
                if elem.tag.lower().endswith("coordinates") and elem.text:
                    pts: List[Tuple[float, float]] = []
                    for tok in elem.text.strip().split():
                        parts = tok.split(",")
                        if len(parts) >= 2:
                            try:
                                lon, lat = float(parts[0]), float(parts[1])
                                pts.append((lat, lon))
                            except ValueError:
                                pass
                    if len(pts) >= 2:
                        # Filter out non-geographic / out-of-range coordinates
                        valid_pts = [(la, lo) for (la, lo) in pts if -90.0 <= la <= 90.0 and -180.0 <= lo <= 180.0]
                        if len(valid_pts) >= 2:
                            dist = sum(
                                _haversine_km(valid_pts[i][0], valid_pts[i][1], valid_pts[i + 1][0], valid_pts[i + 1][1])
                                for i in range(len(valid_pts) - 1)
                            )
                            # Realistic single DPR highway corridor length bound (0.1 km to 500 km)
                            if 0.1 <= dist <= 500.0 and dist > longest_km:
                                longest_km = dist

    if longest_km > 0.1:
        facts.append(
            ExtractedFact(
                fact_id="KMZ-LEN-001",
                domain="chainage",
                metric="project_length_km",
                value=round(longest_km, 3),
                unit="km",
                raw_snippet=f"Computed geodesic polyline length from KML coordinates = {longest_km:.3f} km",
                source_file=filename,
                chapter_or_sheet="KML Alignment",
                page_no="1",
                table_or_drawing_id="Centerline Polyline",
                extraction_method="KMZ/KML Haversine",
            )
        )

    cov = DocumentCoverageRecord(
        filename=filename,
        filepath=str(path),
        doc_role="GIS Alignment (KMZ)",
        file_ext=".kmz",
        file_size_mb=size_mb,
        total_units=max(1, kml_count),
        parsed_units=max(1, kml_count),
        unit_label="KML Layers",
        status="Parsed",
        extraction_method="zipfile + XML KML",
        notes=f"Alignment length: {longest_km:.2f} km" if longest_km > 0 else "No polyline coordinates",
    )
    return cov, facts
