"""Small things on the owner's own screen. The dashboard runs on the same computer as the program."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from .errors import ClipAgentError


def folder_command(path: Path) -> list[str] | str:
    """The command that shows a file in Explorer, Finder or the Linux file manager."""
    if sys.platform == "win32":
        return f'explorer /select,"{path}"'  # as one text: Explorer has its own rules for quotation marks
    if sys.platform == "darwin":
        return ["open", "-R", str(path)]
    return ["xdg-open", str(path.parent)]


def show_in_folder(path: Path) -> None:
    if not path.exists():
        raise ClipAgentError(f"The file {path.name} is not there any more")
    try:
        subprocess.Popen(folder_command(path), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as exc:
        raise ClipAgentError(f"The folder could not be opened. The clip is here: {path}") from exc


def connect_youtube() -> None:
    """Open Google's consent page through a separate program, so that the dashboard does not wait for it."""
    subprocess.Popen(
        [sys.executable, "-m", "clipagent.cli", "connect", "youtube", "--from-dashboard"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
