"""Unified parallel DPR ingestion pipeline across folders, ZIP archives, and multi-format files."""

from __future__ import annotations

import re
import shutil
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from src.extractors.aux_parsers import (
    parse_curve_report_excel,
    parse_kmz_alignment,
    parse_pptx_summary,
)
from src.extractors.boq_parser import CRORE_DIVISOR, parse_boq_workbook
from src.extractors.gad_extractor import extract_gad_dimensions
from src.extractors.pdf_parser import parse_pdf_document
from src.models import (
    BOQAuditSummary,
    CurveRecord,
    DocumentCoverageRecord,
    ExtractedFact,
    ParsedDPRBundle,
    StructureRecord,
)


SUPPORTED_EXTENSIONS = {".pdf", ".xlsx", ".xlsm", ".csv", ".pptx", ".kmz", ".png", ".jpg", ".jpeg"}

DPR_DOMAIN_KEYWORDS = [
    "nhai",
    "national highway",
    "chainage",
    "carriageway",
    "paved shoulder",
    "morth",
    "irc:sp",
    "irc:37",
    "irc:6",
    "schedule-a",
    "schedule-b",
    "schedule a",
    "schedule b",
    "bituminous",
    "granular sub-base",
    "wet mix macadam",
    "subgrade",
    "cbr",
    "major bridge",
    "minor bridge",
    "box culvert",
    "vehicular underpass",
    "superelevation",
    "general arrangement drawing",
    "typical cross section",
    "detailed project report",
    "bill of quantities",
    "abstract of cost",
]


def _is_ignored_system_file(path: Path) -> bool:
    if not path.is_file():
        return True
    if path.name.startswith(("~$", ".")):
        return True
    if "__MACOSX" in path.parts:
        return True
    return False


def _merge_boq_audits(audits: List[BOQAuditSummary]) -> BOQAuditSummary | None:
    if not audits:
        return None
    if len(audits) == 1:
        return audits[0]

    merged = BOQAuditSummary(
        source_files=[f for a in audits for f in a.source_files],
        total_sheets_audited=sum(a.total_sheets_audited for a in audits),
        total_line_items=sum(a.total_line_items for a in audits),
        computed_grand_total_inr=round(sum(a.computed_grand_total_inr for a in audits), 2),
        reported_abstract_total_inr=sum(a.reported_abstract_total_inr or 0.0 for a in audits) or None,
        row_arithmetic_errors=sum(a.row_arithmetic_errors for a in audits),
        duplicate_item_clusters=[c for a in audits for c in a.duplicate_item_clusters],
        sheet_summaries=[s for a in audits for s in a.sheet_summaries],
        flagged_rows=[r for a in audits for r in a.flagged_rows],
    )
    if merged.reported_abstract_total_inr is not None:
        merged.net_discrepancy_inr = round(merged.reported_abstract_total_inr - merged.computed_grand_total_inr, 2)
        merged.net_discrepancy_crore = round(merged.net_discrepancy_inr / CRORE_DIVISOR, 4)
    return merged


