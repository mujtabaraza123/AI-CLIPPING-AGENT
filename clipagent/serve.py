"""Runs the dashboard as a part of `clipagent start`, and ends with it however it ends."""

from __future__ import annotations

import os
import sys
import threading


def _end_with_parent() -> None:
    # The parent holds the other end of this pipe. The system closes it when the parent is gone, even when it was
    # killed. Without this, a leftover dashboard would block the next start.
    try:
        while sys.stdin.buffer.read(1024):
            pass
    finally:
        os._exit(0)


if __name__ == "__main__":
    from clipagent import quiet

    quiet.harmless_messages()

    from streamlit.web import cli

    threading.Thread(target=_end_with_parent, daemon=True).start()
    sys.argv = ["streamlit", *sys.argv[1:]]
    cli.main(prog_name="streamlit")
