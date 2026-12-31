"""Hides a few known, harmless messages of other programs. Everything else is shown unchanged.

Each rule names one exact message. A rule that is too wide would hide a real error, so when in doubt: no rule."""

from __future__ import annotations

import logging
import os


class _TokenHint(logging.Filter):
    """'You are sending unauthenticated requests ... set a HF_TOKEN': the free models need no account."""

    def filter(self, record: logging.LogRecord) -> bool:
        text = record.getMessage()
        return not ("unauthenticated requests" in text and "HF_TOKEN" in text)


class _ClosedTab(logging.Filter):
    """Windows reports it as an error when the browser closes its connection, for example on a page reload."""

    def filter(self, record: logging.LogRecord) -> bool:
        error = record.exc_info[1] if record.exc_info else None
        return not (
            isinstance(error, (ConnectionResetError, ConnectionAbortedError))
            and "_call_connection_lost" in record.getMessage()
        )


def harmless_messages() -> None:
    """Call this before the libraries are loaded."""
    # Without developer mode, Windows cannot link files, so models are copied. That works as well.
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    for name, rule in (("huggingface_hub.utils._http", _TokenHint), ("asyncio", _ClosedTab)):
        logger = logging.getLogger(name)
        if not any(isinstance(f, rule) for f in logger.filters):
            logger.addFilter(rule())