def _process_single_file(
    fpath: Path,
    use_ai_vision: bool,
    api_key: str,
) -> Dict[str, Any]:
    """Parses one file and returns a structured result dict (thread-safe)."""
    ext = fpath.suffix.lower()
    name_l = fpath.name.lower()
    size_mb = round(fpath.stat().st_size / (1024 * 1024), 2)
    result: Dict[str, Any] = {
        "coverage": None,
        "facts": [],
        "structures": [],
        "curves": [],
        "boq_audit": None,
        "signals": {},
        "gad_flag": False,
        "boq_flag": False,
        "preview": "",
        "filename": fpath.name,
    }

    if ext not in SUPPORTED_EXTENSIONS:
        result["coverage"] = DocumentCoverageRecord(
            filename=fpath.name,
            filepath=str(fpath),
            doc_role="Unsupported Format",
            file_ext=ext or "(none)",
            file_size_mb=size_mb,
            total_units=1,
            parsed_units=0,
            unit_label="Files",
            status="Skipped (Unsupported Format)",
            extraction_method="None",
            notes=f"Extension '{ext}' is not supported; expected PDF, XLSX, XLSM, CSV, PPTX, KMZ, or PNG/JPG.",
        )
        return result

    try:
        if ext == ".pdf":
            cov, pdf_facts, pdf_structs, sigs, preview = parse_pdf_document(fpath)
            result["coverage"] = cov
            result["facts"].extend(pdf_facts)
            result["structures"].extend(pdf_structs)
            result["signals"] = sigs
            result["preview"] = preview

            if any(k in name_l for k in ["gad", "tcs", "plan", "drawing", "furniture", "bridge", "cross section"]):
                gad_structs, gad_facts = extract_gad_dimensions(
                    fpath, use_ai_vision=use_ai_vision, api_key=api_key
                )
                result["structures"].extend(gad_structs)
                result["facts"].extend(gad_facts)
                if gad_structs or "gad" in name_l:
                    result["gad_flag"] = True

        elif ext in {".xlsx", ".xlsm", ".csv"}:
            if ext != ".csv" and ("curve" in name_l or "alignment" in name_l):
                cov, c_recs, c_facts = parse_curve_report_excel(fpath)
                result["coverage"] = cov
                result["curves"].extend(c_recs)
                result["facts"].extend(c_facts)
            else:
                cov, boq_audit, boq_facts = parse_boq_workbook(fpath)
                result["coverage"] = cov
                result["boq_audit"] = boq_audit
                result["facts"].extend(boq_facts)
                if boq_audit.total_line_items > 0 or boq_audit.reported_abstract_total_inr is not None:
                    result["boq_flag"] = True

        elif ext == ".pptx":
            cov, ppt_facts = parse_pptx_summary(fpath)
            result["coverage"] = cov
            result["facts"].extend(ppt_facts)

        elif ext == ".kmz":
            cov, kmz_facts = parse_kmz_alignment(fpath)
            result["coverage"] = cov
            result["facts"].extend(kmz_facts)

        elif ext in {".png", ".jpg", ".jpeg"}:
            gad_structs, gad_facts = extract_gad_dimensions(fpath, use_ai_vision=use_ai_vision, api_key=api_key)
            result["structures"].extend(gad_structs)
            result["facts"].extend(gad_facts)
            if gad_structs or gad_facts:
                result["gad_flag"] = True
                result["coverage"] = DocumentCoverageRecord(
                    filename=fpath.name,
                    filepath=str(fpath),
                    doc_role="Drawing Image",
                    file_ext=ext,
                    file_size_mb=size_mb,
                    total_units=1,
                    parsed_units=1,
                    unit_label="Drawings",
                    status="Parsed",
                    extraction_method="Gemini Vision" if use_ai_vision and api_key else "Image Metadata",
                    notes=f"{len(gad_structs)} structure dimension(s) extracted",
                )
            else:
                result["coverage"] = DocumentCoverageRecord(
                    filename=fpath.name,
                    filepath=str(fpath),
                    doc_role="Unverified Image",
                    file_ext=ext,
                    file_size_mb=size_mb,
                    total_units=1,
                    parsed_units=0,
                    unit_label="Drawings",
                    status="Skipped (No DPR Dimensions Extracted)",
                    extraction_method="Image Gate",
                    notes="No drawing dimensions extracted in offline mode; upload vector CAD PDF or enable Vision-AI.",
                )
    except Exception as exc:
        result["coverage"] = DocumentCoverageRecord(
            filename=fpath.name,
            filepath=str(fpath),
            doc_role="Parse Error",
            file_ext=ext,
            file_size_mb=size_mb,
            total_units=1,
            parsed_units=0,
            unit_label="Files",
            status="Error",
            notes=str(exc)[:180],
        )
    return result


