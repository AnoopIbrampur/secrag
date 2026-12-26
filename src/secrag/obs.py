"""One JSON line per request.

Question text is left out (only its length is logged) unless LOG_QUESTIONS=1,
and anything shaped like an API key is redacted.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import traceback

from . import config

logger = logging.getLogger("secrag.request")
if not logger.handlers:
    _handler = logging.StreamHandler(sys.stdout)
    _handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False

_SECRET = re.compile(r"AIza[0-9A-Za-z_\-]{10,}|AQ\.Ab[0-9A-Za-z_\-]{10,}|sk-ant-[0-9A-Za-z_\-]{10,}"
                     r"|(?<=key=)[^&\s'\"]+", re.I)


def redact(text: str) -> str:
    if config.GEMINI_API_KEY:
        text = text.replace(config.GEMINI_API_KEY, "***")
    return _SECRET.sub("***", text)


def log_questions() -> bool:
    return os.getenv("LOG_QUESTIONS") == "1"


def where(error: BaseException) -> dict:
    """Type and location only: an exception message can contain the question."""
    frames = traceback.extract_tb(error.__traceback__)
    last = frames[-1] if frames else None
    return {"error_type": type(error).__name__,
            "error_at": f"{os.path.basename(last.filename)}:{last.lineno}" if last else None}


def emit(event: str, **fields) -> None:
    record = {"event": event, **{k: v for k, v in fields.items() if v is not None}}
    logger.info(redact(json.dumps(record, default=str)))
