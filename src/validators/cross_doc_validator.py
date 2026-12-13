"""Deterministic Cross-Document Triangulation Engine.

Compares extracted facts, structural dimensions, geometric parameters,
and BOQ/Cost totals across Main DPR, Schedules A/B/C/D, GADs, TCS, and Excel files.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List, Tuple

from src.extractors.boq_parser import CRORE_DIVISOR
from src.models import (
    ExtractedFact,
    ObservationCategory,
    ParsedDPRBundle,
    ReviewObservation,
    Severity,
    StructureRecord,
)


def _obs_id(counter: List[int]) -> str:
    counter[0] += 1
    return f"OBS-{counter[0]:03d}"


def _triangulate_scalar_metric(
    facts: List[ExtractedFact],
    metric: str,
    label: str,
    unit: str,
    tolerance: float,
    critical_delta: float,
    standard: str,
    obs_counter: List[int],
    observations: List[ReviewObservation],
    triangulation_matrix: List[Dict[str, Any]],
    filepath_by_name: Dict[str, str] | None = None,
) -> None:
    """Compares a scalar metric across distinct source documents."""
    matching = [f for f in facts if f.metric == metric and isinstance(f.value, (int, float))]
    if not matching:
        return

    # Keep one representative (latest/primary) value per source file + doc role
    by_source: Dict[str, ExtractedFact] = {}
    for f in matching:
        key = f.source_file
        if key not in by_source:
            by_source[key] = f

    vals = list(by_source.values())
    if len(vals) < 2:
        f0 = vals[0]
        triangulation_matrix.append(
            {
                "Parameter": label,
                "Sources Compared": f0.source_file,
                "Extracted Values": f"{f0.value} {unit}".strip(),
                "Max Variance": "N/A (Single Source)",
                "Status": "Single Source",
            }
        )
        return

    min_f = min(vals, key=lambda x: float(x.value))
    max_f = max(vals, key=lambda x: float(x.value))
    delta = round(float(max_f.value) - float(min_f.value), 3)

    summary_vals = " | ".join(f"{f.source_file}: {f.value} {unit}".strip() for f in vals)
    status = "Consistent" if delta <= tolerance else "Conflict Detected"
    triangulation_matrix.append(
        {
            "Parameter": label,
            "Sources Compared": f"{len(vals)} Documents",
            "Extracted Values": summary_vals,
            "Max Variance": f"{delta} {unit}".strip(),
            "Status": status,
        }
    )

    if delta > tolerance:
        sev = Severity.CRITICAL if delta >= critical_delta else Severity.MAJOR
        page_int = int(min_f.page_no) if str(min_f.page_no).isdigit() else None
        observations.append(
            ReviewObservation(
                observation_id=_obs_id(obs_counter),
                severity=sev,
                category=ObservationCategory.SCHEDULE_MISMATCH,
                title=f"Cross-Document Mismatch in {label}",
                source_evidence=min_f.format_citation(),
                secondary_evidence=max_f.format_citation(),
                source_line_snippet=f"{min_f.raw_snippet}  ||  {max_f.raw_snippet}".strip(" |"),
                source_filepath=(filepath_by_name or {}).get(min_f.source_file, ""),
                source_page_no=page_int,
                highlight_terms=[str(min_f.value), min_f.raw_snippet[:40]],
                extracted_conflict=(
                    f"{min_f.source_file} ({min_f.chapter_or_sheet}, Page {min_f.page_no}) states "
                    f"{min_f.value} {unit}; whereas {max_f.source_file} ({max_f.chapter_or_sheet}, Page {max_f.page_no}) "
                    f"states {max_f.value} {unit} (variance: {delta} {unit})."
                ),
                applicable_standard=standard,
                standard_verification="Cross-document comparison (verify authoritative schedule/drawing)",
                suggested_action_en=(
                    f"Reconcile {label} across {min_f.source_file} and {max_f.source_file} to a single "
                    f"verified design value and reissue updated Schedules/Drawings."
                ),
                suggested_action_hi=(
                    f"{min_f.source_file} और {max_f.source_file} के बीच {label} के मानों का मिलान कर "
                    f"सही डिज़ाइन मान सुनिश्चित करें तथा संशोधित अनुसूची/चित्र प्रस्तुत करें।"
                ),
                rule_id=f"XDOC-{metric.upper()}",
            )
        )


def _match_structure_key(s: StructureRecord) -> str:
    """Builds a canonical matching key using structure ID or rounded chainage + type."""
    sid = s.structure_id.upper().strip()
    if sid and not sid.startswith(("STR-", "DRG-", "MAJ-", "MIN-", "BOX-", "PIP-")):
        return f"ID:{sid}"
    if s.chainage_km is not None:
        # Bucket to nearest 0.1 km for cross-document matching
        ch_bucket = round(s.chainage_km, 1)
        t_norm = "BRIDGE" if "bridge" in s.structure_type.lower() else s.structure_type.upper()[:6]
        return f"CH:{ch_bucket:.1f}:{t_norm}"
    return f"RAW:{sid}:{s.source_file}:{s.page_no}"


def _triangulate_structures(
    structures: List[StructureRecord],
    obs_counter: List[int],
    observations: List[ReviewObservation],
    triangulation_matrix: List[Dict[str, Any]],
) -> None:
    grouped: Dict[str, List[StructureRecord]] = defaultdict(list)
    for s in structures:
        grouped[_match_structure_key(s)].append(s)

    for key, recs in grouped.items():
        # Merge multiple extractions of the same structure within the same source file
        by_file: Dict[str, StructureRecord] = {}
        for r in recs:
            if r.source_file not in by_file:
                by_file[r.source_file] = r.model_copy()
            else:
                existing = by_file[r.source_file]
                for attr in ("span_length_m", "carriageway_width_m", "vertical_clearance_m", "skew_angle_deg", "total_length_m"):
                    if getattr(existing, attr) is None and getattr(r, attr) is not None:
                        setattr(existing, attr, getattr(r, attr))
                        existing.table_or_drawing_id = r.table_or_drawing_id
        if len(by_file) < 2:
            continue

        distinct = list(by_file.values())
        label_id = distinct[0].structure_id or key

        # Check span_length_m, carriageway_width_m, vertical_clearance_m, skew_angle_deg
        checks = [
            ("span_length_m", "Span Length (m)", 0.1, Severity.CRITICAL, "Schedule-B vs GAD consistency (To be verified by officer)"),
            ("carriageway_width_m", "Structure Carriageway/Deck Width (m)", 0.1, Severity.CRITICAL, "Schedule-B vs GAD deck width (To be verified by officer)"),
            ("vertical_clearance_m", "Vertical Clearance (m)", 0.05, Severity.CRITICAL, "Schedule-B vs GAD vertical clearance (To be verified by officer)"),
            ("skew_angle_deg", "Skew Angle (deg)", 0.5, Severity.MAJOR, "Schedule-B vs GAD skew angle (To be verified by officer)"),
        ]
        for attr, attr_label, tol, sev, std in checks:
            populated = [(r, getattr(r, attr)) for r in distinct if getattr(r, attr) is not None]
            if len(populated) < 2:
                continue
            min_r, min_v = min(populated, key=lambda x: float(x[1]))
            max_r, max_v = max(populated, key=lambda x: float(x[1]))
            diff = round(float(max_v) - float(min_v), 3)
            triangulation_matrix.append(
                {
                    "Parameter": f"Structure {label_id} — {attr_label}",
                    "Sources Compared": f"{min_r.source_file} vs {max_r.source_file}",
                    "Extracted Values": f"{min_r.source_file}: {min_v} | {max_r.source_file}: {max_v}",
                    "Max Variance": f"{diff}",
                    "Status": "Consistent" if diff <= tol else "Conflict Detected",
                }
            )
            if diff > tol:
                observations.append(
                    ReviewObservation(
                        observation_id=_obs_id(obs_counter),
                        severity=sev,
                        category=ObservationCategory.SCHEDULE_MISMATCH,
                        title=f"Structural Dimension Mismatch on {label_id} ({attr_label})",
                        source_evidence=min_r.format_citation(),
                        secondary_evidence=max_r.format_citation(),
                        extracted_conflict=(
                            f"{min_r.source_file} ({min_r.table_or_drawing_id}, Page {min_r.page_no}) states "
                            f"{attr_label} = {min_v}; whereas {max_r.source_file} ({max_r.table_or_drawing_id}, "
                            f"Page {max_r.page_no}) states {max_v} (difference: {diff})."
                        ),
                        applicable_standard=std,
                        suggested_action_en=(
                            f"Reconcile {attr_label} for structure {label_id} between {min_r.source_file} and "
                            f"{max_r.source_file} before NIT / Bid Schedule finalization."
                        ),
                        suggested_action_hi=(
                            f"निविदा/अनुसूची-B को अंतिम रूप देने से पूर्व संरचना {label_id} के लिए {min_r.source_file} "
                            f"और {max_r.source_file} के बीच {attr_label} की विसंगति को ठीक करें।"
                        ),
                        rule_id=f"XDOC-STR-{attr.upper()}",
                    )
                )


def _audit_boq_and_cost(
    bundle: ParsedDPRBundle,
    obs_counter: List[int],
    observations: List[ReviewObservation],
    triangulation_matrix: List[Dict[str, Any]],
) -> None:
    audit = bundle.boq_audit
    if audit is None:
        return

    # 1. Row-level Qty x Rate != Amount mismatches
    if audit.flagged_rows:
        total_row_disc_inr = sum(abs(r.discrepancy_inr) for r in audit.flagged_rows)
        total_row_disc_cr = round(total_row_disc_inr / CRORE_DIVISOR, 4)
        sample_rows = "; ".join(
            f"{r.sheet_name} Row {r.row_no} ({r.item_no}): Qty {r.quantity} x Rate {r.rate_inr:,.2f} = "
            f"Rs. {r.computed_amount_inr:,.2f}, Reported Rs. {r.reported_amount_inr:,.2f}"
            for r in audit.flagged_rows[:4]
        )
        observations.append(
            ReviewObservation(
                observation_id=_obs_id(obs_counter),
                severity=Severity.CRITICAL if total_row_disc_cr >= 0.5 else Severity.MAJOR,
                category=ObservationCategory.BOQ_ANOMALY,
                title=f"BOQ Line-Item Arithmetic Mismatches ({len(audit.flagged_rows)} Rows)",
                source_evidence=f"{audit.flagged_rows[0].source_file} | {audit.flagged_rows[0].sheet_name} | Row {audit.flagged_rows[0].row_no} | BOQ Table",
                extracted_conflict=f"{len(audit.flagged_rows)} BOQ rows exhibit Qty × Rate != Reported Amount. Examples: {sample_rows}",
                applicable_standard="MoRTH Standard Data Book & NHAI Financial Appraisal Manual (Cost Estimate Audit)",
                financial_impact_crore=total_row_disc_cr,
                suggested_action_en=(
                    f"Correct Excel formulas/hardcoded amounts in the {len(audit.flagged_rows)} flagged BOQ rows "
                    f"(cumulative absolute arithmetic variance: Rs. {total_row_disc_cr:.4f} Crore)."
                ),
                suggested_action_hi=(
                    f"चिह्नित {len(audit.flagged_rows)} BOQ पंक्तियों में मात्रा × दर की अंकगणितीय त्रुटि "
                    f"(कुल अंतर ₹ {total_row_disc_cr:.4f} करोड़) को सुधारें और सही एक्सेल सूत्र लागू करें।"
                ),
                rule_id="BOQ-ARITH-ROW",
            )
        )

    # 2. Abstract vs Computed Bill Sum Discrepancy
    if audit.reported_abstract_total_inr is not None and abs(audit.net_discrepancy_crore) > 0.05:
        rep_cr = round(audit.reported_abstract_total_inr / CRORE_DIVISOR, 4)
        comp_cr = round(audit.computed_grand_total_inr / CRORE_DIVISOR, 4)
        disc_cr = round(abs(audit.net_discrepancy_crore), 4)
        triangulation_matrix.append(
            {
                "Parameter": "BOQ Abstract vs Computed Bill Sum",
                "Sources Compared": ", ".join(audit.source_files),
                "Extracted Values": f"Abstract: Rs. {rep_cr:.2f} Cr | Computed Sum: Rs. {comp_cr:.2f} Cr",
                "Max Variance": f"Rs. {disc_cr:.4f} Cr",
                "Status": "Conflict Detected",
            }
        )
        observations.append(
            ReviewObservation(
                observation_id=_obs_id(obs_counter),
                severity=Severity.CRITICAL if disc_cr >= 1.0 else Severity.MAJOR,
                category=ObservationCategory.BOQ_ANOMALY,
                title="BOQ Abstract of Cost vs Sum of Bill Sheets Mismatch",
                source_evidence=f"{', '.join(audit.source_files)} | Abstract of Cost | Page 1 | Summary Table",
                extracted_conflict=(
                    f"Reported Abstract of Cost = Rs. {rep_cr:.4f} Crore; Recomputed sum of all audited BOQ line items = "
                    f"Rs. {comp_cr:.4f} Crore (Net Discrepancy = Rs. {audit.net_discrepancy_crore:+.4f} Crore)."
                ),
                applicable_standard="NHAI Cost Estimate Scrutiny Guidelines & GFR / MoRTH Standard Specifications",
                financial_impact_crore=disc_cr,
                suggested_action_en=(
                    f"Reconcile Abstract of Cost total (Rs. {rep_cr:.2f} Cr) with underlying Bill sheet totals "
                    f"(Rs. {comp_cr:.2f} Cr) and resolve the Rs. {disc_cr:.4f} Cr discrepancy prior to SFC/PIB appraisal."
                ),
                suggested_action_hi=(
                    f"SFC/PIB मूल्यांकन से पहले संक्षेप लागत (₹ {rep_cr:.2f} करोड़) और बिल शीट योग "
                    f"(₹ {comp_cr:.2f} करोड़) के बीच ₹ {disc_cr:.4f} करोड़ के अंतर का समाधान करें।"
                ),
                rule_id="BOQ-ABSTRACT-SUM",
            )
        )
    elif audit.reported_abstract_total_inr is not None:
        rep_cr = round(audit.reported_abstract_total_inr / CRORE_DIVISOR, 2)
        comp_cr = round(audit.computed_grand_total_inr / CRORE_DIVISOR, 2)
        triangulation_matrix.append(
            {
                "Parameter": "BOQ Abstract vs Computed Bill Sum",
                "Sources Compared": ", ".join(audit.source_files),
                "Extracted Values": f"Abstract: Rs. {rep_cr:.2f} Cr | Computed Sum: Rs. {comp_cr:.2f} Cr",
                "Max Variance": f"Rs. {abs(audit.net_discrepancy_crore):.4f} Cr",
                "Status": "Consistent",
            }
        )

    # 3. Duplicate BOQ items
    if audit.duplicate_item_clusters:
        total_dup_cr = round(
            sum(c.get("potential_duplicate_exposure_crore", 0.0) for c in audit.duplicate_item_clusters),
            4,
        )
        top_dup = audit.duplicate_item_clusters[0]
        observations.append(
            ReviewObservation(
                observation_id=_obs_id(obs_counter),
                severity=Severity.MAJOR if total_dup_cr >= 0.25 else Severity.MINOR,
                category=ObservationCategory.BOQ_ANOMALY,
                title=f"Potential Duplicate BOQ Line Items Detected ({len(audit.duplicate_item_clusters)} Clusters)",
                source_evidence=f"{', '.join(audit.source_files)} | {', '.join(top_dup['locations'][:2])} | BOQ Item",
                extracted_conflict=(
                    f"Identical item description '{top_dup['description'][:90]}' appears {top_dup['occurrences']} times "
                    f"at {', '.join(top_dup['locations'])}; cumulative potential overlap = Rs. {total_dup_cr:.4f} Crore."
                ),
                applicable_standard="NHAI DPR Cost Estimate Audit (Prevention of Double Counting)",
                financial_impact_crore=total_dup_cr,
                suggested_action_en=(
                    "Verify whether repeated BOQ items represent distinct chainages/structures or double-counting; "
                    "add unique chainage qualifiers or remove duplicate entries."
                ),
                suggested_action_hi=(
                    "जांच करें कि क्या दोहराई गई BOQ मदें अलग-अलग चैनेज के लिए हैं या दोहरी प्रविष्टि हैं; "
                    "अनावश्यक दोहरी प्रविष्टि हटाएं।"
                ),
                rule_id="BOQ-DUPLICATE-ITEMS",
            )
        )


def _check_completeness(
    bundle: ParsedDPRBundle,
    obs_counter: List[int],
    observations: List[ReviewObservation],
) -> None:
    severity_map = {
        "geotech": (Severity.CRITICAL, "Geotechnical & Borehole Investigation Check (To be verified by officer)"),
        "road_safety_audit": (Severity.CRITICAL, "DPR Stage Road Safety Audit Check (To be verified by officer)"),
        "gad_included": (Severity.CRITICAL, "General Arrangement Drawings Completeness Check (To be verified by officer)"),
        "boq_included": (Severity.CRITICAL, "BOQ & Cost Estimate Completeness Check (To be verified by officer)"),
        "hydrology": (Severity.MAJOR, "Hydrological Study & HFL Check (To be verified by officer)"),
        "traffic_survey": (Severity.MAJOR, "Classified Traffic Volume Survey Check (To be verified by officer)"),
        "environmental_clearance": (Severity.MINOR, "Environmental / Forest Clearance Status Check (To be verified by officer)"),
        "utility_shifting": (Severity.MINOR, "Utility Shifting Estimates Check (To be verified by officer)"),
    }

    present_files = ", ".join(c.filename for c in bundle.coverage[:5])
    for key, info in bundle.completeness_flags.items():
        if info.get("present"):
            continue
        sev, std = severity_map.get(key, (Severity.MINOR, "NHAI DPR Completeness Checklist"))
        label = str(info.get("label", key))
        observations.append(
            ReviewObservation(
                observation_id=_obs_id(obs_counter),
                severity=sev,
                category=ObservationCategory.MISSING_INFO,
                title=f"Missing Mandatory DPR Documentation: {label}",
                source_evidence=f"Submitted DPR Package ({len(bundle.coverage)} Files: {present_files}) | Completeness Audit | N/A | Package Index",
                extracted_conflict=f"No verifiable evidence or chapter/appendix found for '{label}' across the {len(bundle.coverage)} parsed DPR files.",
                applicable_standard=std,
                suggested_action_en=f"Direct DPR Consultant to submit signed {label} report/annexure and update DPR Volume Index.",
                suggested_action_hi=f"DPR सलाहकार को निर्देश दें कि वे हस्ताक्षरित '{label}' रिपोर्ट/अनुलग्नक प्रस्तुत करें और DPR अनुक्रमणिका अद्यतन करें।",
                rule_id=f"COMP-MISSING-{key.upper()}",
            )
        )


def run_cross_document_validation(bundle: ParsedDPRBundle) -> Tuple[List[ReviewObservation], List[Dict[str, Any]]]:
    """Runs all deterministic cross-document triangulation checks on a ParsedDPRBundle."""
    observations: List[ReviewObservation] = []
    triangulation_matrix: List[Dict[str, Any]] = []
    obs_counter = [0]

    # Stop early if no valid Highway DPR documents were parsed (prevents fake missing-doc alerts on wrong data)
    if not bundle.is_valid_dpr:
        uploaded_list = ", ".join(f"{c.filename} [{c.status}]" for c in bundle.coverage[:6]) or "No files"
        observations.append(
            ReviewObservation(
                observation_id=_obs_id(obs_counter),
                severity=Severity.CRITICAL,
                category=ObservationCategory.MISSING_INFO,
                title="Invalid or Non-DPR Input Package Detected",
                source_evidence=f"Uploaded Input ({len(bundle.coverage)} File(s): {uploaded_list}) | Ingestion Gate | N/A | Package Index",
                extracted_conflict=bundle.domain_validation_message
                or "No valid National Highway DPR documents, BOQs, or technical schedules were detected in the input.",
                applicable_standard="NHAI DPR Submission Format & Scrutiny Gate",
                suggested_action_en=(
                    "Upload a valid National Highway DPR folder, .zip archive, or supported files "
                    "(PDF reports/schedules/drawings, Excel .xlsx BOQ/Curve Reports, PPTX, KMZ)."
                ),
                suggested_action_hi=(
                    "कृपया एक मान्य राष्ट्रीय राजमार्ग DPR फ़ोल्डर, .zip फ़ाइल या समर्थित दस्तावेज़ "
                    "(PDF रिपोर्ट/अनुसूची/चित्र, Excel BOQ, कर्व रिपोर्ट, PPTX, KMZ) अपलोड करें।"
                ),
                rule_id="GATE-INVALID-DPR",
            )
        )
        return observations, triangulation_matrix

    filepath_by_name = {c.filename: c.filepath for c in bundle.coverage}

    # 1. Scalar Cross-Document Triangulation
    _triangulate_scalar_metric(
        bundle.facts,
        "project_length_km",
        "Total Project Length",
        "km",
        tolerance=0.15,
        critical_delta=1.0,
        standard="NHAI DPR Manual & Schedule-A / Schedule-B Consistency",
        obs_counter=obs_counter,
        observations=observations,
        triangulation_matrix=triangulation_matrix,
        filepath_by_name=filepath_by_name,
    )
    _triangulate_scalar_metric(
        bundle.facts,
        "carriageway_width_m",
        "Carriageway Width",
        "m",
        tolerance=0.1,
        critical_delta=0.5,
        standard="IRC:SP:73-2018 / IRC:SP:84-2019 (To be verified by officer)",
        obs_counter=obs_counter,
        observations=observations,
        triangulation_matrix=triangulation_matrix,
        filepath_by_name=filepath_by_name,
    )
    _triangulate_scalar_metric(
        bundle.facts,
        "design_speed_kmph",
        "Design Speed",
        "km/h",
        tolerance=0.1,
        critical_delta=15.0,
        standard="Schedule-D / Design Drawings Consistency",
        obs_counter=obs_counter,
        observations=observations,
        triangulation_matrix=triangulation_matrix,
        filepath_by_name=filepath_by_name,
    )
    _triangulate_scalar_metric(
        bundle.facts,
        "total_crust_thickness_mm",
        "Total Pavement Crust Thickness",
        "mm",
        tolerance=5.0,
        critical_delta=40.0,
        standard="Pavement Design Report & Typical Cross Section Consistency",
        obs_counter=obs_counter,
        observations=observations,
        triangulation_matrix=triangulation_matrix,
        filepath_by_name=filepath_by_name,
    )
    _triangulate_scalar_metric(
        bundle.facts,
        "reported_project_cost_crore",
        "Reported Project / Civil Cost",
        "INR Crore",
        tolerance=1.5,
        critical_delta=10.0,
        standard="NHAI Financial Appraisal & Abstract of Cost Consistency",
        obs_counter=obs_counter,
        observations=observations,
        triangulation_matrix=triangulation_matrix,
        filepath_by_name=filepath_by_name,
    )

    # 2. Structural Dimensions (Schedule-B vs Main DPR vs GADs)
    _triangulate_structures(bundle.structures, obs_counter, observations, triangulation_matrix)

    # 3. BOQ & Cost Estimate Arithmetic Audit
    _audit_boq_and_cost(bundle, obs_counter, observations, triangulation_matrix)

    # 4. Mandatory Completeness Audit
    _check_completeness(bundle, obs_counter, observations)

    return observations, triangulation_matrix