def _assess_dpr_relevance(
    coverage: List[DocumentCoverageRecord],
    facts: List[ExtractedFact],
    structures: List[StructureRecord],
    curves: List[CurveRecord],
    boq_audit: BOQAuditSummary | None,
    raw_previews: Dict[str, str],
) -> tuple[bool, float, str, List[str]]:
    """Checks whether the ingested package actually contains Highway DPR data."""
    parsed_recs = [c for c in coverage if not c.status.startswith(("Skipped", "Error"))]
    if not parsed_recs:
        skipped_names = ", ".join(f"{c.filename} ({c.status})" for c in coverage[:5])
        msg = (
            f"No supported DPR documents could be parsed ({len(coverage)} file(s) checked: {skipped_names or 'empty input'}). "
            "Upload National Highway DPR PDFs, Technical Schedules, BOQ Excel (.xlsx), Curve Reports, or GAD drawings."
        )
        return False, 0.0, msg, []

    combined_text = "\n".join(raw_previews.values()).lower()
    combined_text += " " + " ".join(c.filename.lower() for c in parsed_recs)
    if boq_audit:
        combined_text += " " + " ".join(s.sheet_name.lower() for s in boq_audit.sheet_summaries)

    hits = [kw for kw in DPR_DOMAIN_KEYWORDS if re.search(rf"\b{re.escape(kw)}", combined_text)]
    has_structured_dpr = (
        len(structures) > 0
        or len(curves) > 0
        or (boq_audit is not None and boq_audit.total_line_items > 0)
        or len([f for f in facts if f.metric != "highway_id"]) >= 2
    )

    score = min(1.0, round((len(hits) * 0.12) + (0.45 if has_structured_dpr else 0.0), 2))
    if not has_structured_dpr and len(hits) < 2:
        msg = (
            f"Uploaded files ({', '.join(c.filename for c in parsed_recs[:5])}) do not appear to be a National Highway DPR package "
            f"(0 highway structures/curves/BOQ items extracted and only {len(hits)} DPR domain terms matched). "
            "Verify that you uploaded the correct DPR folder or archive."
        )
        return False, score, msg, hits

    return True, score, "", hits


