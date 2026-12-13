"""Generates a complete, realistic synthetic NHAI DPR package with seeded discrepancies."""

from __future__ import annotations

from pathlib import Path

import pymupdf as fitz
import openpyxl
from openpyxl.styles import Font
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet


def _build_pdf(path: Path, title: str, paragraphs: list[str], tables: list[list[list[str]]] | None = None) -> None:
    doc = SimpleDocTemplate(str(path), pagesize=A4)
    styles = getSampleStyleSheet()
    story = [Paragraph(f"<b>{title}</b>", styles["Title"]), Spacer(1, 10)]
    for p in paragraphs:
        story.append(Paragraph(p, styles["Normal"]))
        story.append(Spacer(1, 6))
    for tbl_data in tables or []:
        t = Table(tbl_data)
        t.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1E3A8A")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        story.append(Spacer(1, 8))
        story.append(t)
    doc.build(story)


def _build_gad_vector_pdf(path: Path) -> None:
    """Draws a CAD-style General Arrangement Drawing PDF using PyMuPDF vector shapes & text."""
    doc = fitz.open()
    page = doc.new_page(width=842, height=595)  # A4 landscape
    # Border & Title Block
    page.draw_rect(fitz.Rect(20, 20, 822, 575), color=(0.1, 0.2, 0.4), width=1.5)
    page.draw_rect(fitz.Rect(540, 455, 822, 575), color=(0.1, 0.2, 0.4), width=1.0)

    # Schematic bridge elevation
    page.draw_rect(fitz.Rect(120, 220, 480, 255), color=(0.1, 0.1, 0.1), fill=(0.9, 0.93, 0.98), width=1.5)
    page.draw_line(fitz.Point(160, 255), fitz.Point(160, 360), width=3)
    page.draw_line(fitz.Point(300, 255), fitz.Point(300, 360), width=3)
    page.draw_line(fitz.Point(440, 255), fitz.Point(440, 360), width=3)

    annotations = [
        (40, 55, "GENERAL ARRANGEMENT DRAWING (GAD) — MAJOR BRIDGE BR-04", 14),
        (40, 80, "Project: Rehabilitation & Upgradation to 2-Lane with Paved Shoulders of NH-44B", 10),
        (170, 195, "CLEAR SPAN: 15.0 m (3 x 15.0 m PSC Girder)", 11),
        (170, 390, "CARRIAGEWAY WIDTH: 9.5 m | SKEW ANGLE: 15 deg | VERTICAL CLEARANCE: 5.5 m", 10),
        (555, 480, "DRG. NO.: GAD/NH44B/BR-04/R2", 10),
        (555, 502, "STRUCTURE ID: BR-04 (Major Bridge)", 9.5),
        (555, 522, "CHAINAGE: Km 18+400", 9.5),
        (555, 542, "SCALE: 1:100 | IRC:6-2017 & IRC:SP:73", 9),
    ]
    for x, y, txt, sz in annotations:
        page.insert_text((x, y), txt, fontsize=sz, color=(0.05, 0.15, 0.35))

    doc.save(str(path))
    doc.close()


def _build_tcs_vector_pdf(path: Path) -> None:
    doc = fitz.open()
    page = doc.new_page(width=842, height=595)
    page.draw_rect(fitz.Rect(20, 20, 822, 575), color=(0.1, 0.3, 0.2), width=1.5)
    # Schematic cross-section layers
    page.draw_rect(fitz.Rect(140, 250, 700, 270), color=(0.2, 0.2, 0.2), fill=(0.25, 0.25, 0.28))
    page.draw_rect(fitz.Rect(140, 270, 700, 300), color=(0.2, 0.2, 0.2), fill=(0.45, 0.45, 0.48))
    page.draw_rect(fitz.Rect(140, 300, 700, 345), color=(0.2, 0.2, 0.2), fill=(0.75, 0.72, 0.65))

    lines = [
        (40, 55, "TYPICAL CROSS SECTION (TCS-I) — 2-LANE WITH PAVED SHOULDERS (NH-44B)", 13),
        (40, 85, "DRG. NO.: TCS/NH44B/01 | DESIGN SPEED: 100 kmph", 10),
        (140, 215, "CARRIAGEWAY WIDTH: 7.0 m | PAVED SHOULDER: 1.5 m (Each Side) | FORMATION WIDTH: 12.0 m", 10.5),
        (140, 400, "CRUST COMPOSITION: BC 40 mm + DBM 100 mm + WMM 250 mm + GSB 200 mm (Total Crust: 590 mm)", 10.5),
    ]
    for x, y, txt, sz in lines:
        page.insert_text((x, y), txt, fontsize=sz, color=(0.05, 0.2, 0.15))
    doc.save(str(path))
    doc.close()


