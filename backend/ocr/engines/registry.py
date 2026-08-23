"""backend/ocr/engines/registry.py — the one place OCR models are cached.

Before this module the model cache lived in two places (``_OCR_INSTANCES`` in
``ocr/providers/paddle_provider.py`` and the wrapper caches in
``services/ocr_service.py``), so a process could end up holding two copies of
the same multi-hundred-MB model and "warm" requests still paid a cold load.
Everything that needs an OCR model now goes through :func:`get_engine`.

Adding an engine is a one-line change to ``_ENGINE_FACTORIES``; the factories
import lazily so registering ``surya``/``qwen`` later never slows down or
breaks startup for people who only have PaddleOCR installed.

Environment:
    OCR_ENGINE  default engine name (default ``paddle``)
"""
from __future__ import annotations

import logging
import threading
from typing import Callable

from .base import OCREngine, OCRResult  # noqa: F401  (re-exported via package)

logger = logging.getLogger("ocr.engines.registry")

DEFAULT_ENGINE = "paddle"


def _make_paddle() -> OCREngine:
    from .paddle_engine import PaddleEngine  # lazy: pulls in paddleocr

    return PaddleEngine()


#: name -> zero-arg factory. Extend here to add surya / qwen / tesseract.
_ENGINE_FACTORIES: dict[str, Callable[[], OCREngine]] = {
    "paddle": _make_paddle,
}

# Instantiated engines, one per name, shared process-wide.
_ENGINES: dict[str, OCREngine] = {}
_LOCK = threading.Lock()


def default_engine_name() -> str:
    """Name of the engine used when a caller does not name one."""
    import os

    return (os.environ.get("OCR_ENGINE") or DEFAULT_ENGINE).strip().lower()


def available_engines() -> list[str]:
    """Registered engine names, sorted."""
    return sorted(_ENGINE_FACTORIES)


def get_engine(name: str | None = None) -> OCREngine:
    """Return the shared engine instance for ``name`` (default: ``OCR_ENGINE``).

    Uses double-checked locking so concurrent requests during a cold start
    build the model exactly once instead of racing to build several.

    Raises:
        ValueError: ``name`` is not a registered engine.
    """
    key = (name or default_engine_name()).strip().lower()
    engine = _ENGINES.get(key)
    if engine is not None:
        return engine

    with _LOCK:
        engine = _ENGINES.get(key)  # another thread may have built it
        if engine is not None:
            return engine
        factory = _ENGINE_FACTORIES.get(key)
        if factory is None:
            raise ValueError(
                f"Unknown OCR engine {key!r}. Available: {available_engines()}"
            )
        engine = factory()
        _ENGINES[key] = engine
        return engine


def warmup(name: str | None = None) -> bool:
    """Build the model ahead of the first request. Never raises.

    Called from the FastAPI lifespan hook, where a missing model download or a
    broken GPU driver must not stop the server from coming up — the failure is
    logged and the first request retries the load.

    Returns:
        True if the engine is loaded when this returns, False otherwise.
    """
    try:
        engine = get_engine(name)
        engine.load()
        logger.info("OCR warmup complete: engine=%s", engine.name)
        return True
    except Exception as e:  # noqa: BLE001 - startup must never be blocked by OCR
        logger.warning("OCR warmup failed for engine=%s: %s", name or default_engine_name(), e)
        return False


def status() -> dict:
    """Registry snapshot for ``GET /api/ocr/status``.

    ``loaded`` reports every registered engine, so an engine that was never
    instantiated shows up as ``false`` instead of being absent.
    """
    return {
        "default_engine": default_engine_name(),
        "available": available_engines(),
        "loaded": {
            engine_name: bool(
                (inst := _ENGINES.get(engine_name)) is not None and inst.is_loaded
            )
            for engine_name in available_engines()
        },
    }


def reset() -> None:
    """Drop all cached engines. Intended for tests, not for request paths."""
    with _LOCK:
        _ENGINES.clear()


__all__ = [
    "available_engines",
    "default_engine_name",
    "get_engine",
    "reset",
    "status",
    "warmup",
]
