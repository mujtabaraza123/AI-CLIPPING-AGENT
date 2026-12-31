"""Downloads the free speech models and shows how far it is. They are large, and silence looks like a crash."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path

SAY_EVERY = 10  # seconds


class _Counter:
    """Collects what the download library reports through its progress bars."""

    def __init__(self) -> None:
        self.done = self.total = 0.0


def _bar(counter: _Counter):
    from faster_whisper.utils import disabled_tqdm

    class Bar(disabled_tqdm):
        """Draws nothing. The bar that counts written bytes is copied into the counter."""

        def __init__(self, *args, **kwargs):
            kwargs.pop("name", None)
            super().__init__(*args, **kwargs)
            text = str(kwargs.get("desc") or "").lower()
            self.watched = kwargs.get("unit") == "B" and not text.startswith("downloading bytes")
            self.count = kwargs.get("initial") or 0

        def update(self, n=1):
            if self.watched:
                self.count += n or 0
                self.refresh()

        def refresh(self, *args, **kwargs):
            if self.watched:
                counter.done, counter.total = self.count, self.total or 0

    return Bar


def describe(done: float, total: float, seconds: float) -> str:
    """One line of progress, also when the size is not known yet."""
    if done <= 0 or total <= 0:
        return f"connecting ({seconds:.0f} seconds so far)" if seconds < 60 else "waiting for the internet"
    text = f"{done / 1e6:.0f} of {total / 1e6:.0f} MB ({min(done / total, 1):.0%})"
    if 0.01 < done / total < 1 and seconds >= SAY_EVERY:
        left = seconds * (total - done) / done
        text += f", about {left / 60:.0f} minutes left" if left > 90 else ", less than 2 minutes left"
    return text


def is_present(name: str) -> bool:
    if Path(name).is_dir():
        return True
    try:
        from faster_whisper.utils import download_model

        download_model(name, local_files_only=True)
        return True
    except Exception:  # the hub client raises many unrelated types for "not here"
        return False


def fetch(name: str, say: Callable[[str], None]) -> None:
    """Download a model unless it is here, and report progress. Errors are passed on."""
    if is_present(name):
        return
    from faster_whisper import utils

    counter, finished, started = _Counter(), threading.Event(), time.monotonic()

    def report() -> None:
        while not finished.wait(SAY_EVERY):
            say(f"Speech model {name}: {describe(counter.done, counter.total, time.monotonic() - started)}")

    say(f"Downloading the free speech model {name}. This happens only once.")
    original = getattr(utils, "disabled_tqdm", None)
    if original is not None:
        utils.disabled_tqdm = _bar(counter)  # the library offers no other way to see its progress
    threading.Thread(target=report, daemon=True).start()
    try:
        utils.download_model(name)
    finally:
        finished.set()
        if original is not None:
            utils.disabled_tqdm = original
    say(f"Speech model {name} is ready ({(time.monotonic() - started) / 60:.0f} minutes).")