def _build_boq_excel(path: Path) -> None:
    wb = openpyxl.Workbook()

    # Sheet 1: Abstract of Cost (deliberate inflated/mismatched total)
    ws_abs = wb.active
    ws_abs.title = "Abstract of Cost"
    ws_abs["A1"] = "NATIONAL HIGHWAYS AUTHORITY OF INDIA — ABSTRACT OF CIVIL COST (NH-44B)"
    ws_abs["A1"].font = Font(bold=True, size=12)
    ws_abs.append(["Bill No", "Description of Bill", "Amount (INR)"])
    ws_abs.append(["Bill 1", "Site Clearance & Earthwork", 845_000_000.0])
    ws_abs.append(["Bill 2", "Granular Sub-Base, WMM & Bituminous Pavement", 2_615_000_000.0])
    ws_abs.append(["Bill 3", "Major/Minor Bridges, Culverts & VUPs", 1_968_000_000.0])
    # Deliberate discrepancy: Abstract reports 542.80 Crore while actual bill items sum to ~524.15 Crore
    ws_abs.append(["", "Grand Total Civil Cost (INR)", 5_428_000_000.0])

    # Bill 1
    ws_b1 = wb.create_sheet("Bill 1 - Earthwork")
    ws_b1.append(["Item No", "Description", "Unit", "Qty", "Rate", "Amount"])
    ws_b1.append(["1.01", "Clearing and grubbing road land including uprooting trees", "Ha", 125.0, 62000.0, 7_750_000.0])
    ws_b1.append(["1.02", "Excavation in ordinary soil for roadway embankment", "Cum", 450000.0, 210.0, 94_500_000.0])
    # Deliberate arithmetic error: 620000 * 1150 = 713,000,000, reported = 742,750,000 (+2.975 Cr error)
    ws_b1.append(["1.03", "Construction of subgrade with approved borrow earth (CBR >= 8%)", "Cum", 620000.0, 1150.0, 742_750_000.0])
    ws_b1.append(["", "Total Bill 1", "", "", "", 845_000_000.0])

    # Bill 2
    ws_b2 = wb.create_sheet("Bill 2 - Pavement")
    ws_b2.append(["Item No", "Description", "Unit", "Qty", "Rate", "Amount"])
    ws_b2.append(["2.01", "Granular Sub-Base (GSB) Grading-I as per MoRTH Cl. 401", "Cum", 185000.0, 2400.0, 444_000_000.0])
    ws_b2.append(["2.02", "Wet Mix Macadam (WMM) base course as per MoRTH Cl. 406", "Cum", 210000.0, 2850.0, 598_500_000.0])
    ws_b2.append(["2.03", "Dense Bituminous Macadam (DBM) Grading-II VG-40 bitumen", "Cum", 92000.0, 9500.0, 874_000_000.0])
    ws_b2.append(["2.04", "Bituminous Concrete (BC) 40 mm thick Grade-II VG-40 bitumen", "Cum", 42000.0, 11800.0, 495_600_000.0])
    # Deliberate duplicate item!
    ws_b2.append(["2.05", "Bituminous Concrete (BC) 40 mm thick Grade-II VG-40 bitumen", "Cum", 4000.0, 11800.0, 47_200_000.0])
    ws_b2.append(["", "Total Bill 2", "", "", "", 2_459_300_000.0])

    # Bill 3
    ws_b3 = wb.create_sheet("Bill 3 - Structures")
    ws_b3.append(["Item No", "Description", "Unit", "Qty", "Rate", "Amount"])
    ws_b3.append(["3.01", "RCC M35 superstructure & PSC girders for Major Bridge BR-04", "Cum", 14500.0, 48000.0, 696_000_000.0])
    ws_b3.append(["3.02", "Box Culverts and Minor Bridges foundation and abutment concrete", "Cum", 38000.0, 32000.0, 1_216_000_000.0])
    # Deliberate Qty x Rate error: 1200 * 42000 = 50,400,000; reported = 56,000,000
    ws_b3.append(["3.03", "RE Wall & Crash Barriers for VUP-02 approaches", "Sqm", 1200.0, 42000.0, 56_000_000.0])
    ws_b3.append(["", "Total Bill 3", "", "", "", 1_968_000_000.0])

    wb.save(str(path))


def _build_curve_excel(path: Path) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Horizontal Curve Report"
    ws.append(["Curve ID", "Chainage From", "Chainage To", "Design Speed (kmph)", "Radius (m)", "Superelevation (%)", "Transition Length (m)"])
    ws.append(["C-01", "2+100", "2+650", 100, 650, 4.5, 65])
    ws.append(["C-02", "7+400", "7+980", 100, 480, 5.8, 75])
    # Deliberate IRC:SP:73 non-compliance: Radius 185m < 250m and SE 8.2% > 7.0%
    ws.append(["C-07", "21+200", "21+680", 100, 185, 8.2, 55])
    ws.append(["C-11", "33+500", "34+050", 100, 520, 5.2, 70])
    wb.save(str(path))


