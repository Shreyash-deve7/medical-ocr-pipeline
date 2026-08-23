"""backend/routes/ocr_routes.py — direct OCR endpoints.

    POST /api/ocr          upload a file, get its text back
    GET  /api/ocr/status   which engines exist and which are loaded

This is the thin HTTP shell around ``backend.ocr.engines``: it persists the
upload to a temp file (the engine layer is path-only by contract), runs the
**shared** engine instance so the model is loaded once per process, and
cleans up.

Failures surface as HTTP 500 carrying the real exception message. This layer
deliberately does not fall back to an empty result — a blank report that looks
successful is worse than an error.
"""
from __future__ import annotations

import logging
import os
import shutil
import tempfile
import time

from fastapi import APIRouter, File, HTTPException, Query, UploadFile

# The app is served as ``backend.main:app`` from the project root, so the
# ``backend.*`` namespace is the canonical one; the bare fallback keeps the
# module importable when only ``backend/`` is on sys.path (as some tests do).
try:
    from backend.ocr.engines import get_engine, status as engine_status
except ImportError:  # pragma: no cover - alternate sys.path layout
    from ocr.engines import get_engine, status as engine_status

logger = logging.getLogger("routes.ocr")

router = APIRouter()

ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp", ".pdf"}


@router.get("/api/ocr/status")
def ocr_status() -> dict:
    """Report the OCR engine registry state (no auth, no model load)."""
    return engine_status()


@router.post("/api/ocr")
async def run_ocr_endpoint(
    file: UploadFile = File(...),
    engine: str | None = Query(
        None,
        description="Engine name to use; defaults to the OCR_ENGINE environment setting.",
    ),
) -> dict:
    """Run OCR over an uploaded image / PDF and return the recognised text."""
    started = time.perf_counter()

    filename = file.filename or ""
    suffix = os.path.splitext(filename)[1].lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unsupported file type {suffix or '(none)'}. "
                f"Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
            ),
        )

    tmp_dir = tempfile.mkdtemp(prefix="medvault_ocr_upload_")
    try:
        tmp_path = os.path.join(tmp_dir, f"upload{suffix}")
        with open(tmp_path, "wb") as fh:
            shutil.copyfileobj(file.file, fh)
        if os.path.getsize(tmp_path) == 0:
            raise HTTPException(status_code=400, detail="Uploaded file is empty")

        try:
            ocr_engine = get_engine(engine)
        except ValueError as e:  # unknown engine name is a client error
            raise HTTPException(status_code=400, detail=str(e)) from e

        try:
            result = ocr_engine.extract_text(tmp_path)
        except HTTPException:
            raise
        except Exception as e:  # noqa: BLE001 - surface the real reason, never a blank result
            logger.exception("OCR failed for %s", filename)
            raise HTTPException(
                status_code=500,
                detail=f"OCR failed ({type(e).__name__}): {e}",
            ) from e

        return {
            "filename": filename,
            "engine": result.engine,
            "text": result.text,
            "confidence": result.confidence,
            "line_count": result.line_count,
            "ocr_seconds": result.processing_time_seconds,
            "total_seconds": round(time.perf_counter() - started, 3),
            "lines": result.lines,
        }
    finally:
        await file.close()
        shutil.rmtree(tmp_dir, ignore_errors=True)
