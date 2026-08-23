"""backend/ocr/engines/paddle_engine.py — PaddleOCR 3.x engine.

Written against the **PaddleOCR 3.x** API (installed: paddleocr 3.7 /
paddlepaddle 3.3), which differs from the 2.x API the legacy
``backend/ocr/providers/paddle_provider.py`` was written for:

    2.x                                   3.x
    ---------------------------------     ------------------------------------
    PaddleOCR(use_gpu=True, show_log=)     PaddleOCR(device="gpu"|"cpu")
    ocr.ocr(img, cls=True)                 ocr.predict(path)
    [[[bbox, (text, score)], ...]]         [{"rec_texts": [...],
                                             "rec_scores": [...],
                                             "rec_polys": [...]}]

The same code runs on a Mac (CPU) and on the GPU server with no edits — only
``OCR_DEVICE=gpu`` in the environment changes.

Environment:
    OCR_DEVICE    device string handed to PaddleOCR (default ``cpu``)
    OCR_LANG      recognition language (default ``en``)
    OCR_MAX_SIDE  longest edge before the input is downscaled (default ``2000``)
"""
from __future__ import annotations

import logging
import os
import shutil
import tempfile
import threading
import time
from pathlib import Path

from .base import OCREngine, OCRResult

logger = logging.getLogger("ocr.engines.paddle")

DEFAULT_DEVICE = "cpu"
DEFAULT_LANG = "en"
DEFAULT_MAX_SIDE = 2000

# Extensions PIL can measure/resize. Anything else (notably .pdf) is handed to
# PaddleOCR untouched, which rasterises it itself.
_RESIZABLE_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}


class PaddleEngine(OCREngine):
    """PaddleOCR 3.x text-recognition engine.

    The model is expensive to build (~20-25 s cold on CPU) and cheap to reuse,
    so exactly one instance should exist per process — see
    ``backend/ocr/engines/registry.py``. This class is thread-safe: ``load()``
    is guarded by a lock and ``predict`` is only called on a fully built model.
    """

    name = "paddle"

    def __init__(
        self,
        device: str | None = None,
        lang: str | None = None,
        max_side: int | None = None,
        use_textline_orientation: bool = False,
    ) -> None:
        self.device = (device or os.environ.get("OCR_DEVICE") or DEFAULT_DEVICE).strip()
        self.lang = (lang or os.environ.get("OCR_LANG") or DEFAULT_LANG).strip()
        self.max_side = int(max_side or os.environ.get("OCR_MAX_SIDE") or DEFAULT_MAX_SIDE)
        self.use_textline_orientation = use_textline_orientation
        self._ocr = None
        self._load_lock = threading.Lock()

    # ── lifecycle ────────────────────────────────────────────────────────
    @property
    def is_loaded(self) -> bool:
        return self._ocr is not None

    def load(self) -> None:
        """Build the PaddleOCR 3.x pipeline (idempotent, thread-safe)."""
        if self._ocr is not None:
            return
        with self._load_lock:
            if self._ocr is not None:  # another thread won the race
                return
            from paddleocr import PaddleOCR  # heavy import — deliberately lazy

            t0 = time.perf_counter()
            logger.info(
                "Loading PaddleOCR (device=%s, lang=%s, max_side=%d)...",
                self.device, self.lang, self.max_side,
            )
            # The doc-orientation / unwarping sub-models are extra downloads and
            # extra latency; lab reports are already upright after preprocessing.
            self._ocr = PaddleOCR(
                device=self.device,
                lang=self.lang,
                use_doc_orientation_classify=False,
                use_doc_unwarping=False,
                use_textline_orientation=self.use_textline_orientation,
            )
            logger.info("PaddleOCR loaded in %.2fs", time.perf_counter() - t0)

    # ── inference ────────────────────────────────────────────────────────
    def extract_text(self, image_path: str) -> OCRResult:
        """OCR the file at ``image_path``. See :meth:`OCREngine.extract_text`."""
        path = self.validate_image_path(image_path)
        self.load()

        t0 = time.perf_counter()
        tmp_dir: str | None = None
        try:
            target, tmp_dir = self._downscaled_copy(path)
            pages = self._ocr.predict(target)
        finally:
            if tmp_dir:
                shutil.rmtree(tmp_dir, ignore_errors=True)

        lines = self._pages_to_lines(pages)
        confidences = [ln["confidence"] for ln in lines]
        return OCRResult(
            text="\n".join(ln["text"] for ln in lines).strip(),
            lines=lines,
            confidence=round(sum(confidences) / len(confidences), 4) if confidences else 0.0,
            engine=self.name,
            processing_time_seconds=round(time.perf_counter() - t0, 3),
        )

    # ── helpers ──────────────────────────────────────────────────────────
    def _downscaled_copy(self, path: str) -> tuple[str, str | None]:
        """Return ``(path_to_ocr, temp_dir_to_delete)``.

        Oversized photos cost detection time without improving accuracy, so an
        image whose longest edge exceeds ``max_side`` is resized into a **temp
        copy**. The caller's file is never modified. Returns the original path
        (and ``None``) when no resize is needed or possible.
        """
        suffix = Path(path).suffix.lower()
        if suffix not in _RESIZABLE_SUFFIXES:
            return path, None
        try:
            from PIL import Image

            with Image.open(path) as img:
                width, height = img.size
                longest = max(width, height)
                if longest <= self.max_side:
                    return path, None
                scale = self.max_side / float(longest)
                new_size = (max(1, int(width * scale)), max(1, int(height * scale)))
                resized = img.convert("RGB").resize(new_size, Image.LANCZOS)
                tmp_dir = tempfile.mkdtemp(prefix="medvault_ocr_resize_")
                out = os.path.join(tmp_dir, f"resized{suffix if suffix != '.webp' else '.png'}")
                resized.save(out)
            logger.info("Downscaled %dx%d -> %dx%d for OCR", width, height, *new_size)
            return out, tmp_dir
        except Exception as e:  # resizing is an optimisation, never a hard failure
            logger.warning("Could not downscale %s (%s); using the original", path, e)
            return path, None

    @staticmethod
    def _pages_to_lines(pages) -> list[dict]:
        """Flatten PaddleOCR 3.x page results into JSON-safe line dicts."""
        lines: list[dict] = []
        for page in pages or []:
            texts = page.get("rec_texts") or []
            scores = page.get("rec_scores") or []
            polys = page.get("rec_polys")
            if polys is None:
                polys = []
            for idx, text in enumerate(texts):
                score = float(scores[idx]) if idx < len(scores) else 0.0
                bbox: list[list[int]] = []
                if idx < len(polys) and polys[idx] is not None:
                    # rec_polys entries are numpy arrays — cast to plain ints so
                    # the result survives JSON serialisation in the API layer.
                    bbox = [[int(pt[0]), int(pt[1])] for pt in polys[idx]]
                lines.append({
                    "text": text,
                    "confidence": round(score, 4),
                    "bbox": bbox,
                })
        return lines


__all__ = ["PaddleEngine"]
