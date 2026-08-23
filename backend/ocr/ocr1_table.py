"""
ocr1_table.py — Table OCR: PP-Structure (primary) with text-line and Surya fallbacks.

The previous version called ``provider.extract_table_pp_structure(image)`` — one
positional argument short of the ``(filepath, filetype)`` signature, and with a
numpy array where a path was expected. The ``TypeError`` was swallowed by a bare
``except Exception: pass``, so the PP-Structure path never actually ran and every
table quietly fell through to Surya (itself usually absent) and returned empty.

The image is now written to a temp file once and reused by every stage, and the
PP-Structure call passes both arguments. PP-Structure ships only with PaddleOCR
2.x, so on the installed 3.x it reports unavailable and we fall back to the
shared engine layer, turning each recognised text line into a table row.
"""
import os
import shutil
import tempfile
from typing import Any, Dict

import cv2
import numpy as np

from .engines import get_engine
from .providers.surya_provider import _extract_table

PP_STRUCTURE_ENGINE = "PaddleOCR-PP-Structure"
LINES_ENGINE = "PaddleOCR-Lines"


def _write_tmp(image: np.ndarray) -> tuple[str, str]:
    """Persist a BGR ndarray to a temp PNG; returns ``(path, temp_dir)``."""
    tmp_dir = tempfile.mkdtemp(prefix="medvault_table_")
    path = os.path.join(tmp_dir, "page.png")
    if not cv2.imwrite(path, image):
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise RuntimeError("Could not write the preprocessed image to a temp file")
    return path, tmp_dir


def extract_table(image: np.ndarray) -> Dict[str, Any]:
    """Extract a table from a preprocessed BGR image.

    Order of attempts:
        1. PaddleOCR PP-Structure (real cell structure) — 2.x only.
        2. The shared OCR engine, one recognised line per row — degraded but
           non-empty, and the downstream extractor parses row text anyway.
        3. Surya table recognition.

    Returns:
        ``{"table": list[list[str]], "confidence": float, "engine": str}``
    """
    if not isinstance(image, np.ndarray):
        raise TypeError(
            f"extract_table() expects a numpy image, got {type(image).__name__}"
        )

    path, tmp_dir = _write_tmp(image)
    try:
        # ── 1. PP-Structure ────────────────────────────────────────────────
        try:
            from .providers.paddle_provider import PaddleOCRProvider

            provider = PaddleOCRProvider()
            rows = provider.extract_table_pp_structure(path, "image")
            if rows and isinstance(rows, list):
                return {
                    "table": rows,
                    "confidence": provider.table_confidence(rows),
                    "engine": PP_STRUCTURE_ENGINE,
                }
        except Exception as e:  # noqa: BLE001 - PP-Structure is optional; log and degrade
            import logging

            logging.getLogger("ocr.table").warning(
                "PP-Structure unavailable (%s: %s); falling back to line OCR",
                type(e).__name__, e,
            )

        # ── 2. Shared engine: one row per recognised line ──────────────────
        result = get_engine().extract_text(path)
        if result.lines:
            return {
                "table": [[line["text"]] for line in result.lines],
                "confidence": result.confidence,
                "engine": LINES_ENGINE,
            }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    # ── 3. Surya ───────────────────────────────────────────────────────────
    return _extract_table(image)
