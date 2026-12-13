"""Core Pydantic data models for NHAI DPR-Guard.

All extracted facts, coverage metrics, arithmetic audit records, and review
observations are strongly typed and strictly citation-locked.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


AI_ASSISTED_TAG = "[AI-Assisted — For Officer Review]"


class Severity(str, Enum):
    CRITICAL = "Critical"
    MAJOR = "Major"
    MINOR = "Minor"
    ADVISORY = "Advisory"


class ObservationCategory(str, Enum):
    SCHEDULE_MISMATCH = "Technical Schedule Mismatch"
    BOQ_ANOMALY = "BOQ / Cost Anomaly"
    IRC_NON_COMPLIANCE = "IRC / MoRTH Non-Compliance"
    MISSING_INFO = "Missing Information"


class OfficerStatus(str, Enum):
    PENDING = "Pending Review"
    ACCEPTED = "Accepted"
    MODIFIED = "Modified"
    DISMISSED = "Dismissed"


class DocumentCoverageRecord(BaseModel):
    filename: str
    filepath: str
    doc_role: str
    file_ext: str
    file_size_mb: float = 0.0
    total_units: int = 0  # pages for PDF, sheets for Excel, slides for PPTX
    parsed_units: int = 0
    unit_label: str = "Pages"
    status: str = "Parsed"  # Parsed | Partial (Bounded Large Drawing) | Skipped | Error
    extraction_method: str = "Deterministic"
    notes: str = ""


class ExtractedFact(BaseModel):
    fact_id: str
    domain: str  # project_meta | chainage | geometry | pavement | structure | boq | clearance
    metric: str
    value: Any
    unit: str = ""
    raw_snippet: str = ""
    source_file: str
    chapter_or_sheet: str = "General"
    page_no: str = "1"
    table_or_drawing_id: str = "N/A"
    confidence: float = 1.0
    extraction_method: str = "Deterministic"

    def format_citation(self) -> str:
        return f"{self.source_file} | {self.chapter_or_sheet} | Page {self.page_no} | {self.table_or_drawing_id}"


class StructureRecord(BaseModel):
    structure_id: str
    structure_type: str  # Major Bridge | Minor Bridge | ROB | RUB | VUP | LVUP | SVUP | Box Culvert | Pipe Culvert
    chainage_km: Optional[float] = None
    chainage_raw: str = ""
    span_arrangement: str = ""
    span_length_m: Optional[float] = None
    total_length_m: Optional[float] = None
    carriageway_width_m: Optional[float] = None
    skew_angle_deg: Optional[float] = None
    vertical_clearance_m: Optional[float] = None
    source_file: str = ""
    chapter_or_sheet: str = ""
    page_no: str = ""
    table_or_drawing_id: str = ""

    def format_citation(self) -> str:
        return f"{self.source_file} | {self.chapter_or_sheet} | Page {self.page_no} | {self.table_or_drawing_id}"


class CurveRecord(BaseModel):
    curve_id: str
    chainage_from_km: Optional[float] = None
    chainage_to_km: Optional[float] = None
    radius_m: Optional[float] = None
    design_speed_kmph: Optional[float] = None
    superelevation_pct: Optional[float] = None
    transition_length_m: Optional[float] = None
    deflection_angle_deg: Optional[float] = None
    source_file: str = ""
    sheet_name: str = ""
    row_no: int = 0

    def format_citation(self) -> str:
        return f"{self.source_file} | {self.sheet_name} | Row {self.row_no} | Curve {self.curve_id}"


class BOQLineItem(BaseModel):
    sheet_name: str
    row_no: int
    item_no: str
    description: str
    unit: str
    quantity: Optional[float] = None
    rate_inr: Optional[float] = None
    reported_amount_inr: Optional[float] = None
    computed_amount_inr: Optional[float] = None
    discrepancy_inr: float = 0.0
    formula_text: str = ""
    source_file: str = ""


class BOQSheetSummary(BaseModel):
    source_file: str
    sheet_name: str
    line_item_count: int = 0
    computed_total_inr: float = 0.0
    reported_total_inr: Optional[float] = None
    discrepancy_inr: float = 0.0
    arithmetic_mismatches: int = 0
    duplicate_items: int = 0


class BOQAuditSummary(BaseModel):
    source_files: List[str] = Field(default_factory=list)
    total_sheets_audited: int = 0
    total_line_items: int = 0
    computed_grand_total_inr: float = 0.0
    reported_abstract_total_inr: Optional[float] = None
    net_discrepancy_inr: float = 0.0
    net_discrepancy_crore: float = 0.0
    row_arithmetic_errors: int = 0
    duplicate_item_clusters: List[Dict[str, Any]] = Field(default_factory=list)
    sheet_summaries: List[BOQSheetSummary] = Field(default_factory=list)
    flagged_rows: List[BOQLineItem] = Field(default_factory=list)


class ReviewObservation(BaseModel):
    observation_id: str
    ai_tag: str = AI_ASSISTED_TAG
    severity: Severity
    category: ObservationCategory
    title: str
    source_evidence: str
    secondary_evidence: Optional[str] = None
    source_line_snippet: str = ""
    source_filepath: str = ""
    source_page_no: Optional[int] = None
    highlight_terms: List[str] = Field(default_factory=list)
    extracted_conflict: str
    applicable_standard: str
    standard_verification: str = "To be verified by officer"
    financial_impact_crore: Optional[float] = None
    suggested_action_en: str
    suggested_action_hi: str
    officer_status: OfficerStatus = OfficerStatus.PENDING
    officer_notes: str = ""
    rule_id: str = ""
    confidence_note: str = "Deterministic rule / cross-document verification"


class ParsedDPRBundle(BaseModel):
    project_name: str = "National Highway DPR Package"
    highway_id: str = "NH-Unknown"
    corridor_state: str = ""
    generated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    is_valid_dpr: bool = True
    domain_relevance_score: float = 1.0
    domain_validation_message: str = ""
    domain_signals_found: List[str] = Field(default_factory=list)
    coverage: List[DocumentCoverageRecord] = Field(default_factory=list)
    facts: List[ExtractedFact] = Field(default_factory=list)
    structures: List[StructureRecord] = Field(default_factory=list)
    curves: List[CurveRecord] = Field(default_factory=list)
    boq_audit: Optional[BOQAuditSummary] = None
    completeness_flags: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    raw_texts_preview: Dict[str, str] = Field(default_factory=dict)


class AuditReport(BaseModel):
    report_id: str
    project_name: str
    highway_id: str
    generated_at: str
    is_valid_dpr: bool = True
    domain_validation_message: str = ""
    ai_disclaimer: str = (
        f"{AI_ASSISTED_TAG} All observations are generated by deterministic rule checks "
        "and document-AI extractors for verification by NHAI Principal/Domain Experts and Appraisal Committees."
    )
    coverage_summary: Dict[str, Any] = Field(default_factory=dict)
    coverage_records: List[DocumentCoverageRecord] = Field(default_factory=list)
    observations: List[ReviewObservation] = Field(default_factory=list)
    triangulation_matrix: List[Dict[str, Any]] = Field(default_factory=list)
    boq_audit: Optional[BOQAuditSummary] = None
    completeness_flags: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