def ensure_demo_dataset(target_dir: str | Path) -> Path:
    """Creates the synthetic NHAI NH-44B demo DPR package if not already generated."""
    out_dir = Path(target_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Main DPR Report
    _build_pdf(
        out_dir / "01_Main_DPR_Report.pdf",
        "DETAILED PROJECT REPORT (MAIN REPORT) — NH-44B",
        [
            "Chapter 1: Executive Summary — Rehabilitation and Upgradation of NH-44B Section from Km 0+000 to Km 42+500 in the State of Gujarat.",
            "Total Project Length: 42.50 km. Configuration: 2-Lane with Paved Shoulders per IRC:SP:73-2018.",
            "Design Speed: 100 kmph. Carriageway Width: 7.0 m with Paved Shoulder 1.5 m on each side. Formation Width: 12.0 m.",
            "Estimated Civil Cost: Rs. 542.80 Crore based on MoRTH SOR 2025-26.",
            "Hydrology & HFL Data: Catchment area and Highest Flood Level (HFL) computations for all cross-drainage structures are attached in Chapter 6.",
            "Traffic Survey: 7-day classified traffic volume count (AADT 14,820 PCU) and axle load spectrum completed.",
        ],
    )

    # 2. Schedule A
    _build_pdf(
        out_dir / "02_Schedule_A_Site_Details.pdf",
        "SCHEDULE - A (SITE OF THE PROJECT) — NH-44B",
        [
            "Schedule-A Annex-I: Site of the Project Highway NH-44B from Km 0+000 to Km 41+200.",
            "Total Length of the Project Highway: 41.20 km. Existing Carriageway Width: 7.0 m.",
            "Utility Shifting Plans and Environmental / Forest Clearance status enclosed in Annex-IV.",
        ],
    )

    # 3. Schedule B
    _build_pdf(
        out_dir / "03_Schedule_B_Development_Project.pdf",
        "SCHEDULE - B (DEVELOPMENT OF THE PROJECT HIGHWAY) — NH-44B",
        [
            "Schedule-B Section 1: Widening and improvement of NH-44B (Km 0+000 to Km 41+200), Design Length: 41.20 km.",
            "Carriageway Width: 7.0 m; Paved Shoulder: 1.5 m each side; Formation Width: 12.0 m. Design Speed: 100 kmph.",
            "Pavement Crust Composition: BC 40 mm + DBM 100 mm + WMM 250 mm + GSB 200 mm (Total Crust: 590 mm).",
        ],
        tables=[
            [
                ["Str ID", "Structure Type", "Chainage", "Span Arrangement", "Width (m)", "Skew (deg)", "Vertical Clearance (m)"],
                ["BR-04", "Major Bridge", "18+400", "3 x 12.0 m", "12.0", "15", "5.5"],
                ["MNB-09", "Minor Bridge", "24+600", "2 x 10.0 m", "12.0", "0", "4.5"],
                ["VUP-02", "VUP", "31+150", "1 x 20.0 m", "12.0", "0", "4.8"],
            ]
        ],
    )

    # 4. Pavement Design Report (deliberate CBR 6.0% & crust 510 mm conflict vs Schedule-B 590 mm)
    _build_pdf(
        out_dir / "04_Pavement_Design_Report.pdf",
        "PAVEMENT DESIGN REPORT (IRC:37-2018) — NH-44B",
        [
            "Chapter 3: Subgrade & Traffic Parameters — Design Traffic: 35 MSA. Effective Subgrade CBR: 6.0%.",
            "Recommended Flexible Pavement Composition (Option-1): BC 40 mm + DBM 80 mm + WMM 240 mm + GSB 150 mm.",
            "Note: Pavement crust layers total 510 mm for Option-1 prior to subgrade stabilization.",
        ],
    )

    # 5. BOQ Cost Estimate Excel
    _build_boq_excel(out_dir / "05_BOQ_Cost_Estimate.xlsx")

    # 6. Curve Report Excel
    _build_curve_excel(out_dir / "06_Curve_Report_Geometry.xlsx")

    # 7. GAD Drawing PDF (vector text with deliberate span=15.0 m & width=9.5 m mismatch vs Schedule-B)
    _build_gad_vector_pdf(out_dir / "07_GAD_BR04_Major_Bridge.pdf")

    # 8. TCS Drawing PDF
    _build_tcs_vector_pdf(out_dir / "08_TCS_Typical_Cross_Section.pdf")

    return out_dir