def ingest_dpr_paths(
    paths: Iterable[str | Path],
    project_name: str = "NHAI DPR Appraisal Package",
    use_ai_vision: bool = False,
    api_key: str = "",
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
) -> ParsedDPRBundle:
    """Ingests files, directories, and .zip archives in parallel into a ParsedDPRBundle."""
    discovered_files: List[Path] = []
    seen_resolved: set[Path] = set()
    temp_zip_dirs: List[Path] = []
    zip_errors: List[DocumentCoverageRecord] = []

    try:
        for p in paths:
            path = Path(p)
            if not path.exists():
                continue
            if path.is_dir():
                for child in sorted(path.rglob("*")):
                    if not _is_ignored_system_file(child):
                        res = child.resolve()
                        if res not in seen_resolved:
                            seen_resolved.add(res)
                            discovered_files.append(child)
            elif path.is_file():
                if path.suffix.lower() == ".zip":
                    extract_dir = Path(tempfile.mkdtemp(prefix=f"dpr_zip_{path.stem}_"))
                    temp_zip_dirs.append(extract_dir)
                    try:
                        with zipfile.ZipFile(str(path), "r") as zf:
                            for member in zf.infolist():
                                if member.is_dir():
                                    continue
                                rel = Path(member.filename)
                                if rel.is_absolute() or ".." in rel.parts:
                                    continue
                                zf.extract(member, str(extract_dir))
                        extracted_any = False
                        for child in sorted(extract_dir.rglob("*")):
                            if not _is_ignored_system_file(child):
                                res = child.resolve()
                                if res not in seen_resolved:
                                    seen_resolved.add(res)
                                    discovered_files.append(child)
                                    extracted_any = True
                        if not extracted_any:
                            zip_errors.append(
                                DocumentCoverageRecord(
                                    filename=path.name,
                                    filepath=str(path),
                                    doc_role="Empty Archive",
                                    file_ext=".zip",
                                    file_size_mb=round(path.stat().st_size / (1024 * 1024), 2),
                                    total_units=0,
                                    parsed_units=0,
                                    unit_label="Files",
                                    status="Skipped (Empty ZIP)",
                                    notes="ZIP archive contained no files.",
                                )
                            )
                    except Exception as exc:
                        zip_errors.append(
                            DocumentCoverageRecord(
                                filename=path.name,
                                filepath=str(path),
                                doc_role="Corrupt Archive",
                                file_ext=".zip",
                                file_size_mb=round(path.stat().st_size / (1024 * 1024), 2),
                                total_units=1,
                                parsed_units=0,
                                unit_label="Files",
                                status="Error",
                                notes=f"Failed to read ZIP: {exc}",
                            )
                        )
                elif not _is_ignored_system_file(path):
                    res = path.resolve()
                    if res not in seen_resolved:
                        seen_resolved.add(res)
                        discovered_files.append(path)

        coverage: List[DocumentCoverageRecord] = list(zip_errors)
        facts: List[ExtractedFact] = []
        structures: List[StructureRecord] = []
        curves: List[CurveRecord] = []
        boq_audits: List[BOQAuditSummary] = []
        raw_previews: Dict[str, str] = {}

        completeness_flags: Dict[str, Dict[str, Any]] = {
            "geotech": {"label": "Geotechnical & Borehole Investigation", "present": False, "evidence": []},
            "hydrology": {"label": "Hydrological Study & HFL Data", "present": False, "evidence": []},
            "traffic_survey": {"label": "Classified Traffic Volume Survey (AADT/PCU)", "present": False, "evidence": []},
            "road_safety_audit": {"label": "Stage-1/2 Road Safety Audit (RSA)", "present": False, "evidence": []},
            "environmental_clearance": {"label": "Environmental / Forest Clearance Status", "present": False, "evidence": []},
            "utility_shifting": {"label": "Utility Shifting Estimates & Plans", "present": False, "evidence": []},
            "gad_included": {"label": "General Arrangement Drawings (GADs)", "present": False, "evidence": []},
            "boq_included": {"label": "Item-Wise BOQ & Abstract of Cost", "present": False, "evidence": []},
        }

        total_files = len(discovered_files)
        if total_files > 0:
            max_workers = min(6, total_files)
            ordered_results: List[Optional[Dict[str, Any]]] = [None] * total_files
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                future_map = {
                    pool.submit(_process_single_file, fpath, use_ai_vision, api_key): idx
                    for idx, fpath in enumerate(discovered_files)
                }
                done_cnt = 0
                for fut in as_completed(future_map):
                    idx = future_map[fut]
                    res = fut.result()
                    ordered_results[idx] = res
                    done_cnt += 1
                    if progress_callback is not None:
                        progress_callback(done_cnt, total_files, res["filename"])

            for res in ordered_results:
                if res is None:
                    continue
                if res["coverage"] is not None:
                    coverage.append(res["coverage"])
                facts.extend(res["facts"])
                structures.extend(res["structures"])
                curves.extend(res["curves"])
                if res["boq_audit"] is not None:
                    boq_audits.append(res["boq_audit"])
                if res["preview"]:
                    raw_previews[res["filename"]] = res["preview"]

                for key, is_present in res["signals"].items():
                    if is_present and key in completeness_flags:
                        completeness_flags[key]["present"] = True
                        completeness_flags[key]["evidence"].append(res["filename"])
                if res["gad_flag"]:
                    completeness_flags["gad_included"]["present"] = True
                    if res["filename"] not in completeness_flags["gad_included"]["evidence"]:
                        completeness_flags["gad_included"]["evidence"].append(res["filename"])
                if res["boq_flag"]:
                    completeness_flags["boq_included"]["present"] = True
                    if res["filename"] not in completeness_flags["boq_included"]["evidence"]:
                        completeness_flags["boq_included"]["evidence"].append(res["filename"])

        merged_boq = _merge_boq_audits(boq_audits)
        is_valid_dpr, rel_score, rel_msg, rel_hits = _assess_dpr_relevance(
            coverage, facts, structures, curves, merged_boq, raw_previews
        )

        highway_facts = [f.value for f in facts if f.metric == "highway_id"]
        highway_id = str(highway_facts[0]) if highway_facts else "NH-TBD"

        return ParsedDPRBundle(
            project_name=project_name,
            highway_id=highway_id,
            is_valid_dpr=is_valid_dpr,
            domain_relevance_score=rel_score,
            domain_validation_message=rel_msg,
            domain_signals_found=rel_hits,
            coverage=coverage,
            facts=facts,
            structures=structures,
            curves=curves,
            boq_audit=merged_boq,
            completeness_flags=completeness_flags,
            raw_texts_preview=raw_previews,
        )
    finally:
        for zdir in temp_zip_dirs:
            shutil.rmtree(zdir, ignore_errors=True)
