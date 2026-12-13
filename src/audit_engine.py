"""Top-level audit orchestrator combining ingestion, triangulation, IRC compliance, and optional AI verification."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from src.extractors.pipeline import ingest_dpr_paths
from src.knowledge_base.clause_retriever import HybridClauseRetriever
from src.models import AuditReport, ObservationCategory, ParsedDPRBundle, ReviewObservation, Severity
from src.validators.ai_verifier import run_ai_semantic_audit
from src.validators.cross_doc_validator import run_cross_document_validation
from src.validators.irc_rules_engine import run_irc_compliance_checks


CATEGORY_ORDER = {
    ObservationCategory.SCHEDULE_MISMATCH: 0,  # Triangulation first
    ObservationCategory.BOQ_ANOMALY: 1,        # BOQ second
    ObservationCategory.IRC_NON_COMPLIANCE: 2, # IRC third
    ObservationCategory.MISSING_INFO: 3,
}

SEVERITY_ORDER = {
    Severity.CRITICAL: 0,
    Severity.MAJOR: 1,
    Severity.MINOR: 2,
    Severity.ADVISORY: 3,
}


def compute_coverage_summary(bundle: ParsedDPRBundle) -> Dict[str, Any]:
    total_files = len(bundle.coverage)
    parsed_files = sum(1 for c in bundle.coverage if not c.status.startswith(("Skipped", "Error")))
    skipped_files = total_files - parsed_files

    total_pages = sum(c.parsed_units for c in bundle.coverage if c.unit_label == "Pages" and not c.status.startswith(("Skipped", "Error")))
    total_sheets = sum(c.parsed_units for c in bundle.coverage if c.unit_label == "Sheets" and not c.status.startswith(("Skipped", "Error")))
    total_slides = sum(c.parsed_units for c in bundle.coverage if c.unit_label == "Slides" and not c.status.startswith(("Skipped", "Error")))
    total_mb = round(sum(c.file_size_mb for c in bundle.coverage), 2)

    badge_parts = [f"{parsed_files}/{total_files} Files Parsed"]
    unit_parts = []
    if total_pages:
        unit_parts.append(f"{total_pages} Pages")
    if total_sheets:
        unit_parts.append(f"{total_sheets} Excel Sheets")
    if total_slides:
        unit_parts.append(f"{total_slides} PPT Slides")
    if unit_parts:
        badge_parts.append(" & ".join(unit_parts) + " Audited")
    badge_parts.append(f"{skipped_files} Skipped")

    return {
        "total_files": total_files,
        "parsed_files": parsed_files,
        "skipped_files": skipped_files,
        "total_pages_audited": total_pages,
        "total_sheets_audited": total_sheets,
        "total_slides_audited": total_slides,
        "total_size_mb": total_mb,
        "badge_text": " | ".join(badge_parts),
    }


def evaluate_bundle(
    bundle: ParsedDPRBundle,
    retriever: HybridClauseRetriever | None = None,
    use_ai_semantic: bool = False,
    api_key: str = "",
) -> AuditReport:
    """Runs all deterministic cross-doc & IRC validators (plus optional AI semantic audit)."""
    kb = retriever or HybridClauseRetriever()
    kb.reload()

    xdoc_obs, matrix = run_cross_document_validation(bundle)
    irc_obs: List[ReviewObservation] = []
    ai_obs: List[ReviewObservation] = []

    if bundle.is_valid_dpr:
        irc_obs = run_irc_compliance_checks(bundle, retriever=kb, start_obs_index=len(xdoc_obs) + 1)
        if use_ai_semantic and api_key:
            ai_obs = run_ai_semantic_audit(
                bundle, api_key=api_key, start_obs_index=len(xdoc_obs) + len(irc_obs) + 1
            )

    all_obs: List[ReviewObservation] = xdoc_obs + irc_obs + ai_obs
    all_obs.sort(
        key=lambda o: (
            CATEGORY_ORDER.get(o.category, 9),
            SEVERITY_ORDER.get(o.severity, 9),
            o.title,
        )
    )
    for i, obs in enumerate(all_obs, start=1):
        obs.observation_id = f"OBS-{i:03d}"

    return AuditReport(
        report_id=f"NHAI-DPR-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}",
        project_name=bundle.project_name,
        highway_id=bundle.highway_id,
        generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        is_valid_dpr=bundle.is_valid_dpr,
        domain_validation_message=bundle.domain_validation_message,
        coverage_summary=compute_coverage_summary(bundle),
        coverage_records=bundle.coverage,
        observations=all_obs,
        triangulation_matrix=matrix,
        boq_audit=bundle.boq_audit,
        completeness_flags=bundle.completeness_flags,
    )


def run_full_dpr_audit(
    paths: Iterable[str | Path],
    project_name: str = "NHAI DPR Appraisal Package",
    use_ai_vision: bool = False,
    api_key: str = "",
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
) -> tuple[ParsedDPRBundle, AuditReport]:
    bundle = ingest_dpr_paths(
        paths=paths,
        project_name=project_name,
        use_ai_vision=use_ai_vision,
        api_key=api_key,
        progress_callback=progress_callback,
    )
    report = evaluate_bundle(
        bundle,
        use_ai_semantic=use_ai_vision,
        api_key=api_key,
    )
    return bundle, report
