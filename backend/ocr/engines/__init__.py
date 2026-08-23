"""backend.ocr.engines — the OCR engine layer.

One contract (:class:`OCREngine` / :class:`OCRResult`), one shared model cache
(:func:`get_engine`). Import from here rather than from the submodules::

    from backend.ocr.engines import get_engine

    result = get_engine().extract_text("/path/to/report.png")
    print(result.text, result.confidence)

``extract_text`` always takes a file path — see ``base.py`` for the full
contract and the reasoning behind it.
"""
from .base import OCREngine, OCRResult
from .registry import available_engines, default_engine_name, get_engine, reset, status, warmup

__all__ = [
    "OCREngine",
    "OCRResult",
    "available_engines",
    "default_engine_name",
    "get_engine",
    "reset",
    "status",
    "warmup",
]
