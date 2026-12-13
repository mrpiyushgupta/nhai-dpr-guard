"""IRC / MoRTH Technical Compliance Validator.

Evaluates extracted design parameters, horizontal curves, structures,
and completeness signals against the structured JSON rulebook (built-in + Living Rulebook).
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

from src.knowledge_base.clause_retriever import HybridClauseRetriever
from src.models import (
    ObservationCategory,
    ParsedDPRBundle,
    ReviewObservation,
    Severity,
)


def _compare(value: float, op: str, threshold: float) -> bool:
    if op == ">=":
        return value >= threshold
    if op == "<=":
        return value <= threshold
    if op == ">":
        return value > threshold
    if op == "<":
        return value < threshold
    if op == "==":
        return abs(value - threshold) < 1e-6
    return True


def _severity_from_str(s: str) -> Severity:
    mapping = {
        "critical": Severity.CRITICAL,
        "major": Severity.MAJOR,
        "minor": Severity.MINOR,
        "advisory": Severity.ADVISORY,
    }
    return mapping.get(s.strip().lower(), Severity.MAJOR)


def run_irc_compliance_checks(
    bundle: ParsedDPRBundle,
    retriever: HybridClauseRetriever | None = None,
    start_obs_index: int = 1,
) -> List[ReviewObservation]:
    """Evaluates all active IRC/MoRTH rules against extracted facts, curves, and structures."""
    kb = retriever or HybridClauseRetriever()
    kb.reload()
    rules = kb.rules

    observations: List[ReviewObservation] = []
    idx = start_obs_index

    def next_id() -> str:
        nonlocal idx
        oid = f"OBS-{idx:03d}"
        idx += 1
        return oid

    # Build lookup of scalar facts per metric + file paths for visual PDF crop
    facts_by_metric: Dict[str, List[Any]] = {}
    for f in bundle.facts:
        facts_by_metric.setdefault(f.metric, []).append(f)
    filepath_by_name = {c.filename: c.filepath for c in bundle.coverage}

    # Boolean completeness metrics
    bool_metrics = {
        "has_rsa_report": (1.0 if bundle.completeness_flags.get("road_safety_audit", {}).get("present") else 0.0, "Package Index"),
        "has_geotech_report": (1.0 if bundle.completeness_flags.get("geotech", {}).get("present") else 0.0, "Package Index"),
        "has_hydrology_report": (1.0 if bundle.completeness_flags.get("hydrology", {}).get("present") else 0.0, "Package Index"),
    }

    for rule in rules:
        metric = str(rule.get("metric", "")).strip()
        op = str(rule.get("operator", ">=")).strip()
        threshold = float(rule.get("threshold", 0.0))
        unit = str(rule.get("unit", ""))
        std_full = f"{rule.get('standard', '')} ({rule.get('clause', '')})".strip()
        ver_status = str(rule.get("verification_status", "To be verified by officer"))
        sev = _severity_from_str(str(rule.get("severity", "Major")))

        # 1. Special structure-level checks
        if metric == "vup_vertical_clearance_m":
            for s in bundle.structures:
                if "vup" in s.structure_type.lower() and "lvup" not in s.structure_type.lower() and "svup" not in s.structure_type.lower():
                    if s.vertical_clearance_m is not None and not _compare(s.vertical_clearance_m, op, threshold):
                        observations.append(
                            ReviewObservation(
                                observation_id=next_id(),
                                severity=sev,
                                category=ObservationCategory.IRC_NON_COMPLIANCE,
                                title=f"{rule.get('title')} — {s.structure_id}",
                                source_evidence=s.format_citation(),
                                extracted_conflict=(
                                    f"Extracted VUP vertical clearance for {s.structure_id} = {s.vertical_clearance_m} m; "
                                    f"Code requires {op} {threshold} m."
                                ),
                                applicable_standard=std_full,
                                suggested_action_en=str(rule.get("action_en", "")),
                                suggested_action_hi=str(rule.get("action_hi", "")),
                                rule_id=str(rule.get("rule_id", "")),
                            )
                        )
            continue

        if metric == "bridge_carriageway_width_m":
            for s in bundle.structures:
                if "bridge" in s.structure_type.lower() and s.carriageway_width_m is not None:
                    if not _compare(s.carriageway_width_m, op, threshold):
                        observations.append(
                            ReviewObservation(
                                observation_id=next_id(),
                                severity=sev,
                                category=ObservationCategory.IRC_NON_COMPLIANCE,
                                title=f"{rule.get('title')} — {s.structure_id}",
                                source_evidence=s.format_citation(),
                                extracted_conflict=(
                                    f"Extracted bridge width for {s.structure_id} = {s.carriageway_width_m} m; "
                                    f"Code requires {op} {threshold} m."
                                ),
                                applicable_standard=std_full,
                                suggested_action_en=str(rule.get("action_en", "")),
                                suggested_action_hi=str(rule.get("action_hi", "")),
                                rule_id=str(rule.get("rule_id", "")),
                            )
                        )
            continue

        # 2. Curve-level checks across CurveReport Excel (using IRC:SP:73 R_min = V^2 / (127 * (e_max + f_max)))
        if metric == "min_curve_radius_m" and bundle.curves:
            violating_curves = []
            for c in bundle.curves:
                if c.radius_m is None:
                    continue
                if c.design_speed_kmph and c.design_speed_kmph > 0:
                    # IRC formula: R_min = V^2 / (127 * (0.07 + 0.15)), rounded to nearest 5 m
                    r_req = max(15.0, round((c.design_speed_kmph ** 2) / (127.0 * 0.22), 1))
                    # At V=100 km/h, IRC:SP:73 specifies absolute minimum 250 m
                    if abs(c.design_speed_kmph - 100.0) < 1e-3:
                        r_req = max(r_req, threshold)
                else:
                    r_req = threshold
                if c.radius_m < r_req:
                    violating_curves.append((c, r_req))
            if violating_curves:
                worst, worst_req = min(violating_curves, key=lambda pair: pair[0].radius_m or 99999.0)
                examples = ", ".join(f"{c.curve_id} (R={c.radius_m}m < {req}m)" for c, req in violating_curves[:4])
                observations.append(
                    ReviewObservation(
                        observation_id=next_id(),
                        severity=sev,
                        category=ObservationCategory.IRC_NON_COMPLIANCE,
                        title=f"{rule.get('title')} ({len(violating_curves)} Non-Compliant Curves)",
                        source_evidence=worst.format_citation(),
                        extracted_conflict=(
                            f"{len(violating_curves)} horizontal curves have radius below IRC minimum (R_min = V^2 / 127(e+f)). "
                            f"Minimum observed: {worst.curve_id} = {worst.radius_m} m (req >= {worst_req} m). Examples: {examples}"
                        ),
                        applicable_standard=std_full,
                        suggested_action_en=str(rule.get("action_en", "")),
                        suggested_action_hi=str(rule.get("action_hi", "")),
                        rule_id=str(rule.get("rule_id", "")),
                    )
                )
            continue

        if metric == "max_superelevation_pct" and bundle.curves:
            violating_se = [
                c for c in bundle.curves if c.superelevation_pct is not None and not _compare(c.superelevation_pct, op, threshold)
            ]
            if violating_se:
                worst = max(violating_se, key=lambda c: c.superelevation_pct or 0.0)
                observations.append(
                    ReviewObservation(
                        observation_id=next_id(),
                        severity=sev,
                        category=ObservationCategory.IRC_NON_COMPLIANCE,
                        title=f"{rule.get('title')} ({len(violating_se)} Curves)",
                        source_evidence=worst.format_citation(),
                        extracted_conflict=(
                            f"{len(violating_se)} curves exceed maximum superelevation {threshold}%. "
                            f"Peak: {worst.curve_id} = {worst.superelevation_pct}%."
                        ),
                        applicable_standard=std_full,
                        suggested_action_en=str(rule.get("action_en", "")),
                        suggested_action_hi=str(rule.get("action_hi", "")),
                        rule_id=str(rule.get("rule_id", "")),
                    )
                )
            continue

        # 3. Boolean completeness rules (already flagged by missing info if 0, skip duplicate if standard rule)
        if metric in bool_metrics:
            continue

        # 4. General scalar facts check
        matched_facts = facts_by_metric.get(metric, [])
        if not matched_facts:
            continue

        # Deduplicate by source file + value
        seen_pairs = set()
        for f in matched_facts:
            if not isinstance(f.value, (int, float)):
                continue
            val = float(f.value)
            pair = (f.source_file, val)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            if not _compare(val, op, threshold):
                page_int = int(f.page_no) if str(f.page_no).isdigit() else None
                observations.append(
                    ReviewObservation(
                        observation_id=next_id(),
                        severity=sev,
                        category=ObservationCategory.IRC_NON_COMPLIANCE,
                        title=f"{rule.get('title')}",
                        source_evidence=f.format_citation(),
                        source_line_snippet=f.raw_snippet,
                        source_filepath=filepath_by_name.get(f.source_file, ""),
                        source_page_no=page_int,
                        highlight_terms=[str(f.value), f.raw_snippet[:40]],
                        extracted_conflict=(
                            f"Extracted {metric} in {f.source_file} = {val} {unit}; "
                            f"candidate threshold requires {op} {threshold} {unit}."
                        ),
                        applicable_standard=std_full,
                        standard_verification=ver_status,
                        suggested_action_en=str(rule.get("action_en", "")),
                        suggested_action_hi=str(rule.get("action_hi", "")),
                        rule_id=str(rule.get("rule_id", "")),
                    )
                )

    return observations
