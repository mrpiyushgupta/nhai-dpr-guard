"""Living Rulebook: Converts pasted MoRTH/NHAI policy circulars into active JSON validation rules.

Supports both:
1. Deterministic rule compiler (offline, zero API key required)
2. Optional Gemini structured JSON extraction when enabled with API key
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List

from src.knowledge_base.clause_retriever import CUSTOM_RULES_PATH


METRIC_PATTERNS = [
    ("vup_vertical_clearance_m", ["vup", "vehicular underpass", "vertical clearance"], "m"),
    ("paved_shoulder_width_m", ["paved shoulder"], "m"),
    ("carriageway_width_m", ["carriageway width", "carriageway"], "m"),
    ("formation_width_m", ["formation width", "roadway width"], "m"),
    ("bridge_carriageway_width_m", ["bridge deck", "bridge width", "bridge carriageway"], "m"),
    ("min_curve_radius_m", ["curve radius", "horizontal curve", "minimum radius"], "m"),
    ("max_gradient_pct", ["gradient", "longitudinal slope"], "%"),
    ("max_superelevation_pct", ["superelevation"], "%"),
    ("subgrade_cbr_pct", ["cbr", "subgrade cbr"], "%"),
    ("total_crust_thickness_mm", ["crust thickness", "pavement thickness", "total crust"], "mm"),
    ("bc_thickness_mm", ["bituminous concrete", "bc thickness", "wearing course"], "mm"),
    ("design_speed_kmph", ["design speed"], "km/h"),
]


def _compile_circular_deterministic(
    circular_text: str,
    circular_ref: str = "",
) -> Dict[str, Any]:
    text = circular_text.strip()
    text_l = text.lower()

    # Detect metric
    metric = "total_crust_thickness_mm"
    unit = "mm"
    for m_key, keywords, m_unit in METRIC_PATTERNS:
        if any(k in text_l for k in keywords):
            metric = m_key
            unit = m_unit
            break

    # Detect operator
    operator = ">="
    if any(k in text_l for k in ["maximum", "not exceed", "shall not be more than", "capped at", "at most", "<="]):
        operator = "<="

    # Extract primary numeric threshold matching unit
    num_match = re.search(
        r"(\d{1,4}(?:\.\d{1,2})?)\s*(?:mm|m|km/h|kmph|%|percent)?\b",
        text,
        re.IGNORECASE,
    )
    # Prefer numbers immediately adjacent to unit or minimum/maximum keywords
    targeted = re.search(
        r"(?:minimum|min\.?|maximum|max\.?|at\s+least|not\s+exceed|shall\s+be)\s*(?:of|:)?\s*(\d{1,4}(?:\.\d{1,2})?)\s*(mm|m|km/h|kmph|%)?",
        text,
        re.IGNORECASE,
    )
    threshold = 0.0
    if targeted:
        threshold = float(targeted.group(1))
        if targeted.group(2):
            unit = targeted.group(2)
    elif num_match:
        threshold = float(num_match.group(1))

    # Extract circular reference if not supplied
    if not circular_ref:
        ref_m = re.search(
            r"((?:MoRTH|NHAI|IRC)[^\n,;]{0,55}(?:Circular|No\.?|Policy|20\d{2})[^\n,;]{0,25})",
            text,
            re.IGNORECASE,
        )
        circular_ref = ref_m.group(1).strip() if ref_m else "NHAI / MoRTH Policy Circular (Custom)"

    sev = "Critical" if any(k in text_l for k in ["mandatory", "shall", "critical", "must", "safety"]) else "Major"
    rule_suffix = re.sub(r"[^A-Z0-9]+", "", metric.upper())[:8]
    rule_id = f"CUSTOM-{rule_suffix}-{abs(hash(text)) % 900 + 100}"

    return {
        "rule_id": rule_id,
        "standard": circular_ref,
        "clause": "Dynamic Policy Circular Mandate",
        "title": f"Circular Mandate: {metric.replace('_', ' ').title()} ({operator} {threshold} {unit})",
        "applicable_configs": ["all"],
        "metric": metric,
        "operator": operator,
        "threshold": threshold,
        "recommended_value": threshold,
        "unit": unit,
        "severity": sev,
        "description": text[:280],
        "action_en": f"Ensure {metric.replace('_', ' ')} complies with {operator} {threshold} {unit} per {circular_ref}.",
        "action_hi": f"{circular_ref} के अनुसार सुनिश्चित करें कि {metric.replace('_', ' ')} मान {operator} {threshold} {unit} के अनुरूप हो।",
    }


def compile_circular_to_rule(
    circular_text: str,
    circular_ref: str = "",
    use_ai: bool = False,
    api_key: str = "",
) -> Dict[str, Any]:
    """Converts a MoRTH/NHAI circular snippet into a structured JSON rule."""
    if use_ai and api_key:
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=api_key)
            allowed_metrics = [m[0] for m in METRIC_PATTERNS]
            prompt = (
                "Convert the following Indian MoRTH/NHAI Highway Policy Circular into a strict JSON validation rule.\n"
                f"Allowed 'metric' values: {allowed_metrics}.\n"
                "Allowed 'operator' values: ['>=', '<=', '=='].\n"
                "Allowed 'severity' values: ['Critical', 'Major', 'Minor', 'Advisory'].\n"
                "Return ONLY valid JSON with keys: rule_id, standard, clause, title, metric, operator, threshold, "
                "unit, severity, description, action_en, action_hi.\n\n"
                f"Circular Reference: {circular_ref or 'Auto-detect'}\n"
                f"Circular Text:\n{circular_text}"
            )
            resp = client.models.generate_content(
                model=os.environ.get("GEMINI_MODEL", "gemini-2.5-flash"),
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.0,
                    response_mime_type="application/json",
                ),
            )
            parsed = json.loads(resp.text or "{}")
            if isinstance(parsed, dict) and parsed.get("metric") in allowed_metrics and "threshold" in parsed:
                parsed.setdefault("applicable_configs", ["all"])
                parsed.setdefault("recommended_value", parsed["threshold"])
                return parsed
        except Exception:
            pass

    return _compile_circular_deterministic(circular_text, circular_ref)


def load_custom_rules(path: Path | None = None) -> List[Dict[str, Any]]:
    target = path or CUSTOM_RULES_PATH
    if not target.exists():
        return []
    data = json.loads(target.read_text(encoding="utf-8"))
    return list(data.get("rules", []))


def save_custom_rule(rule: Dict[str, Any], path: Path | None = None) -> List[Dict[str, Any]]:
    target = path or CUSTOM_RULES_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    rules = load_custom_rules(target)
    rules = [r for r in rules if r.get("rule_id") != rule.get("rule_id")]
    rules.append(rule)
    target.write_text(json.dumps({"rules": rules}, indent=2, ensure_ascii=False), encoding="utf-8")
    return rules


def delete_custom_rule(rule_id: str, path: Path | None = None) -> List[Dict[str, Any]]:
    target = path or CUSTOM_RULES_PATH
    rules = [r for r in load_custom_rules(target) if r.get("rule_id") != rule_id]
    target.write_text(json.dumps({"rules": rules}, indent=2, ensure_ascii=False), encoding="utf-8")
    return rules
