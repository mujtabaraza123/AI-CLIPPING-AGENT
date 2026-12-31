"""The posting plan: fixed times of the day, one post at each.

A computer that was off misses times. Those posts are moved to the next free times, so they never go out together.
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timedelta

from ..config import Settings
from ..db import Database
from ..errors import PermanentError

DEFAULT = ["18:00"]
LATE = 2 * 3600  # a post that is later than this missed its time
_KEY = "posting_times"


def times(db: Database) -> list[str]:
    return db.preference(_KEY) or DEFAULT


def set_times(db: Database, settings: Settings, text: str) -> list[str]:
    """Read times like "12:30, 18:00". There cannot be more of them, or closer together, than the limits allow."""
    found = set()
    for part in re.split(r"[,;\s]+", text.strip()):
        match = re.fullmatch(r"(\d{1,2}):(\d{2})", part)
        if not match or int(match[1]) > 23 or int(match[2]) > 59:
            raise PermanentError(f"Write the times like 12:30, 18:00. This is not a time: {part or 'nothing'}")
        found.add(f"{int(match[1]):02}:{match[2]}")
    chosen, limits = sorted(found), settings.publishing
    if len(chosen) > limits.max_per_day:
        raise PermanentError(f"At most {limits.max_per_day} posts a day are allowed (max_per_day in config.toml)")
    minutes = [int(t[:2]) * 60 + int(t[3:]) for t in chosen]
    gaps = [b - a for a, b in zip(minutes, [*minutes[1:], minutes[0] + 1440], strict=True)]
    if min(gaps) < limits.min_gap_minutes:
        raise PermanentError(f"Leave at least {limits.min_gap_minutes} minutes between two times")
    db.prefer(_KEY, chosen)
    return chosen


def next_free(
    con, platform: str, slots: list[str], per_day: int, own_id: int = 0, now: float = 0, live=True
) -> float:
    """The first planned time that no other post has, on a day that is not full."""
    now = now or time.time()
    rows = con.execute(
        "SELECT status, scheduled_at, published_at FROM publications WHERE platform=? AND id<>?"
        " AND (mode='live' OR NOT ?)"
        " AND ((status IN ('approved','uploading') AND scheduled_at > ?) OR published_at > ?)",
        (platform, own_id, live, now - LATE, now - 2 * 86400),
    ).fetchall()
    taken = [row["published_at"] or row["scheduled_at"] for row in rows]
    day = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    for offset in range(3650):
        date = day + timedelta(days=offset)
        busy = sum(datetime.fromtimestamp(t).date() == date.date() for t in taken)
        if busy >= per_day:
            continue
        for slot in slots:
            at = date.replace(hour=int(slot[:2]), minute=int(slot[3:])).timestamp()
            if at > now + 60 and not any(abs(at - t) < 60 for t in taken):
                return at
    raise PermanentError("There is no free time in the plan")
