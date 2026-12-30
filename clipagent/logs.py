"""Logging to console and a rotating file, with credentials stripped from every record."""

from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

_PATTERNS = [
    re.compile(
        r"(?i)(access_token|refresh_token|client_secret|upload_id|id_token|api_key|password)"
        r"([\"']?\s*[=:]\s*[\"']?)[^\s\"'&,}]+"
    ),
    re.compile(r"(?i)\b(bearer|oauth)(\s+)[A-Za-z0-9._\-/+=|]{8,}"),
]
_BARE = re.compile(r"\b(ya29\.[\w\-.]+|EAA[A-Za-z0-9]{20,}|IGAA[\w\-]{20,}|1//[\w\-]{20,}|GOCSPX-[\w\-]+)")


def redact(text: str) -> str:
    for pattern in _PATTERNS:
        text = pattern.sub(r"\1\2[redacted]", text)
    return _BARE.sub("[redacted]", text)


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def setup_logging(logs_dir: Path, verbose: bool = False) -> None:
    logger = logging.getLogger("clipagent")
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    logs_dir.mkdir(parents=True, exist_ok=True)
    formatter = RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    handlers = (
        logging.StreamHandler(),
        RotatingFileHandler(logs_dir / "clipagent.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8"),
    )
    for handler in handlers:
        handler.setFormatter(formatter)
        logger.addHandler(handler)
