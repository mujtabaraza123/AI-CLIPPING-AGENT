"""The watch folder: videos put there are processed by themselves.

The person declares once that everything in this folder is their own. That statement is stored like any other
authorization, and revoking it ends the watching. Files in the folder are only read, never moved or deleted."""

from __future__ import annotations

import os
import time
from pathlib import Path

from . import ingest, rights
from .config import Settings
from .db import Database
from .errors import DuplicateError, PermanentError
from .jobs import enqueue

SUFFIXES = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}
SETTLED = 15  # seconds without a change: the file has been copied completely
_KEY = "watch_folder"


def current(db: Database) -> dict | None:
    """The folder and its authorization, unless it was stopped or revoked."""
    chosen = db.preference(_KEY)
    if not chosen:
        return None
    active = db.one("SELECT 1 FROM authorizations WHERE id=? AND revoked_at IS NULL", chosen["authorization_id"])
    return chosen if active else None


def begin(db: Database, settings: Settings, folder: str, holder: str, *, confirmed: bool) -> dict:
    if not confirmed:
        raise PermanentError("Confirm that everything in this folder is your own")
    if not folder.strip():
        raise PermanentError("Name a folder")
    path = Path(folder.strip().strip('"')).expanduser()
    if not path.is_absolute():
        raise PermanentError("Write the whole path of the folder, for example C:\\Users\\Me\\Videos\\To clip")
    path = path.resolve()
    general = {
        Path.home().resolve(),
        *((Path.home() / n).resolve() for n in ("Downloads", "Desktop", "Documents")),
    }
    if path == path.parent or path in general:
        raise PermanentError(
            f"{path} also holds other files. Use a folder of its own, because everything in it counts as your own"
            " content"
        )
    home = settings.home.resolve()
    if path.is_relative_to(home) or home.is_relative_to(path):
        raise PermanentError("This folder belongs to the clip agent itself. Choose another one")
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise PermanentError(f"The folder could not be made: {exc}") from exc
    stop(db)
    number = rights.add_authorization(
        db, "own_file", holder, f"Everything I put in the watch folder {path} is my own"
    )
    chosen = {"path": str(path), "authorization_id": number}
    db.prefer(_KEY, chosen)
    return chosen


def stop(db: Database) -> None:
    """End the watching. The authorization stays, because clips made from the videos still need it."""
    db.prefer(_KEY, None)


def _in_use(path: Path) -> bool:
    """Whether another program still writes the file. Windows gives a file its full size when copying begins, so
    the size does not tell. It refuses a second writer meanwhile, which does. Opening it changes nothing."""
    try:
        with path.open("r+b" if os.access(path, os.W_OK) else "rb"):
            return False
    except PermissionError:
        return True


def look(db: Database) -> int:
    """Find new videos that are completely copied, and queue them. Returns how many."""
    chosen = current(db)
    if not chosen:
        return 0
    try:
        files = [p for p in Path(chosen["path"]).iterdir() if p.suffix.lower() in SUFFIXES and p.is_file()]
        facts = {str(p): p.stat() for p in files if not p.name.startswith((".", "~"))}
    except OSError:  # a drive that is not plugged in, for example; the page says so
        return 0
    known = {row["path"]: row for row in db.all("SELECT * FROM watched_files")}
    now, added = time.time(), 0
    for path, stat in facts.items():
        row = known.get(path)
        if row is None or (row["size"], row["mtime"]) != (stat.st_size, stat.st_mtime):
            db.run(
                "INSERT INTO watched_files (path, size, mtime, state, seen_at) VALUES (?,?,?,'new',?)"
                " ON CONFLICT (path) DO UPDATE SET size=excluded.size, mtime=excluded.mtime, state='new',"
                " message='', seen_at=excluded.seen_at",
                path,
                stat.st_size,
                stat.st_mtime,
                now,
            )
        elif (
            row["state"] == "new" and now - row["seen_at"] >= SETTLED and stat.st_size and not _in_use(Path(path))
        ):
            with db.tx() as con:
                number = con.execute("SELECT rowid FROM watched_files WHERE path=?", (path,)).fetchone()[0]
                con.execute("UPDATE watched_files SET state='queued' WHERE path=?", (path,))
                added += enqueue(con, "import", number)
    return added


def bring_in(db: Database, settings: Settings, number: int) -> None:
    """Job: add one file of the watch folder."""
    row = db.one("SELECT * FROM watched_files WHERE rowid=?", number)
    chosen = current(db)
    if row is None or row["state"] not in ("queued", "problem"):
        return
    path = Path(row["path"])
    if not chosen or path.parent != Path(chosen["path"]):
        result = ("skipped", "The folder is not watched any more")
    elif not path.exists():
        result = ("gone", "The file was taken away")
    elif _in_use(path) or (path.stat().st_size, path.stat().st_mtime) != (row["size"], row["mtime"]):
        db.run("UPDATE watched_files SET state='new', seen_at=? WHERE rowid=?", time.time(), number)
        return  # it is being written again; the next look waits until it is finished
    else:
        try:
            source = ingest.add_file(db, settings, path, chosen["authorization_id"])
            result = ("added", f"Video {source}")
        except DuplicateError as exc:
            result = ("known", str(exc))
    db.run("UPDATE watched_files SET state=?, message=? WHERE rowid=?", *result, number)


def failed(db: Database, number: int, message: str) -> None:
    db.run("UPDATE watched_files SET state='problem', message=? WHERE rowid=?", message, number)
