"""End-to-end automated tests for NHAI DPR-Guard."""

from __future__ import annotations

import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from api import app
from src.audit_engine import evaluate_bundle, run_full_dpr_audit
from src.demo.sample_generator import ensure_demo_dataset
from src.extractors.evidence_crop import render_highlighted_pdf_crop
from src.knowledge_base.clause_retriever import HybridClauseRetriever
from src.models import AI_ASSISTED_TAG, AuditReport, CurveRecord, ObservationCategory, ParsedDPRBundle, Severity
from src.reporters.export_memo import (
    export_deficiency_memo_pdf,
    export_report_excel,
    export_report_json,
)
from src.runtime_capabilities import get_runtime_capabilities
from src.validators.irc_rules_engine import run_irc_compliance_checks
from src.validators.living_rulebook import (
    compile_circular_to_rule,
    delete_custom_rule,
    save_custom_rule,
)


def test_full_demo_audit_detects_seeded_discrepancies(tmp_path: Path) -> None:
    demo_dir = ensure_demo_dataset(tmp_path / "demo_nh44b")
    bundle, report = run_full_dpr_audit([demo_dir], project_name="Test NH-44B")

    assert report.coverage_summary["total_files"] == 8
    assert report.coverage_summary["parsed_files"] == 8
    assert report.coverage_summary["skipped_files"] == 0

    titles = [o.title for o in report.observations]
    conflicts = " ".join(o.extracted_conflict for o in report.observations)
    assert all(o.ai_tag == AI_ASSISTED_TAG for o in report.observations)

    # 1. Cross-doc length mismatch
    assert any("Total Project Length" in t for t in titles)
    assert "41.2" in conflicts and "42.5" in conflicts

    # 2. Structural span & width mismatch (BR-04)
    assert any("BR-04" in t and "Span Length" in t for t in titles)
    assert any("BR-04" in t and "Width" in t for t in titles)

    # 3. BOQ arithmetic & abstract discrepancy + duplicates
    assert report.boq_audit is not None
    assert report.boq_audit.row_arithmetic_errors >= 2
    assert abs(report.boq_audit.net_discrepancy_crore) > 10.0
    assert len(report.boq_audit.duplicate_item_clusters) >= 1
    assert any(o.category == ObservationCategory.BOQ_ANOMALY for o in report.observations)

    # 4. Candidate IRC checks (with 'To be verified by officer' provenance)
    assert any("Curve Radius" in t for t in titles)
    assert any("VUP" in t and "VUP-02" in t for t in titles)
    assert any("Subgrade CBR" in t for t in titles)
    irc_obs = [o for o in report.observations if o.category == ObservationCategory.IRC_NON_COMPLIANCE]
    assert all("To be verified by officer" in o.standard_verification for o in irc_obs)

    # 5. Missing info checks
    assert any(
        o.category == ObservationCategory.MISSING_INFO and o.severity == Severity.CRITICAL
        for o in report.observations
    )

    # 6. Highlighted PDF page crop evidence works on Schedule-B
    sched_b = demo_dir / "03_Schedule_B_Development_Project.pdf"
    crop = render_highlighted_pdf_crop(sched_b, 1, ["41.20"])
    assert crop is not None and crop[:8] == b"\x89PNG\r\n\x1a\n"

    # 7. Valid JSON, Excel, and PDF exports
    assert b"NHAI-DPR-" in export_report_json(report)
    assert export_report_excel(report, include_hindi=True)[:2] == b"PK"
    assert export_deficiency_memo_pdf(report, bilingual_hindi=True)[:4] == b"%PDF"


