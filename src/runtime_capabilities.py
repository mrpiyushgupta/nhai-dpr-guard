"""Runtime capability and skipped-dependency tracker for NHAI DPR-Guard."""

from __future__ import annotations

import shutil
from typing import Dict, List

import pdfplumber


def get_runtime_capabilities() -> List[Dict[str, str]]:
    """Returns active vs skipped/unavailable components on the current host."""
    caps: List[Dict[str, str]] = [
        {
            "Component": "PyMuPDF + pdfplumber (PDF & Table Engine)",
            "Status": "Active",
            "Detail": f"pdfplumber {getattr(pdfplumber, '__version__', 'installed')}",
        }
    ]

    tess_path = shutil.which("tesseract")
    if tess_path:
        caps.append(
            {
                "Component": "Tesseract OCR Binary (pytesseract)",
                "Status": "Active",
                "Detail": tess_path,
            }
        )
    else:
        caps.append(
            {
                "Component": "Tesseract OCR Binary (pytesseract)",
                "Status": "Skipped (Unavailable)",
                "Detail": "System binary 'tesseract' not found on PATH; using PyMuPDF vector text + optional Vision-AI",
            }
        )

    return caps
