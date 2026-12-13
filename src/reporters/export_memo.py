"""Generates structured JSON, multi-tab Excel (.xlsx), and formatted PDF Deficiency Memos."""

from __future__ import annotations

import io
import os
from pathlib import Path
from typing import Dict

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from src.extractors.boq_parser import CRORE_DIVISOR
from src.models import AI_ASSISTED_TAG, AuditReport, Severity


SEVERITY_FILL = {
    "Critical": PatternFill("solid", fgColor="FEE2E2"),
    "Major": PatternFill("solid", fgColor="FFEDD5"),
    "Minor": PatternFill("solid", fgColor="FEF9C3"),
    "Advisory": PatternFill("solid", fgColor="DBEAFE"),
}


def export_report_json(report: AuditReport) -> bytes:
    return report.model_dump_json(indent=2).encode("utf-8")


def export_report_excel(report: AuditReport, include_hindi: bool = True) -> bytes:
    wb = openpyxl.Workbook()

    # Sheet 1: Executive Summary
    ws_sum = wb.active
    ws_sum.title = "Executive Summary"
    header_fill = PatternFill("solid", fgColor="0F2C59")
    header_font = Font(color="FFFFFF", bold=True, size=11)

    ws_sum["A1"] = "NHAI DPR-Guard — Automated Technical & Financial Appraisal Register"
    ws_sum["A1"].font = Font(bold=True, size=14, color="0F2C59")
    ws_sum["A2"] = report.ai_disclaimer
    ws_sum["A2"].font = Font(italic=True, size=10, color="7F1D1D")

    meta_rows = [
        ("Report ID", report.report_id),
        ("Project Name", report.project_name),
        ("Highway ID", report.highway_id),
        ("Generated At", report.generated_at),
        ("Coverage Audit", report.coverage_summary.get("badge_text", "")),
        ("Total Observations", len(report.observations)),
        ("Critical Observations", sum(1 for o in report.observations if o.severity == Severity.CRITICAL)),
        ("Major Observations", sum(1 for o in report.observations if o.severity == Severity.MAJOR)),
        ("Minor Observations", sum(1 for o in report.observations if o.severity == Severity.MINOR)),
        ("Advisory Observations", sum(1 for o in report.observations if o.severity == Severity.ADVISORY)),
    ]
    for idx, (k, v) in enumerate(meta_rows, start=4):
        ws_sum.cell(idx, 1, k).font = Font(bold=True)
        ws_sum.cell(idx, 2, v)

    ws_sum.column_dimensions["A"].width = 30
    ws_sum.column_dimensions["B"].width = 70

    # Sheet 2: Deficiency Observations
    ws_obs = wb.create_sheet("Deficiency Observations")
    obs_headers = [
        "Observation ID",
        "AI Governance Tag",
        "Severity",
        "Category",
        "Observation Title",
        "Source Evidence",
        "Secondary Evidence",
        "Extracted Conflict",
        "Applicable Standard / Clause",
        "Financial Impact (INR Cr)",
        "Suggested Compliance Action (EN)",
        "Officer Review Status",
    ]
    if include_hindi:
        obs_headers.append("Suggested Compliance Action (HI)")

    for c_idx, h in enumerate(obs_headers, start=1):
        cell = ws_obs.cell(1, c_idx, h)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for r_idx, obs in enumerate(report.observations, start=2):
        row_vals = [
            obs.observation_id,
            obs.ai_tag,
            obs.severity.value,
            obs.category.value,
            obs.title,
            obs.source_evidence,
            obs.secondary_evidence or "-",
            obs.extracted_conflict,
            obs.applicable_standard,
            obs.financial_impact_crore if obs.financial_impact_crore is not None else "",
            obs.suggested_action_en,
            obs.officer_status.value,
        ]
        if include_hindi:
            row_vals.append(obs.suggested_action_hi)

        fill = SEVERITY_FILL.get(obs.severity.value)
        for c_idx, val in enumerate(row_vals, start=1):
            cell = ws_obs.cell(r_idx, c_idx, val)
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if c_idx == 3 and fill is not None:
                cell.fill = fill
                cell.font = Font(bold=True)

    col_widths = [14, 28, 12, 26, 36, 40, 36, 50, 34, 18, 48, 18, 48]
    for i, w in enumerate(col_widths[: len(obs_headers)], start=1):
        ws_obs.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w

    # Sheet 3: Coverage Audit
    ws_cov = wb.create_sheet("Coverage Audit")
    cov_headers = ["Filename", "Role", "Format", "Size (MB)", "Total Units", "Parsed Units", "Unit Type", "Status", "Method", "Notes"]
    for c_idx, h in enumerate(cov_headers, start=1):
        cell = ws_cov.cell(1, c_idx, h)
        cell.fill = header_fill
        cell.font = header_font

    for r_idx, rec in enumerate(report.coverage_records, start=2):
        vals = [
            rec.filename,
            rec.doc_role,
            rec.file_ext,
            rec.file_size_mb,
            rec.total_units,
            rec.parsed_units,
            rec.unit_label,
            rec.status,
            rec.extraction_method,
            rec.notes,
        ]
        for c_idx, val in enumerate(vals, start=1):
            ws_cov.cell(r_idx, c_idx, val)

    # Sheet 4: Triangulation Matrix
    ws_tri = wb.create_sheet("Triangulation Matrix")
    tri_headers = ["Parameter", "Sources Compared", "Extracted Values", "Max Variance", "Status"]
    for c_idx, h in enumerate(tri_headers, start=1):
        cell = ws_tri.cell(1, c_idx, h)
        cell.fill = header_fill
        cell.font = header_font

    for r_idx, item in enumerate(report.triangulation_matrix, start=2):
        for c_idx, key in enumerate(tri_headers, start=1):
            ws_tri.cell(r_idx, c_idx, item.get(key, ""))

    # Sheet 5: BOQ Audit
    if report.boq_audit is not None:
        ws_boq = wb.create_sheet("BOQ Arithmetic Audit")
        boq_headers = ["Sheet Name", "Row", "Item No", "Description", "Unit", "Qty", "Rate (INR)", "Reported (INR)", "Computed (INR)", "Discrepancy (INR)"]
        for c_idx, h in enumerate(boq_headers, start=1):
            cell = ws_boq.cell(1, c_idx, h)
            cell.fill = header_fill
            cell.font = header_font

        for r_idx, row in enumerate(report.boq_audit.flagged_rows, start=2):
            vals = [
                row.sheet_name,
                row.row_no,
                row.item_no,
                row.description,
                row.unit,
                row.quantity,
                row.rate_inr,
                row.reported_amount_inr,
                row.computed_amount_inr,
                row.discrepancy_inr,
            ]
            for c_idx, val in enumerate(vals, start=1):
                ws_boq.cell(r_idx, c_idx, val)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _escape_rl(text: str) -> str:
    return (
        str(text or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _register_devanagari_font() -> str | None:
    """Registers a Devanagari TrueType font if available on Windows/Linux."""
    candidates = [
        r"C:\Windows\Fonts\Nirmala.ttf",
        r"C:\Windows\Fonts\mangal.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                pdfmetrics.registerFont(TTFont("DevanagariFont", path))
                return "DevanagariFont"
            except Exception:
                continue
    return None


def export_deficiency_memo_pdf(report: AuditReport, bilingual_hindi: bool = False) -> bytes:
    """Generates a formal NHAI Appraisal Deficiency Memo PDF."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
    )

    styles = getSampleStyleSheet()
    deva_font = _register_devanagari_font() if bilingual_hindi else None

    title_style = ParagraphStyle(
        "MemoTitle",
        parent=styles["Heading1"],
        fontSize=15,
        textColor=colors.HexColor("#0F2C59"),
        spaceAfter=4,
    )
    sub_style = ParagraphStyle(
        "MemoSub",
        parent=styles["Normal"],
        fontSize=9.5,
        textColor=colors.HexColor("#334155"),
        spaceAfter=6,
    )
    disclaimer_style = ParagraphStyle(
        "Disclaimer",
        parent=styles["Normal"],
        fontSize=8.5,
        textColor=colors.HexColor("#7F1D1D"),
        backColor=colors.HexColor("#FEF2F2"),
        borderPadding=6,
        spaceAfter=8,
    )
    body_style = ParagraphStyle("BodySmall", parent=styles["Normal"], fontSize=8.5, leading=11)
    hi_style = ParagraphStyle(
        "HindiBody",
        parent=styles["Normal"],
        fontName=deva_font or "Helvetica",
        fontSize=8.5,
        leading=11.5,
    )

    story = []
    story.append(Paragraph("NATIONAL HIGHWAYS AUTHORITY OF INDIA (NHAI)", title_style))
    story.append(
        Paragraph(
            f"<b>DPR Appraisal Deficiency Memo (NHAI DPR-Guard)</b> | Report ID: {_escape_rl(report.report_id)} | "
            f"Date: {_escape_rl(report.generated_at)}",
            sub_style,
        )
    )
    story.append(Paragraph(f"<b>Disclaimer:</b> {_escape_rl(report.ai_disclaimer)}", disclaimer_style))

    # Project Metadata & Coverage Table
    sev_counts: Dict[str, int] = {
        s.value: sum(1 for o in report.observations if o.severity == s) for s in Severity
    }
    boq_disc_txt = "N/A"
    if report.boq_audit is not None:
        boq_disc_txt = (
            f"Rs. {report.boq_audit.net_discrepancy_crore:+.4f} Cr "
            f"({report.boq_audit.row_arithmetic_errors} row mismatches)"
        )

    summary_data = [
        ["Project / Corridor", _escape_rl(report.project_name), "Highway ID", _escape_rl(report.highway_id)],
        ["Coverage Audit", _escape_rl(report.coverage_summary.get("badge_text", "")), "BOQ Variance", _escape_rl(boq_disc_txt)],
        [
            "Severity Breakdown",
            f"Critical: {sev_counts['Critical']} | Major: {sev_counts['Major']} | Minor: {sev_counts['Minor']} | Advisory: {sev_counts['Advisory']}",
            "Total Findings",
            str(len(report.observations)),
        ],
    ]
    summary_tbl = Table(summary_data, colWidths=[30 * mm, 68 * mm, 26 * mm, 56 * mm])
    summary_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#EFF6FF")),
                ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#EFF6FF")),
                ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(summary_tbl)
    story.append(Spacer(1, 8))

    story.append(Paragraph("<b>Detailed Evidence-Locked Review Observations</b>", styles["Heading2"]))

    for obs in report.observations:
        sev_color = {
            Severity.CRITICAL: "#B91C1C",
            Severity.MAJOR: "#C2410C",
            Severity.MINOR: "#A16207",
            Severity.ADVISORY: "#1D4ED8",
        }.get(obs.severity, "#0F2C59")

        block_rows = [
            [
                Paragraph(
                    f"<b>{_escape_rl(obs.observation_id)}</b> | "
                    f"<font color='{sev_color}'><b>{_escape_rl(obs.severity.value.upper())}</b></font> | "
                    f"{_escape_rl(obs.category.value)} | <i>{_escape_rl(AI_ASSISTED_TAG)}</i>",
                    body_style,
                )
            ],
            [Paragraph(f"<b>Finding:</b> {_escape_rl(obs.title)}", body_style)],
            [Paragraph(f"<b>Source Evidence:</b> {_escape_rl(obs.source_evidence)}" + (f"<br/><b>Cross-Reference:</b> {_escape_rl(obs.secondary_evidence)}" if obs.secondary_evidence else ""), body_style)],
            [Paragraph(f"<b>Extracted Conflict:</b> {_escape_rl(obs.extracted_conflict)}", body_style)],
            [Paragraph(f"<b>Applicable Standard / Clause:</b> {_escape_rl(obs.applicable_standard)}", body_style)],
            [Paragraph(f"<b>Suggested Action (EN):</b> {_escape_rl(obs.suggested_action_en)}", body_style)],
        ]
        if bilingual_hindi and deva_font:
            block_rows.append([Paragraph(f"<b>अनुशंसित कार्यवाही (HI):</b> {_escape_rl(obs.suggested_action_hi)}", hi_style)])

        obs_tbl = Table(block_rows, colWidths=[180 * mm])
        obs_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (0, 0), colors.HexColor("#F8FAFC")),
                    ("BOX", (0, 0), (-1, -1), 0.7, colors.HexColor("#94A3B8")),
                    ("LINEBELOW", (0, 0), (0, 0), 0.5, colors.HexColor("#CBD5E1")),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ]
            )
        )
        story.append(obs_tbl)
        story.append(Spacer(1, 5))

    doc.build(story)
    return buf.getvalue()
