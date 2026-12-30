"""Free disk space without forgetting anything: records stay, so nothing is clipped or posted twice."""

from __future__ import annotations

import shutil
from pathlib import Path

from .config import Settings
from .db import Database
from .errors import PermanentError

KEEP_FREE = 1_000_000_000  # bytes


def require_space(folder: Path, needed: int = 0) -> None:
    """Stop before the disk is full: a full disk also harms the database and other programs."""
    if shutil.disk_usage(folder).free < needed + KEEP_FREE:
        raise PermanentError("The disk is full. There is no room for this step")


def removable(db: Database, settings: Settings) -> list[tuple[str, Path]]:
    """Files that are no longer needed, with the reason. Only files inside the data folder are ever listed."""
    found: list[tuple[str, Path]] = []
    for clip in db.all("SELECT * FROM clips WHERE status IN ('rejected','duplicate')"):
        found += [("rejected clip", Path(clip[k])) for k in ("path", "thumbnail", "srt") if clip[k]]
    # A source is finished when each of its clips was rejected or is online, and nothing is waiting.
    finished = db.all(
        "SELECT * FROM sources s WHERE status='ready' AND path IS NOT NULL"
        " AND EXISTS (SELECT 1 FROM clips WHERE source_id=s.id)"
        " AND NOT EXISTS (SELECT 1 FROM clips c WHERE c.source_id=s.id"
        "  AND c.status IN ('proposed','rendered','failed')"
        "  AND NOT EXISTS (SELECT 1 FROM publications WHERE clip_id=c.id AND status='published'))"
        " AND NOT EXISTS (SELECT 1 FROM publications p JOIN clips c ON c.id=p.clip_id WHERE c.source_id=s.id"
        "  AND p.status IN ('approved','uploading','needs_review'))"
    )
    for source in finished:
        found.append(("original of a finished video", Path(source["path"])))
        found.append(("work file of a finished video", settings.work_dir / f"levels_{source['id']}.npy"))
    home = settings.home.resolve()
    return [(why, path) for why, path in found if path.is_file() and path.resolve().is_relative_to(home)]


def remove(files: list[tuple[str, Path]]) -> int:
    """Delete the listed files. Returns the freed bytes."""
    freed = 0
    for _, path in files:
        try:
            size = path.stat().st_size
            path.unlink()
            freed += size
        except OSError:  # in use, or gone already: next time
            continue
    return freed
