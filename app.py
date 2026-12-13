"""NHAI DPR-Guard — Institutional DPR Appraisal & Validation Portal."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import List

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from src.audit_engine import evaluate_bundle, run_full_dpr_audit
from src.demo.sample_generator import ensure_demo_dataset
from src.extractors.evidence_crop import render_highlighted_pdf_crop
from src.knowledge_base.clause_retriever import HybridClauseRetriever
from src.models import (
    AI_ASSISTED_TAG,
    AuditReport,
    OfficerStatus,
    ParsedDPRBundle,
    Severity,
)
from src.reporters.export_memo import (
    export_deficiency_memo_pdf,
    export_report_excel,
    export_report_json,
)
from src.runtime_capabilities import get_runtime_capabilities
from src.validators.living_rulebook import (
    compile_circular_to_rule,
    delete_custom_rule,
    load_custom_rules,
    save_custom_rule,
)


load_dotenv()

st.set_page_config(
    page_title="NHAI DPR-Guard",
    page_icon=None,
    layout="wide",
    initial_sidebar_state="expanded",
)

# Cream & light-blue institutional stylesheet
st.markdown(
    """
    <style>
    .stApp {
        background-color: #F4F7FB;
        color: #1E293B;
    }
    section[data-testid="stSidebar"] {
        background-color: #FAF7F0;
        border-right: 1px solid #DFD9CE;
    }
    .block-container {
        padding-top: 1.5rem;
        padding-bottom: 2rem;
        max-width: 1220px;
    }
    .portal-header {
        background-color: #FFFFFF;
        border: 1px solid #D6E0EB;
        border-top: 4px solid #12325B;
        border-radius: 6px;
        padding: 1.1rem 1.4rem;
        margin-bottom: 0.85rem;
    }
    .portal-eyebrow {
        font-size: 0.72rem;
        font-weight: 700;
        letter-spacing: 0.08em;
        text-transform: uppercase;
        color: #5B6B7C;
        margin-bottom: 0.25rem;
    }
    .portal-title {
        font-family: Georgia, "Times New Roman", serif;
        font-size: 1.6rem;
        font-weight: 700;
        color: #12325B;
        margin: 0;
        line-height: 1.2;
    }
    .portal-subtitle {
        font-size: 0.88rem;
        color: #475569;
        margin-top: 0.28rem;
        margin-bottom: 0;
    }
    .notice-bar {
        background-color: #FAF7F0;
        border: 1px solid #E2D9C5;
        border-left: 3px solid #9A6700;
        color: #4A3B18;
        font-size: 0.82rem;
        padding: 0.5rem 0.9rem;
        border-radius: 4px;
        margin-bottom: 0.9rem;
    }
    .coverage-bar {
        background-color: #FFFFFF;
        border: 1px solid #CFE0D5;
        border-left: 4px solid #1F6F50;
        color: #194D39;
        font-size: 0.88rem;
        font-weight: 600;
        padding: 0.6rem 1rem;
        border-radius: 4px;
        margin-bottom: 1rem;
    }
    .coverage-bar.invalid {
        border-color: #E9B9B4;
        border-left-color: #9B2C2C;
        color: #7F1D1D;
        background-color: #FDF4F3;
    }
    .kpi-card {
        background-color: #FFFFFF;
        border: 1px solid #D6E0EB;
        border-radius: 6px;
        padding: 0.8rem 1rem;
        margin-bottom: 0.6rem;
    }
    .kpi-label {
        font-size: 0.73rem;
        text-transform: uppercase;
        letter-spacing: 0.05em;
        color: #64748B;
        font-weight: 600;
    }
    .kpi-value {
        font-size: 1.4rem;
        font-weight: 700;
        color: #12325B;
        margin-top: 0.15rem;
    }
    .kpi-value.crit { color: #9B2C2C; }
    .kpi-value.maj { color: #9C4221; }
    .obs-meta {
        font-size: 0.78rem;
        color: #475569;
        margin-bottom: 0.25rem;
    }
    .pill {
        display: inline-block;
        padding: 2px 7px;
        border-radius: 3px;
        font-size: 0.72rem;
        font-weight: 700;
        letter-spacing: 0.03em;
        margin-right: 6px;
    }
    .pill-critical { background: #FBE9E7; color: #9B2C2C; border: 1px solid #E9B9B4; }
    .pill-major    { background: #FEF1E6; color: #9C4221; border: 1px solid #EFC9A9; }
    .pill-minor    { background: #FDF8E4; color: #805B10; border: 1px solid #E9D99B; }
    .pill-advisory { background: #EBF3FA; color: #1E4E79; border: 1px solid #C2D8EC; }
    .pill-tag      { background: #F1F5F9; color: #475569; border: 1px solid #CBD5E1; font-weight: 500; }
    .obs-field {
        font-size: 0.85rem;
        color: #1E293B;
        margin: 0.25rem 0;
        line-height: 1.45;
    }
    .conflict-box {
        background-color: #FAF7F0;
        border: 1px solid #E5DEC9;
        border-radius: 4px;
        padding: 0.55rem 0.75rem;
        font-size: 0.85rem;
        color: #1E293B;
        margin: 0.4rem 0;
    }
    .snippet-box {
        background-color: #F8FAFC;
        border: 1px solid #E2E8F0;
        border-radius: 4px;
        padding: 0.45rem 0.7rem;
        font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
        font-size: 0.78rem;
        color: #334155;
        margin: 0.3rem 0;
    }
    .action-box {
        background-color: #F4F7FB;
        border: 1px solid #D6E0EB;
        border-radius: 4px;
        padding: 0.55rem 0.75rem;
        font-size: 0.85rem;
        color: #12325B;
        margin-top: 0.35rem;
    }
    div[data-testid="stTabs"] button {
        font-weight: 600;
        font-size: 0.88rem;
        color: #475569;
    }
    div[data-testid="stTabs"] button[aria-selected="true"] {
        color: #12325B;
        border-bottom-color: #12325B;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

EXPORTS_DIR = Path(__file__).resolve().parent / "exports"


def _severity_pill(sev: Severity) -> str:
    cls = {
        Severity.CRITICAL: "pill-critical",
        Severity.MAJOR: "pill-major",
        Severity.MINOR: "pill-minor",
        Severity.ADVISORY: "pill-advisory",
    }.get(sev, "pill-advisory")
    return f"<span class='pill {cls}'>{sev.value.upper()}</span>"


def _kpi(label: str, value: str, variant: str = "") -> str:
    cls = f"kpi-value {variant}".strip()
    return f"<div class='kpi-card'><div class='kpi-label'>{label}</div><div class='{cls}'>{value}</div></div>"


def _save_uploaded_items(uploaded_items: list, base_dir: Path) -> List[Path]:
    """Safely writes uploaded files (including nested directory uploads) inside base_dir."""
    saved: List[Path] = []
    for uf in uploaded_items:
        norm = uf.name.replace("\\", "/").lstrip("/")
        if len(norm) >= 2 and norm[1] == ":":
            norm = norm[2:].lstrip("/")
        raw_parts = [p for p in norm.split("/") if p not in ("", ".", "..") and ":" not in p]
        if not raw_parts:
            raw_parts = ["uploaded_file"]
        dest = base_dir.joinpath(*raw_parts)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(uf.getbuffer())
        saved.append(dest)
    return saved


def _run_with_progress(paths: List[Path], project_title: str, use_ai: bool, api_key: str) -> None:
    prog = st.progress(0, text="Discovering DPR files...")

    def _on_progress(done: int, total: int, fname: str) -> None:
        pct = min(100, int((done / max(1, total)) * 90))
        prog.progress(pct, text=f"Parsed {done}/{total}: {fname}")

    bundle, report = run_full_dpr_audit(
        paths,
        project_name=project_title,
        use_ai_vision=use_ai,
        api_key=api_key,
        progress_callback=_on_progress,
    )
    prog.progress(100, text="Validation complete.")
    prog.empty()
    st.session_state.bundle = bundle
    st.session_state.report = report


if "bundle" not in st.session_state:
    st.session_state.bundle = None
if "report" not in st.session_state:
    st.session_state.report = None
if "compiled_rule_draft" not in st.session_state:
    st.session_state.compiled_rule_draft = None

# Header
st.markdown(
    """
    <div class="portal-header">
        <div class="portal-eyebrow">National Highways Authority of India</div>
        <h1 class="portal-title">DPR-Guard — Technical & Financial Scrutiny Portal</h1>
        <p class="portal-subtitle">Cross-document triangulation, BOQ arithmetic audit, and IRC / MoRTH screening with source-locked evidence.</p>
    </div>
    """,
    unsafe_allow_html=True,
)

# Sidebar
with st.sidebar:
    st.markdown("### Input Package")
    mode = st.radio(
        "Source",
        [
            "Local DPR Folder Path",
            "Upload Folder",
            "Upload Files / ZIP",
            "Synthetic Demo (Offline Fixture)",
            "Load Local Saved Output (exports/)",
        ],
        label_visibility="collapsed",
    )

    project_title = st.text_input("Project Name", value="National Highway DPR Appraisal")

    st.markdown("---")
    lang_mode = st.radio("Observation Language", ["English", "Hindi", "Bilingual"], horizontal=True)
    offline_only = st.toggle("Offline Mode (No External API)", value=True)
    api_key = ""
    if not offline_only:
        api_key = st.text_input(
            "Gemini API Key",
            value=os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY") or "",
            type="password",
        )

    st.markdown("---")
    if mode == "Load Local Saved Output (exports/)":
        local_jsons = sorted(EXPORTS_DIR.glob("*.json")) if EXPORTS_DIR.exists() else []
        if local_jsons:
            chosen_json = st.selectbox("Saved Audit JSON", [p.name for p in local_jsons])
            if st.button("Load Saved Audit", type="primary", width="stretch"):
                loaded_report = AuditReport.model_validate_json(
                    (EXPORTS_DIR / chosen_json).read_text(encoding="utf-8")
                )
                st.session_state.report = loaded_report
                st.session_state.bundle = None
        else:
            st.caption("No saved JSON outputs found in local exports/ folder yet.")

    elif mode == "Local DPR Folder Path":
        folder_input = st.text_area(
            "Folder path(s), one per line",
            value="",
            placeholder="./sample_data/dpr_package",
            height=90,
        )
        if st.button("Run Audit", type="primary", width="stretch"):
            paths = [Path(line.strip().strip('"')) for line in folder_input.splitlines() if line.strip()]
            existing = [p for p in paths if p.exists()]
            if not existing:
                st.error("No valid folder paths found on this machine.")
            else:
                _run_with_progress(existing, project_title, not offline_only, api_key)

    elif mode == "Upload Folder":
        dir_files = st.file_uploader(
            "Select a DPR folder (subfolders included)",
            type=None,
            accept_multiple_files="directory",
            help="Supports folders up to 2 GB total. For huge CAD folders on disk, Local DPR Folder Path is faster.",
        )
        if st.button("Run Audit", type="primary", width="stretch", disabled=not dir_files):
            with tempfile.TemporaryDirectory() as tmpdir:
                saved = _save_uploaded_items(dir_files, Path(tmpdir))
                _run_with_progress(saved, project_title, not offline_only, api_key)

    elif mode == "Upload Files / ZIP":
        uploaded = st.file_uploader(
            "Select DPR files or a .zip archive (up to 2 GB)",
            type=None,
            accept_multiple_files=True,
        )
        if st.button("Run Audit", type="primary", width="stretch", disabled=not uploaded):
            with tempfile.TemporaryDirectory() as tmpdir:
                saved = _save_uploaded_items(uploaded, Path(tmpdir))
                _run_with_progress(saved, project_title, not offline_only, api_key)

    else:
        st.caption("Generates a small synthetic NH-44B offline test package (not real NHAI data).")
        if st.button("Run Synthetic Demo", type="primary", width="stretch"):
            demo_dir = ensure_demo_dataset(
                Path(__file__).resolve().parent / "sample_data" / "generated" / "demo_nh44b"
            )
            _run_with_progress([demo_dir], "NH-44B Synthetic Demo Package", not offline_only, api_key)

    if st.session_state.bundle is not None:
        if st.button("Re-Run Rules Only", width="stretch"):
            st.session_state.report = evaluate_bundle(
                st.session_state.bundle,
                use_ai_semantic=not offline_only,
                api_key=api_key,
            )

# Main Audit Workspace
report: AuditReport | None = st.session_state.report
bundle: ParsedDPRBundle | None = st.session_state.bundle

if report is None:
    st.markdown(
        f"<div class='notice-bar'><b>{AI_ASSISTED_TAG}:</b> Findings assist NHAI appraisal officers and require human verification before issuing deficiency memos.</div>",
        unsafe_allow_html=True,
    )
    st.write(
        "Choose **Local DPR Folder Path**, **Upload Folder**, **Upload Files / ZIP**, or **Synthetic Demo (Offline Fixture)** "
        "in the left sidebar to audit a DPR package."
    )
    st.stop()

st.markdown(
    f"<div class='notice-bar'><b>{AI_ASSISTED_TAG}:</b> Every finding links to source citations. Unverified IRC/MoRTH clause thresholds are marked <i>To be verified by officer</i>.</div>",
    unsafe_allow_html=True,
)

cov = report.coverage_summary
if not report.is_valid_dpr or cov.get("parsed_files", 0) == 0:
    st.markdown(
        f"<div class='coverage-bar invalid'>Invalid / Non-DPR Input: {cov.get('badge_text', '')} &nbsp;|&nbsp; Size: {cov.get('total_size_mb', 0)} MB</div>",
        unsafe_allow_html=True,
    )
    st.error(report.domain_validation_message or "No valid National Highway DPR files could be verified.")
else:
    st.markdown(
        f"<div class='coverage-bar'>Coverage: {cov.get('badge_text', '')} &nbsp;|&nbsp; Highway: {report.highway_id} &nbsp;|&nbsp; Size: {cov.get('total_size_mb', 0)} MB</div>",
        unsafe_allow_html=True,
    )

crit_cnt = sum(1 for o in report.observations if o.severity == Severity.CRITICAL)
maj_cnt = sum(1 for o in report.observations if o.severity == Severity.MAJOR)

if not report.is_valid_dpr:
    boq_card_val = "N/A"
elif report.boq_audit is None or report.boq_audit.total_line_items == 0:
    boq_card_val = "Not Audited"
elif report.boq_audit.reported_abstract_total_inr is None:
    if report.boq_audit.flagged_rows:
        row_cr = sum(abs(r.discrepancy_inr) for r in report.boq_audit.flagged_rows) / 1e7
        boq_card_val = f"Row Err: Rs. {row_cr:.2f} Cr"
    else:
        boq_card_val = "No Abstract"
else:
    boq_card_val = f"Rs. {report.boq_audit.net_discrepancy_crore:+.2f} Cr"

c1, c2, c3, c4 = st.columns(4)
c1.markdown(_kpi("Total Findings", str(len(report.observations))), unsafe_allow_html=True)
c2.markdown(_kpi("Critical", str(crit_cnt), "crit"), unsafe_allow_html=True)
c3.markdown(_kpi("Major", str(maj_cnt), "maj"), unsafe_allow_html=True)
c4.markdown(_kpi("BOQ Variance", boq_card_val), unsafe_allow_html=True)

# Tabs ordered per appraisal workflow: 1. Triangulation, 2. BOQ, 3. Observations (All + IRC), 4. Rulebook, 5. Export
tab_tri, tab_boq, tab_obs, tab_rules, tab_export = st.tabs(
    ["Cross-Doc Triangulation", "BOQ Audit", "Observations & Evidence", "Living Rulebook", "Export"]
)

# TAB 1: Cross-Doc Triangulation & Coverage
with tab_tri:
    st.markdown("#### Cross-Document Triangulation Matrix")
    if report.triangulation_matrix:
        st.dataframe(pd.DataFrame(report.triangulation_matrix), width="stretch", hide_index=True)
    else:
        st.write("No multi-document parameter pairs detected.")

    st.markdown("#### Mandatory DPR Completeness Checklist")
    comp_rows = [
        {
            "Requirement": info["label"],
            "Status": "Present" if info["present"] else "Missing",
            "Supporting Files": ", ".join(info["evidence"]) or "None",
        }
        for info in report.completeness_flags.values()
    ]
    st.dataframe(pd.DataFrame(comp_rows), width="stretch", hide_index=True)

    st.markdown("#### File Coverage Ledger")
    st.dataframe(
        pd.DataFrame([c.model_dump() for c in report.coverage_records]),
        width="stretch",
        hide_index=True,
    )

    with st.expander("System Runtime Capabilities & Skipped Components"):
        st.dataframe(pd.DataFrame(get_runtime_capabilities()), width="stretch", hide_index=True)

# TAB 2: BOQ Audit
with tab_boq:
    boq = report.boq_audit
    if boq is None:
        st.write("No Excel BOQ or cost estimate files were found in this package.")
    else:
        b1, b2, b3, b4 = st.columns(4)
        b1.markdown(_kpi("Sheets Audited", str(boq.total_sheets_audited)), unsafe_allow_html=True)
        b2.markdown(_kpi("Items Checked", str(boq.total_line_items)), unsafe_allow_html=True)
        b3.markdown(_kpi("Computed Total", f"Rs. {boq.computed_grand_total_inr / 1e7:.2f} Cr"), unsafe_allow_html=True)
        abs_txt = f"Rs. {boq.reported_abstract_total_inr / 1e7:.2f} Cr" if boq.reported_abstract_total_inr else "Not Found"
        b4.markdown(_kpi("Abstract Total", abs_txt), unsafe_allow_html=True)

        st.markdown("#### Sheet-Wise Reconciliation")
        if boq.sheet_summaries:
            st.dataframe(pd.DataFrame([s.model_dump() for s in boq.sheet_summaries]), width="stretch", hide_index=True)

        st.markdown(f"#### Arithmetic Mismatches ({len(boq.flagged_rows)})")
        if boq.flagged_rows:
            st.dataframe(pd.DataFrame([r.model_dump() for r in boq.flagged_rows]), width="stretch", hide_index=True)
        else:
            st.success("No row-level Qty × Rate mismatches found.")

        st.markdown(f"#### Duplicate Item Clusters ({len(boq.duplicate_item_clusters)})")
        if boq.duplicate_item_clusters:
            st.dataframe(pd.DataFrame(boq.duplicate_item_clusters), width="stretch", hide_index=True)
        else:
            st.success("No duplicate BOQ items found.")

# TAB 3: Observations & Visual Source Evidence
with tab_obs:
    fc1, fc2 = st.columns(2)
    with fc1:
        sev_filter = st.multiselect("Severity", [s.value for s in Severity], default=[s.value for s in Severity])
    with fc2:
        cats = sorted({o.category.value for o in report.observations})
        cat_filter = st.multiselect("Category", cats, default=cats)

    fc3, fc4 = st.columns(2)
    with fc3:
        stat_opts = [s.value for s in OfficerStatus]
        stat_filter = st.multiselect("Officer Review Status", stat_opts, default=stat_opts)
    with fc4:
        search_q = st.text_input("Search", "", placeholder="Keyword, file, or clause")

    filtered = [
        o
        for o in report.observations
        if o.severity.value in sev_filter
        and o.category.value in cat_filter
        and o.officer_status.value in stat_filter
        and (
            not search_q.strip()
            or search_q.lower()
            in f"{o.title} {o.source_evidence} {o.extracted_conflict} {o.applicable_standard}".lower()
        )
    ]
    st.caption(f"Showing {len(filtered)} of {len(report.observations)} observations.")

    for obs in filtered:
        with st.container(border=True):
            h_left, h_right = st.columns([4.2, 1.3])
            with h_left:
                st.markdown(
                    f"<div class='obs-meta'><b>{obs.observation_id}</b> &nbsp;"
                    f"{_severity_pill(obs.severity)}"
                    f"<span class='pill pill-tag'>{obs.category.value}</span></div>"
                    f"<div style='font-size:1.02rem;font-weight:700;color:#12325B;margin-bottom:0.35rem;'>{obs.title}</div>",
                    unsafe_allow_html=True,
                )
            with h_right:
                cur = stat_opts.index(obs.officer_status.value)
                chosen = st.selectbox("Status", stat_opts, index=cur, key=f"st_{obs.observation_id}", label_visibility="collapsed")
                obs.officer_status = OfficerStatus(chosen)

            st.markdown(
                f"<div class='obs-field'><b>Source:</b> {obs.source_evidence}</div>"
                + (f"<div class='obs-field'><b>Compared With:</b> {obs.secondary_evidence}</div>" if obs.secondary_evidence else "")
                + f"<div class='obs-field'><b>Standard:</b> {obs.applicable_standard} &nbsp;<i>({obs.standard_verification})</i></div>"
                + (f"<div class='obs-field'><b>Financial Impact:</b> Rs. {obs.financial_impact_crore:.4f} Crore</div>" if obs.financial_impact_crore is not None else ""),
                unsafe_allow_html=True,
            )

            col_val, col_src = st.columns(2)
            with col_val:
                st.markdown(f"<div class='conflict-box'><b>Extracted Conflict:</b><br>{obs.extracted_conflict}</div>", unsafe_allow_html=True)
            with col_src:
                src_line = obs.source_line_snippet or "See referenced page / table."
                st.markdown(f"<div class='snippet-box'><b>Source Line:</b><br>{src_line}</div>", unsafe_allow_html=True)

            # Cropped highlighted page image when local PDF file is accessible
            if obs.source_filepath and obs.source_page_no and Path(obs.source_filepath).exists():
                with st.expander("View Highlighted Source Page Snippet"):
                    crop_png = render_highlighted_pdf_crop(
                        obs.source_filepath, obs.source_page_no, obs.highlight_terms
                    )
                    if crop_png:
                        st.image(crop_png, caption=f"{Path(obs.source_filepath).name} — Page {obs.source_page_no}", width="stretch")
                    else:
                        st.caption("Could not render page snippet for this file.")

            if lang_mode == "English":
                st.markdown(f"<div class='action-box'><b>Suggested Action:</b> {obs.suggested_action_en}</div>", unsafe_allow_html=True)
            elif lang_mode == "Hindi":
                st.markdown(f"<div class='action-box'><b>अनुशंसित कार्यवाही:</b> {obs.suggested_action_hi}</div>", unsafe_allow_html=True)
            else:
                st.markdown(
                    f"<div class='action-box'><b>Suggested Action (EN):</b> {obs.suggested_action_en}<br>"
                    f"<b>अनुशंसित कार्यवाही (HI):</b> {obs.suggested_action_hi}</div>",
                    unsafe_allow_html=True,
                )

            obs.officer_notes = st.text_input(
                "Officer Note",
                value=obs.officer_notes,
                key=f"note_{obs.observation_id}",
                placeholder="Optional appraisal remark...",
                label_visibility="collapsed",
            )

# TAB 4: Living Rulebook
with tab_rules:
    st.markdown("#### Add Rule from Policy Circular")
    circ_ref = st.text_input("Circular Reference", value="MoRTH Circular RW/NH-33044/14/2025")
    circ_text = st.text_area(
        "Circular Text",
        value="Minimum Bituminous Concrete (BC) thickness shall be 50 mm on National Highway corridors.",
        height=95,
    )
    if st.button("Compile to JSON Rule"):
        st.session_state.compiled_rule_draft = compile_circular_to_rule(
            circ_text, circular_ref=circ_ref, use_ai=not offline_only, api_key=api_key
        )

    if st.session_state.compiled_rule_draft is not None:
        edited = st.text_area(
            "Rule JSON",
            value=json.dumps(st.session_state.compiled_rule_draft, indent=2, ensure_ascii=False),
            height=210,
        )
        if st.button("Activate Rule & Re-Audit", type="primary", disabled=(bundle is None)):
            try:
                rule_obj = json.loads(edited)
                save_custom_rule(rule_obj)
                if bundle is not None:
                    st.session_state.report = evaluate_bundle(bundle)
                st.success(f"Activated {rule_obj.get('rule_id')}.")
                st.rerun()
            except Exception as exc:
                st.error(f"Invalid JSON: {exc}")

    custom_rules = load_custom_rules()
    if custom_rules:
        st.markdown("#### Active Custom Rules")
        for cr in custom_rules:
            rc1, rc2 = st.columns([5, 1])
            with rc1:
                st.write(f"**{cr.get('rule_id')}** — `{cr.get('metric')} {cr.get('operator')} {cr.get('threshold')} {cr.get('unit')}` ({cr.get('severity')})")
            with rc2:
                if st.button("Remove", key=f"del_{cr.get('rule_id')}"):
                    delete_custom_rule(str(cr.get("rule_id")))
                    if bundle is not None:
                        st.session_state.report = evaluate_bundle(bundle)
                    st.rerun()

    st.markdown("#### Search IRC / MoRTH Candidate Rulebook")
    clause_q = st.text_input("Clause keyword", "", placeholder="e.g., curve radius, VUP clearance, CBR")
    if clause_q.strip():
        hits = HybridClauseRetriever().search(clause_q, top_k=5)
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Rule ID": h["rule_id"],
                        "Standard": h["standard"],
                        "Threshold": f"{h['operator']} {h['threshold']} {h['unit']}",
                        "Verification": h.get("verification_status", "To be verified by officer"),
                        "Description": h["description"],
                    }
                    for h in hits
                ]
            ),
            width="stretch",
            hide_index=True,
        )

# TAB 5: Export
with tab_export:
    st.markdown("#### Download Audit Report")
    include_hi = st.checkbox("Include Hindi compliance actions in Excel and PDF", value=True)
    e1, e2, e3 = st.columns(3)
    with e1:
        st.download_button(
            "Download JSON",
            data=export_report_json(report),
            file_name=f"{report.report_id}_audit.json",
            mime="application/json",
            width="stretch",
        )
    with e2:
        st.download_button(
            "Download Excel (.xlsx)",
            data=export_report_excel(report, include_hindi=include_hi),
            file_name=f"{report.report_id}_register.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch",
        )
    with e3:
        st.download_button(
            "Download Deficiency Memo (.pdf)",
            data=export_deficiency_memo_pdf(report, bilingual_hindi=include_hi),
            file_name=f"{report.report_id}_memo.pdf",
            mime="application/pdf",
            width="stretch",
        )
