"""Localhost-bound FastAPI REST Service for NHAI DPR-Guard.

Security:
- Binds strictly to 127.0.0.1 (localhost only)
- Does NOT expose arbitrary filesystem path reads or unauthenticated rule persistence
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from pydantic import BaseModel

from src.audit_engine import run_full_dpr_audit
from src.demo.sample_generator import ensure_demo_dataset
from src.knowledge_base.clause_retriever import HybridClauseRetriever
from src.runtime_capabilities import get_runtime_capabilities
from src.validators.living_rulebook import compile_circular_to_rule


app = FastAPI(
    title="NHAI DPR-Guard API (Localhost)",
    version="1.0.0",
    description="Hybrid Deterministic + Document-AI Validation API for National Highway DPRs",
)


class CircularPreviewRequest(BaseModel):
    circular_ref: str = ""
    circular_text: str


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "bind": "127.0.0.1",
        "engine": "NHAI DPR-Guard Hybrid Deterministic Validator",
        "capabilities": get_runtime_capabilities(),
    }


@app.post("/audit/demo")
def audit_demo() -> dict:
    demo_dir = ensure_demo_dataset(Path(__file__).resolve().parent / "sample_data" / "generated" / "demo_nh44b")
    _, report = run_full_dpr_audit([demo_dir], project_name="NH-44B Synthetic Demo Package")
    return report.model_dump()


@app.get("/clauses/search")
def search_clauses(q: str, top_k: int = 5) -> dict:
    return {"query": q, "results": HybridClauseRetriever().search(q, top_k=top_k)}


@app.post("/rules/preview")
def preview_compiled_rule(req: CircularPreviewRequest) -> dict:
    """Compiles a circular snippet into JSON preview without mutating disk rules."""
    rule = compile_circular_to_rule(req.circular_text, circular_ref=req.circular_ref)
    return {"rule": rule, "persisted": False}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
