"""
backend/routes/pipeline_routes.py — POST /api/pipeline/run (Session 8).

The unified entry-point that orchestrates the full agentic DAG
(preprocess -> classify -> OCR router -> extract -> validate -> diagnose ->
[summary] -> [evaluate]) over an uploaded medical-lab image and returns a single
``PipelineResult`` JSON.

The heavy OCR / LLM paths live behind the existing offline agents (faked via
``ocr_router_agent.AGENT_FACTORIES`` in tests), so the default request path is
LLM-free / network-free / GPU-free. A malformed request returns 400 (missing
``doc_type`` / file) or 422 (unrecognised ``doc_type``); a genuine OCR failure
returns 500 carrying the real reason rather than a blank 200.

Also exposes ``/api/gpu/status`` and ``/api/gpu/preload`` so the frontend can
monitor and trigger GPU model loading (classifier CNN + PaddleOCR + Qwen-VL).
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

router = APIRouter()

# Accepted ``doc_type`` values for POST /api/pipeline/run.
#
# Derived from ``services.ocr_service.AutoOCRProvider._normalise_hint``, which
# routes: printed -> PRINTED_TEXT, table/tabular -> TABLE,
# handwritten -> HANDWRITTEN.
#
# ``auto`` is deliberately NOT accepted: ML auto-classification is disabled by
# design, so the caller states the document type and the model never guesses.
# ``printed_text`` is not accepted either — ``_normalise_hint`` currently maps
# it back to ``auto`` instead of ``PRINTED_TEXT``, so it would be rejected
# downstream; use ``printed``.
DOC_TYPES = ("printed", "table", "tabular", "handwritten")

_DOC_TYPE_DESCRIPTION = (
    "REQUIRED. The document type to OCR as. This pipeline does NOT auto-detect "
    "it — ML auto-classification is intentionally disabled, so the caller must "
    f"say which engine to route to. One of: {', '.join(DOC_TYPES)}. "
    "'printed' routes to PaddleOCR text recognition; 'table'/'tabular' route to "
    "table extraction; 'handwritten' routes to Qwen2.5-VL (requires a CUDA GPU). "
    "Omitting it returns 400; an unrecognised value returns 422."
)


@router.get("/api/gpu/status")
def gpu_status_endpoint():
    """Return the current GPU / model-load status (no auth required)."""
    from gpu_manager import gpu_status
    return gpu_status().to_dict()


@router.post("/api/gpu/preload")
def gpu_preload_endpoint():
    """Trigger eager GPU model preloading (classifier + PaddleOCR + Qwen-VL).

    Returns immediately; loading runs in a background thread. Poll
    ``/api/gpu/status`` to track progress.
    """
    from gpu_manager import preload_models
    preload_models(blocking=False)
    return {"status": "preload_started", "message": "Models are loading in the background. Poll /api/gpu/status for progress."}


@router.post("/api/pipeline/run")
async def run_pipeline_endpoint(
    file: UploadFile = File(...),
    doc_type: str = Form("", description=_DOC_TYPE_DESCRIPTION),
    evaluate: bool = Form(False, description="Merge Agent 7 evaluation metrics"),
    summary: bool = Form(False, description="Attach a doctor-facing summary"),
    use_graph: bool = Form(True, description="Orchestrate via the PipelineGraph DAG"),
    report_id: str = Form("", description="Optional: reuse stored OCR text for this report id instead of re-running OCR"),
):
    """
    Run the full pipeline over a multipart image upload.

    ``doc_type`` is required — see ``DOC_TYPES``. The pipeline never guesses the
    document type: auto-classification is intentionally disabled, so the caller
    picks the OCR engine by naming the document type.

    :returns: a ``PipelineResult`` JSON (preprocessing + classification +
        extracted LabReport + validation + diagnosis; summary/evaluation optional).

    When ``report_id`` is provided and the background upload task already
    produced OCR text for that report (``reports.ocr_text`` non-empty,
    ``status='done'``), the pipeline reuses the stored text and skips the
    expensive OCR step — making the doctor's "Run Pipeline" near-instant
    instead of re-running OCR on a cold GPU.

    Status codes: 400 when ``doc_type`` / the file is missing or empty, 422 for
    an unrecognised ``doc_type``, 500 when OCR itself fails (carrying the real
    reason — this endpoint never returns a blank 200 to hide a failure).
    """
    normalised_doc_type = (doc_type or "").strip().lower()
    if not normalised_doc_type:
        raise HTTPException(
            status_code=400,
            detail=(
                "doc_type is required (auto-classification is intentionally disabled). "
                f"Valid values: {', '.join(DOC_TYPES)}"
            ),
        )
    if normalised_doc_type not in DOC_TYPES:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Invalid doc_type '{doc_type}'. "
                f"Valid values: {', '.join(DOC_TYPES)}"
            ),
        )

    if file is None:
        raise HTTPException(status_code=400, detail="No image file provided")

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Empty image file")

    # Lazy import keeps the router importable without loading OCR/agent deps.
    try:
        from services.pipeline_service import run_pipeline
        result = run_pipeline(
            content,
            doc_type=normalised_doc_type,
            evaluate=evaluate,
            summary=summary,
            use_graph=use_graph,
            report_id=report_id or None,
        )
    except ValueError as e:
        # Bad input the OCR layer rejected (e.g. a blank doc_type).
        raise HTTPException(status_code=400, detail=f"Pipeline failed: {e}") from e
    except Exception as e:
        # A real failure inside the pipeline. Surface the actual reason rather
        # than a 200 carrying an empty report.
        raise HTTPException(
            status_code=500,
            detail=f"Pipeline failed ({type(e).__name__}): {e}",
        ) from e

    return result.to_dict()
