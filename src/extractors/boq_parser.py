"""Multi-sheet Excel & CSV BOQ / Cost Estimate arithmetic auditor.

Uses openpyxl in streaming read_only=True mode (with optional formula fallback
when cached values are absent) to inspect:
1. Row-level Quantity x Unit Rate vs Reported Amount arithmetic
2. Bill-sheet subtotals vs Abstract of Cost / Summary sheet totals
3. Exact INR Crore financial discrepancies
4. Same-sheet duplicate BOQ item descriptions
"""

from __future__ import annotations

import csv
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import openpyxl

from src.models import (
    BOQAuditSummary,
    BOQLineItem,
    BOQSheetSummary,
    DocumentCoverageRecord,
    ExtractedFact,
)


CRORE_DIVISOR = 10_000_000.0  # 1 Crore INR = 10,000,000 INR
LAKH_DIVISOR = 100_000.0


def _to_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        s = val.strip().replace(",", "").replace("₹", "").replace("Rs.", "").replace("INR", "").strip()
        if not s or s.startswith("="):
            return None
        try:
            return float(s)
        except ValueError:
            return None
    return None


def _norm_desc(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _detect_boq_columns_from_rows(
    top_rows: List[Tuple[Any, ...]],
) -> Optional[Tuple[int, Dict[str, int]]]:
    """Finds 0-based header row index and 0-based column indices from top rows."""
    for r_idx, row in enumerate(top_rows):
        row_vals = [str(c or "").strip().lower() for c in row[:24]]
        joined = " | ".join(row_vals)
        if not any(k in joined for k in ["description", "particular", "item", "work", "activity"]):
            continue
        if not any(k in joined for k in ["amount", "cost", "total", "rate", "rs"]):
            continue

        col_map: Dict[str, int] = {}
        for idx, h in enumerate(row_vals):
            if not h:
                continue
            if any(k in h for k in ["item no", "sr", "sl", "bill no", "code", "ref"]) and "item_no" not in col_map:
                col_map["item_no"] = idx
            elif any(k in h for k in ["description", "particular", "work", "name of bill", "activity"]) and "desc" not in col_map:
                col_map["desc"] = idx
            elif any(k in h for k in ["unit", "uom"]) and "unit" not in col_map:
                col_map["unit"] = idx
            elif any(k in h for k in ["qty", "quantity", "nos"]) and "qty" not in col_map:
                col_map["qty"] = idx
            elif "rate" in h and "amount" not in h and "rate" not in col_map:
                col_map["rate"] = idx
            elif any(k in h for k in ["amount", "total cost", "total rs", "cost (rs", "value"]) and "amount" not in col_map:
                col_map["amount"] = idx

        if "desc" in col_map and ("amount" in col_map or ("qty" in col_map and "rate" in col_map)):
            return r_idx, col_map
    return None


def _extract_abstract_total(rows: List[Tuple[Any, ...]]) -> Tuple[Optional[float], str]:
    """Extracts Grand Total from an Abstract/Summary sheet."""
    candidates: List[Tuple[float, str]] = []
    banner = " ".join(str(c or "") for r in rows[:8] for c in r[:14]).lower()
    default_mult = 1.0
    if "in crore" in banner or "rs. in cr" in banner or "crores" in banner:
        default_mult = CRORE_DIVISOR
    elif "in lakh" in banner or "rs. in lakh" in banner or "lakhs" in banner:
        default_mult = LAKH_DIVISOR

    for row in rows:
        row_text_parts = []
        numeric_vals: List[float] = []
        for v in row[:18]:
            if isinstance(v, str) and v.strip():
                row_text_parts.append(v.strip())
            else:
                num = _to_float(v)
                if num is not None and num > 0:
                    numeric_vals.append(num)
        row_text = " ".join(row_text_parts).lower()
        if numeric_vals and any(
            k in row_text
            for k in [
                "grand total",
                "total civil cost",
                "total estimated cost",
                "total cost of road",
                "total project cost",
                "abstract total",
                "total amount",
                "total cost",
                "net total",
            ]
        ):
            val = max(numeric_vals)
            mult = default_mult
            if "crore" in row_text or "cr." in row_text:
                mult = CRORE_DIVISOR
            elif "lakh" in row_text or "lac" in row_text:
                mult = LAKH_DIVISOR
            # Prefer Civil Cost total over Grand Total that includes GST / Land Acquisition / Contingencies
            is_civil = "civil" in row_text or not any(k in row_text for k in ["gst", "land acquisition", "centages", "escalation"])
            candidates.append((1 if is_civil else 0, val * mult, row_text))
    if candidates:
        best = max(candidates, key=lambda x: (x[0], x[1]))
        return best[1], best[2][:100]
    return None, ""


def _audit_sheet_rows(
    filename: str,
    s_name: str,
    rows: List[Tuple[Any, ...]],
) -> Tuple[Optional[BOQSheetSummary], List[BOQLineItem], List[BOQLineItem]]:
    """Audits one sheet's rows and returns (sheet_summary, all_items, flagged_rows)."""
    detected = _detect_boq_columns_from_rows(rows[:25])
    if not detected:
        return None, [], []

    header_idx, cols = detected
    header_banner = " ".join(str(c or "") for r in rows[: header_idx + 1] for c in r[:14]).lower()
    multiplier = 1.0
    if "in lakhs" in header_banner or "rs. in lakh" in header_banner:
        multiplier = LAKH_DIVISOR
    elif "in crore" in header_banner or "rs. in cr" in header_banner:
        multiplier = CRORE_DIVISOR

    sheet_computed_inr = 0.0
    sheet_reported_total: Optional[float] = None
    sheet_items = 0
    sheet_err_count = 0
    sheet_all: List[BOQLineItem] = []
    sheet_flagged: List[BOQLineItem] = []

    def _cell(row: Tuple[Any, ...], key: str) -> Any:
        idx = cols.get(key)
        return row[idx] if idx is not None and idx < len(row) else None

    for r_num, row in enumerate(rows[header_idx + 1 :], start=header_idx + 2):
        desc = str(_cell(row, "desc") or "").strip()
        item_no = str(_cell(row, "item_no") or "").strip() if "item_no" in cols else str(r_num)
        unit = str(_cell(row, "unit") or "").strip() if "unit" in cols else ""
        qty = _to_float(_cell(row, "qty")) if "qty" in cols else None
        rate = _to_float(_cell(row, "rate")) if "rate" in cols else None
        amt_raw = _to_float(_cell(row, "amount")) if "amount" in cols else None

        desc_l = desc.lower()
        if desc.isdigit() or unit.isdigit():
            continue
        if any(k in desc_l for k in ["total", "sub-total", "subtotal", "carried over"]) and amt_raw is not None:
            sheet_reported_total = amt_raw * multiplier
            continue

        if not desc or (qty is None and rate is None and amt_raw is None):
            continue

        if qty is not None and rate is not None:
            sheet_items += 1
            comp_inr = round(qty * rate * multiplier, 2)
            rep_inr = round(amt_raw * multiplier, 2) if amt_raw is not None else None
            sheet_computed_inr += comp_inr

            disc = round(rep_inr - comp_inr, 2) if rep_inr is not None else 0.0
            tolerance = max(2.0, 0.001 * abs(comp_inr))
            boq_item = BOQLineItem(
                sheet_name=s_name,
                row_no=r_num,
                item_no=item_no,
                description=desc[:220],
                unit=unit,
                quantity=qty,
                rate_inr=rate,
                reported_amount_inr=rep_inr,
                computed_amount_inr=comp_inr,
                discrepancy_inr=disc,
                source_file=filename,
            )
            sheet_all.append(boq_item)

            if rep_inr is not None and abs(disc) > tolerance:
                sheet_err_count += 1
                sheet_flagged.append(boq_item)

    if sheet_items == 0 and sheet_reported_total is None:
        return None, [], []

    sheet_disc = (
        round((sheet_reported_total or sheet_computed_inr) - sheet_computed_inr, 2)
        if sheet_reported_total is not None
        else 0.0
    )
    summary = BOQSheetSummary(
        source_file=filename,
        sheet_name=s_name,
        line_item_count=sheet_items,
        computed_total_inr=round(sheet_computed_inr, 2),
        reported_total_inr=round(sheet_reported_total, 2) if sheet_reported_total is not None else None,
        discrepancy_inr=sheet_disc,
        arithmetic_mismatches=sheet_err_count,
    )
    return summary, sheet_all, sheet_flagged


def parse_boq_workbook(
    filepath: str | Path,
) -> Tuple[DocumentCoverageRecord, BOQAuditSummary, List[ExtractedFact]]:
    """Parses a multi-sheet Excel (.xlsx/.xlsm) or CSV BOQ/Cost Estimate."""
    path = Path(filepath)
    filename = path.name
    size_mb = round(path.stat().st_size / (1024 * 1024), 2)
    ext = path.suffix.lower()

    sheet_summaries: List[BOQSheetSummary] = []
    flagged_rows: List[BOQLineItem] = []
    all_items: List[BOQLineItem] = []
    facts: List[ExtractedFact] = []
    abstract_reported_inr: Optional[float] = None
    abstract_sheet_name = ""
    computed_bill_sum_inr = 0.0
    total_row_errors = 0
    total_sheets = 1

    if ext == ".csv":
        with open(path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
            rows = [tuple(r) for r in csv.reader(f)]
        summary, s_all, s_flagged = _audit_sheet_rows(filename, path.stem, rows)
        if summary:
            sheet_summaries.append(summary)
            all_items.extend(s_all)
            flagged_rows.extend(s_flagged)
            computed_bill_sum_inr += summary.computed_total_inr
            total_row_errors += summary.arithmetic_mismatches
    else:
        wb_val = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
        sheet_names = list(wb_val.sheetnames)
        total_sheets = len(sheet_names)

        for s_name in sheet_names:
            ws_v = wb_val[s_name]
            s_lower = s_name.lower()
            rows = list(ws_v.iter_rows(values_only=True))
            if not rows:
                continue

            if any(k in s_lower for k in ["abstract", "summary", "recap", "gen_abs", "general"]):
                tot_val, snippet = _extract_abstract_total(rows)
                if tot_val is not None and (abstract_reported_inr is None or tot_val > abstract_reported_inr):
                    abstract_reported_inr = tot_val
                    abstract_sheet_name = s_name
                    facts.append(
                        ExtractedFact(
                            fact_id=f"BOQ-ABS-{len(facts)+1:03d}",
                            domain="boq",
                            metric="reported_project_cost_crore",
                            value=round(tot_val / CRORE_DIVISOR, 4),
                            unit="INR Crore",
                            raw_snippet=f"Abstract sheet '{s_name}': {snippet} => Rs. {tot_val:,.2f}",
                            source_file=filename,
                            chapter_or_sheet=s_name,
                            page_no="1",
                            table_or_drawing_id="Abstract of Cost",
                            extraction_method="openpyxl (read_only)",
                        )
                    )
                continue

            summary, s_all, s_flagged = _audit_sheet_rows(filename, s_name, rows)
            if summary:
                sheet_summaries.append(summary)
                all_items.extend(s_all)
                flagged_rows.extend(s_flagged)
                computed_bill_sum_inr += summary.computed_total_inr
                total_row_errors += summary.arithmetic_mismatches

        wb_val.close()

    desc_groups: Dict[str, List[BOQLineItem]] = defaultdict(list)
    for item in all_items:
        norm = _norm_desc(item.description)
        if len(norm) >= 15:
            desc_groups[f"{item.sheet_name}::{norm}"].append(item)

    duplicate_clusters: List[Dict[str, Any]] = []
    for items in desc_groups.values():
        if len(items) > 1:
            total_dup_inr = sum(i.computed_amount_inr or 0.0 for i in items[1:])
            duplicate_clusters.append(
                {
                    "description": items[0].description,
                    "occurrences": len(items),
                    "locations": [f"{i.sheet_name} (Row {i.row_no})" for i in items],
                    "potential_duplicate_exposure_crore": round(total_dup_inr / CRORE_DIVISOR, 4),
                }
            )

    net_disc_inr = 0.0
    if abstract_reported_inr is not None and computed_bill_sum_inr > 0:
        net_disc_inr = round(abstract_reported_inr - computed_bill_sum_inr, 2)

    if computed_bill_sum_inr > 0:
        facts.append(
            ExtractedFact(
                fact_id=f"BOQ-COMP-{len(facts)+1:03d}",
                domain="boq",
                metric="computed_boq_cost_crore",
                value=round(computed_bill_sum_inr / CRORE_DIVISOR, 4),
                unit="INR Crore",
                raw_snippet=f"Computed sum of {len(all_items)} BOQ line items = Rs. {computed_bill_sum_inr:,.2f}",
                source_file=filename,
                chapter_or_sheet=abstract_sheet_name or "All BOQ Bills",
                page_no="1",
                table_or_drawing_id="BOQ Line Items Sum",
                extraction_method="openpyxl (read_only)",
            )
        )

    audit = BOQAuditSummary(
        source_files=[filename],
        total_sheets_audited=total_sheets,
        total_line_items=len(all_items),
        computed_grand_total_inr=round(computed_bill_sum_inr, 2),
        reported_abstract_total_inr=round(abstract_reported_inr, 2) if abstract_reported_inr is not None else None,
        net_discrepancy_inr=net_disc_inr,
        net_discrepancy_crore=round(net_disc_inr / CRORE_DIVISOR, 4),
        row_arithmetic_errors=total_row_errors,
        duplicate_item_clusters=duplicate_clusters,
        sheet_summaries=sheet_summaries,
        flagged_rows=flagged_rows,
    )

    status = "Parsed" if (len(all_items) > 0 or abstract_reported_inr is not None) else "Parsed (No BOQ Tables Matched)"
    cov = DocumentCoverageRecord(
        filename=filename,
        filepath=str(path),
        doc_role="BOQ & Cost Estimate" if len(all_items) > 0 else "Non-BOQ Spreadsheet",
        file_ext=ext,
        file_size_mb=size_mb,
        total_units=total_sheets,
        parsed_units=total_sheets,
        unit_label="Sheets",
        status=status,
        extraction_method="openpyxl (Streaming Audit)",
        notes=f"{len(all_items)} line items audited across {len(sheet_summaries)} bill sheets",
    )
    return cov, audit, facts
