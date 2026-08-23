"""backend/ocr/engines/base.py — the OCR engine contract.

Every OCR backend in MedVault implements :class:`OCREngine` and returns an
:class:`OCRResult`. The contract exists to kill the class of bug where a
caller passed a decoded image (``np.ndarray``) to something that wanted a file
path, the resulting ``TypeError`` was swallowed by a blanket ``except``, and
the pipeline silently produced an empty report.

THE CONTRACT
------------
``extract_text`` takes a **file path** — a ``str`` (or ``os.PathLike``), never a
numpy array, never raw bytes. Anything else raises ``TypeError``. A path that
does not point at a readable file raises ``FileNotFoundError``. Engines never
return an empty ``OCRResult`` to paper over a failure: if OCR cannot run, the
exception propagates so the caller decides what to do with it.

Callers that hold an in-memory image are responsible for writing it to a temp
file first (see ``backend/ocr/ocr3_printed.py`` for the standard pattern).
"""
from __future__ import annotations

import os
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class OCRResult:
    """Normalised output of a single OCR run.

    Attributes:
        text: Full recognised text, one detected line per ``\\n``.
        lines: Per-line detail — ``{"text": str, "confidence": float,
            "bbox": list[list[int]]}``. JSON-serialisable (no numpy types).
        confidence: Mean per-line recognition confidence in ``[0, 1]``;
            ``0.0`` when nothing was recognised.
        engine: Name of the engine that produced this result (e.g. ``"paddle"``).
        processing_time_seconds: Wall-clock time of the OCR call, model load
            excluded when the model was already resident.
    """

    text: str = ""
    lines: list[dict[str, Any]] = field(default_factory=list)
    confidence: float = 0.0
    engine: str = ""
    processing_time_seconds: float = 0.0

    @property
    def line_count(self) -> int:
        return len(self.lines)

    def to_dict(self) -> dict[str, Any]:
        """Return a plain, JSON-serialisable dict (used by the API layer)."""
        return {
            "text": self.text,
            "lines": self.lines,
            "confidence": self.confidence,
            "engine": self.engine,
            "line_count": self.line_count,
            "processing_time_seconds": self.processing_time_seconds,
        }


class OCREngine(ABC):
    """Abstract base for every OCR backend.

    Subclasses set :attr:`name` and implement :meth:`load`, :meth:`is_loaded`
    and :meth:`extract_text`. Implementations must be safe to share across
    threads once loaded — the registry hands out one instance per process.
    """

    #: Short registry key, e.g. ``"paddle"``. Overridden by subclasses.
    name: str = "base"

    @abstractmethod
    def load(self) -> None:
        """Build the underlying model and hold it on the instance.

        Idempotent: calling it on an already-loaded engine is a no-op. Called
        eagerly at server startup (warmup) and lazily by :meth:`extract_text`.
        """

    @property
    @abstractmethod
    def is_loaded(self) -> bool:
        """True once :meth:`load` has successfully built the model."""

    @abstractmethod
    def extract_text(self, image_path: str) -> OCRResult:
        """Run OCR over the file at ``image_path`` and return an ``OCRResult``.

        Raises:
            TypeError: ``image_path`` is not a ``str`` / ``os.PathLike``.
            FileNotFoundError: the path does not point at an existing file.
        """

    # ── shared helper ────────────────────────────────────────────────────
    @staticmethod
    def validate_image_path(image_path: Any) -> str:
        """Enforce the path-only contract and return the path as a ``str``.

        This is the single place the contract is enforced, so every engine
        rejects a numpy array identically instead of each one inventing its own
        (or, worse, swallowing the error).
        """
        if isinstance(image_path, (str, os.PathLike)) and not isinstance(image_path, (bytes, bytearray)):
            path = os.fspath(image_path)
        else:
            raise TypeError(
                "OCREngine.extract_text() expects a file path (str or os.PathLike), "
                f"got {type(image_path).__name__}. In-memory images must be written "
                "to a temporary file first — this engine never accepts arrays or bytes."
            )
        if not path:
            raise ValueError("image_path must not be empty")
        if not os.path.isfile(path):
            raise FileNotFoundError(f"OCR input file does not exist: {path}")
        return path


__all__ = ["OCREngine", "OCRResult"]
