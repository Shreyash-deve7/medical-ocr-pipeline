"""
ocr3_printed.py — Printed-text OCR, routed to the shared engine layer.

Previously this module called ``PaddleOCRProvider.extract_text(image, "image")``
with a numpy array against a ``(filepath, filetype)`` signature. The resulting
``TypeError`` was swallowed by a bare ``except Exception: pass``, so every
printed page came back as ``{"text": "", "engine": "fallback_empty"}`` and
looked like a document with no text rather than a broken call.

It now goes through ``backend/ocr/engines`` (see ``engines/base.py`` for the
path-only contract): the in-memory image is written to a temp file, the shared
engine instance runs OCR on that path, and failures propagate instead of being
silently converted into empty text.
"""
import os
import shutil
import tempfile
from typing import Any, Dict, Union

import cv2
import numpy as np

from .engines import get_engine

ENGINE_LABEL = "PaddleOCR-Basic"


def _as_path(image: Union[np.ndarray, str, os.PathLike]) -> tuple[str, str | None]:
    """Return ``(path, temp_dir_to_delete)`` for an ndarray or an existing path."""
    if isinstance(image, (str, os.PathLike)):
        return os.fspath(image), None
    if not isinstance(image, np.ndarray):
        raise TypeError(
            "extract_printed_text() expects a numpy image or a file path, "
            f"got {type(image).__name__}"
        )
    tmp_dir = tempfile.mkdtemp(prefix="medvault_printed_")
    path = os.path.join(tmp_dir, "page.png")
    if not cv2.imwrite(path, image):
        raise RuntimeError(f"Could not write the preprocessed image to {path}")
    return path, tmp_dir


def extract_printed_text(image: Union[np.ndarray, str, os.PathLike]) -> Dict[str, Any]:
    """Extract printed text from a preprocessed BGR image (or a file path).

    Returns:
        ``{"text": str, "confidence": float, "engine": str}``

    Raises:
        Whatever the engine raises — a failed OCR run is an error, not an
        empty document.
    """
    path, tmp_dir = _as_path(image)
    try:
        result = get_engine().extract_text(path)
    finally:
        if tmp_dir:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    return {
        "text": result.text.strip(),
        "confidence": result.confidence,
        "engine": ENGINE_LABEL,
    }
