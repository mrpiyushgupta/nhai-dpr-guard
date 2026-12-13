"""Optional Gemini Document-AI semantic auditor for deeper cross-chapter verification.

Only runs when Offline Mode is disabled AND a valid Gemini API key is supplied.
Strictly confined to extracted document previews and structured facts; every
returned finding is tagged [AI-Assisted — For Officer Review].
"""

from __future__ import annotations

import json
import os
from typing import List

from src.models import (
    ObservationCategory,
    ParsedDPRBundle,
    ReviewObservation,
    Severity,
)


def run_ai_semantic_audit(
    bundle: ParsedDPRBundle,
    api_key: str,
    start_obs_index: int = 1,
) -> List[ReviewObservation]:
    """Runs Gemini Document-AI verification on extracted DPR snippets and facts."""
    if not api_key or not bundle.is_valid_dpr or not bundle.raw_texts_preview:
        return []

    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)

        snippets_block = "\n\n".join(
            f"=== FILE: {fname} ===\n{txt[:2200]}"
            for fname, txt in list(bundle.raw_texts_preview.items())[:8]
        )
        facts_block = "\n".join(
            f"- {f.source_file} (Page {f.page_no}): {f.metric} = {f.value} {f.unit}"
            for f in bundle.facts[:40]
        )

        prompt = (
            "You are a Senior Highway Infrastructure Auditor for NHAI. "
            "Inspect ONLY the supplied DPR text excerpts and extracted facts below. "
            "Identify up to 3 high-confidence technical discrepancies or IRC/MoRTH concerns NOT already obvious from arithmetic, "
            "strictly grounded in the provided files (never invent values or cite unseen pages).\n"
            "Return JSON array of objects with keys: severity ('Critical'|'Major'|'Minor'|'Advisory'), "
            "category ('Technical Schedule Mismatch'|'BOQ / Cost Anomaly'|'IRC / MoRTH Non-Compliance'|'Missing Information'), "
            "title, source_evidence, extracted_conflict, applicable_standard, suggested_action_en, suggested_action_hi.\n\n"
            f"EXTRACTED FACTS:\n{facts_block}\n\nEXCERPTS:\n{snippets_block}"
        )

        resp = client.models.generate_content(
            model=os.environ.get("GEMINI_MODEL", "gemini-2.5-flash"),
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.0,
                response_mime_type="application/json",
            ),
        )
        items = json.loads(resp.text or "[]")
        if not isinstance(items, list):
            return []

        sev_map = {s.value.lower(): s for s in Severity}
        cat_map = {c.value.lower(): c for c in ObservationCategory}

        observations: List[ReviewObservation] = []
        idx = start_obs_index
        for item in items[:3]:
            if not isinstance(item, dict) or not item.get("title") or not item.get("source_evidence"):
                continue
            observations.append(
                ReviewObservation(
                    observation_id=f"OBS-{idx:03d}",
                    severity=sev_map.get(str(item.get("severity", "Advisory")).lower(), Severity.ADVISORY),
                    category=cat_map.get(str(item.get("category", "")).lower(), ObservationCategory.IRC_NON_COMPLIANCE),
                    title=str(item["title"]),
                    source_evidence=str(item["source_evidence"]),
                    extracted_conflict=str(item.get("extracted_conflict", "")),
                    applicable_standard=str(item.get("applicable_standard", "IRC / MoRTH DPR Guidelines")),
                    suggested_action_en=str(item.get("suggested_action_en", "")),
                    suggested_action_hi=str(item.get("suggested_action_hi", item.get("suggested_action_en", ""))),
                    rule_id="AI-SEMANTIC-CHECK",
                    confidence_note="Gemini Document-AI semantic audit (grounded in extracted excerpts)",
                )
            )
            idx += 1
        return observations
    except Exception:
        return []