def test_living_rulebook_and_clause_retriever(tmp_path: Path) -> None:
    demo_dir = ensure_demo_dataset(tmp_path / "demo_rulebook")
    bundle, _ = run_full_dpr_audit([demo_dir], project_name="Rulebook Test")

    circular = "MoRTH Circular 2025: Minimum Bituminous Concrete (BC) thickness shall be 50 mm."
    rule = compile_circular_to_rule(circular, circular_ref="MoRTH Circular 2025-BC")
    assert rule["metric"] == "bc_thickness_mm"
    assert rule["threshold"] == 50.0

    custom_path = tmp_path / "custom_rules.json"
    save_custom_rule(rule, path=custom_path)
    retriever = HybridClauseRetriever(custom_rules_path=custom_path)
    hits = retriever.search("bituminous concrete wearing course 50 mm", top_k=3)
    assert any(h["rule_id"] == rule["rule_id"] for h in hits)

    report_with_custom = evaluate_bundle(bundle, retriever=retriever)
    assert any(o.rule_id == rule["rule_id"] for o in report_with_custom.observations)
    assert delete_custom_rule(rule["rule_id"], path=custom_path) == []


def test_zip_archive_and_progress_callback(tmp_path: Path) -> None:
    demo_dir = ensure_demo_dataset(tmp_path / "src_demo")
    zip_path = tmp_path / "nh44b_package.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        for f in demo_dir.iterdir():
            zf.write(f, arcname=f"nested_folder/{f.name}")
        zf.writestr("__MACOSX/nested_folder/._junk.pdf", b"ignored")

    progress_events: list[tuple[int, int, str]] = []
    _, report = run_full_dpr_audit(
        [zip_path],
        project_name="ZIP Archive Test",
        progress_callback=lambda d, t, n: progress_events.append((d, t, n)),
    )
    assert report.coverage_summary["total_files"] == 8
    assert report.coverage_summary["parsed_files"] == 8
    assert len(progress_events) == 8


def test_wrong_or_unsupported_data_rejected_cleanly(tmp_path: Path) -> None:
    import pymupdf

    txt_file = tmp_path / "random_notes.txt"
    txt_file.write_text("Grocery list: milk, bread", encoding="utf-8")

    pdf_file = tmp_path / "unrelated_invoice.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((50, 50), "Invoice #9912 - Office Stationery Supply - Total USD 120.00")
    doc.save(str(pdf_file))
    doc.close()

    _, report = run_full_dpr_audit([txt_file, pdf_file], project_name="Wrong Data Test")
    assert report.is_valid_dpr is False
    assert report.coverage_summary["total_files"] == 2
    assert report.coverage_summary["skipped_files"] == 1
    assert len(report.observations) == 1
    assert report.observations[0].rule_id == "GATE-INVALID-DPR"


def test_irc_curve_physics_speed_aware() -> None:
    bundle_80 = ParsedDPRBundle(
        curves=[CurveRecord(curve_id="C-80", radius_m=235.0, design_speed_kmph=80.0, source_file="c.xlsx", sheet_name="S1", row_no=2)]
    )
    assert not any("Curve Radius" in o.title for o in run_irc_compliance_checks(bundle_80))

    bundle_100 = ParsedDPRBundle(
        curves=[CurveRecord(curve_id="C-100", radius_m=235.0, design_speed_kmph=100.0, source_file="c.xlsx", sheet_name="S1", row_no=2)]
    )
    assert any("Curve Radius" in o.title for o in run_irc_compliance_checks(bundle_100))


def test_security_and_deliverables_exist(tmp_path: Path) -> None:
    client = TestClient(app)
    h = client.get("/health")
    assert h.status_code == 200
    assert h.json()["bind"] == "127.0.0.1"
    # Arbitrary filesystem endpoint must NOT exist
    assert client.post("/audit/paths", json={"paths": ["/etc"]}).status_code == 404

    caps = {c["Component"] for c in get_runtime_capabilities()}
    assert "PyMuPDF + pdfplumber (PDF & Table Engine)" in caps

    root = Path(__file__).resolve().parents[1]
    assert (root / "docs" / "CONCEPT_NOTE.md").exists()
    assert (root / "docs" / "TECHNICAL_DOCUMENTATION.md").exists()

    # Verify export generation on synthetic demo works cleanly on a fresh clone
    demo_dir = ensure_demo_dataset(tmp_path / "demo_export")
    _, report = run_full_dpr_audit([demo_dir], project_name="Synthetic Deliverable Check")
    json_bytes = export_report_json(report)
    loaded = AuditReport.model_validate_json(json_bytes.decode("utf-8"))
    assert loaded.coverage_summary["total_files"] == 8
