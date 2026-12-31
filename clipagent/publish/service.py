"""The approval gate and the publish job.

Rules, all enforced here and not in the user interface:
  1. A clip is posted only after a person approved that clip for that platform.
  2. The approval records the mode it was given in. One given in dry_run mode never becomes a live post.
  3. The rights behind the source must be active both when approving and when posting.
  4. A clip goes to a platform at most once. If an interrupted upload might have worked, a person decides.
  5. Daily limits and spacing are respected across all workers.
"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from sqlite3 import Row
from urllib.parse import urlsplit

from .. import captions, rights
from ..config import Settings
from ..db import Database
from ..errors import DuplicateError, PermanentError, RetryLater
from ..jobs import enqueue
from ..metadata import clean, shorten
from ..transcribe import Transcript, Word
from . import schedule
from .base import ConnectionExpired, NeedsReview, Post, Publisher
from .instagram import InstagramPublisher
from .youtube import YouTubePublisher

log = logging.getLogger("clipagent.publish")

PLATFORMS = ("youtube", "instagram")
DAY = 86_400
YOUTUBE_STATE = "youtube_connection"
_MODE = "mode"


def current_mode(db: Database, settings: Settings) -> str:
    """The mode chosen in the dashboard, or else the one in config.toml. A later change of the file wins."""
    written = settings.publishing.mode
    choice = db.preference(_MODE)
    if written == "off" or not choice or choice["file"] != written:
        return written
    return choice["mode"]


def switch_mode(db: Database, settings: Settings, mode: str, *, confirmed: bool = False) -> None:
    """Change between rehearsal and real posting. config.toml is not touched.

    Approvals keep the mode they were given in, so switching never turns a rehearsal into a post."""
    if settings.publishing.mode == "off":
        raise PermanentError("Publishing is switched off in config.toml, and that is respected here")
    if mode not in ("dry_run", "live"):
        raise PermanentError(f"Unknown mode {mode!r}")
    if mode == "live" and not confirmed:
        raise PermanentError("Real posting must be confirmed")
    db.prefer(_MODE, {"mode": mode, "file": settings.publishing.mode})
    db.event("publishing", f"Mode switched to {mode} by a person")


def remember_connection(db: Database, state: str, message: str = "") -> None:
    db.prefer(YOUTUBE_STATE, {"state": state, "message": message, "at": time.time()})


def make_publisher(platform: str, settings: Settings) -> Publisher:
    return {"youtube": YouTubePublisher, "instagram": InstagramPublisher}[platform](settings)


def _clip(db: Database, clip_id: int) -> Row:
    clip = db.one("SELECT * FROM clips WHERE id=?", clip_id)
    if clip is None:
        raise PermanentError(f"Clip {clip_id} does not exist")
    return clip


def build_post(db: Database, clip: Row, platform: str, privacy: str) -> Post:
    source = db.one(
        "SELECT s.*, t.language FROM sources s LEFT JOIN transcripts t ON t.source_id=s.id WHERE s.id=?",
        clip["source_id"],
    )
    auth = rights.check_source(db, clip["source_id"])
    credit = clean(rights.credit_line(auth, source))
    tags = [t.lstrip("#") for t in clip["hashtags"].split() if t.strip("#")]
    hashtags = " ".join(f"#{t}" for t in [*tags, *(["Shorts"] if platform == "youtube" else ["reels"])])
    description = "\n\n".join(part for part in (clip["description"].strip(), credit, hashtags) if part)
    return Post(
        _video_path(clip),
        clip["title"],
        description,
        tags,
        clip["category"],
        privacy,
        clip["end"] - clip["start"],
        source["language"] if re.fullmatch("[a-z]{2}", source["language"] or "") else "",
    )


def _video_path(clip: Row) -> Path:
    path = Path(clip["path"] or "")
    if not clip["path"] or not path.is_file():
        raise PermanentError(f"The video file of clip {clip['id']} is missing")
    return path


def approve(
    db: Database,
    settings: Settings,
    clip_id: int,
    platform: str,
    *,
    privacy: str | None = None,
    scheduled_at: float | None = None,
) -> int:
    """Record a person's decision to post one clip on one platform, and queue it."""
    mode = current_mode(db, settings)
    if platform not in PLATFORMS:
        raise PermanentError(f"Unknown platform {platform!r}")
    if mode == "off":
        raise PermanentError("Publishing is off (publishing.mode in config.toml)")
    clip = _clip(db, clip_id)
    if clip["status"] != "rendered":
        raise PermanentError(f"Clip {clip_id} is {clip['status']}; only rendered clips can be approved")
    if clip["low_score"] == 1:
        raise PermanentError(
            f"Clip {clip_id} has a low score and is offered for review only. Watch it, and accept it first if you"
            " like it"
        )
    # Instagram has no private posts; being honest about that beats storing a wish.
    privacy = "public" if platform == "instagram" else privacy or settings.publishing.youtube_privacy
    if privacy not in ("private", "unlisted", "public"):
        raise PermanentError(f"Unknown privacy {privacy!r}")
    publisher = make_publisher(platform, settings)
    publisher.check(build_post(db, clip, platform, privacy))
    if mode == "live" and publisher.missing():
        raise PermanentError(publisher.missing())
    now = time.time()
    with db.tx() as con:
        old = con.execute(
            "SELECT * FROM publications WHERE clip_id=? AND platform=?", (clip_id, platform)
        ).fetchone()
        if old and old["status"] == "needs_review":
            raise PermanentError(
                "An earlier attempt may already be online. Check the platform and resolve it first."
            )
        if old and old["status"] not in ("dry_run_ok", "failed", "cancelled"):
            raise DuplicateError(f"Clip {clip_id} is already {old['status']} for {platform}", old["id"])
        if old:
            publication_id = old["id"]
            con.execute(
                "UPDATE publications SET mode=?, status='approved', privacy=?, scheduled_at=?, approved_at=?,"
                " error=NULL WHERE id=?",
                (mode, privacy, scheduled_at, now, publication_id),
            )
        else:
            publication_id = con.execute(
                "INSERT INTO publications (clip_id, platform, mode, status, privacy, scheduled_at, approved_at)"
                " VALUES (?,?,?,'approved',?,?,?)",
                (clip_id, platform, mode, privacy, scheduled_at, now),
            ).lastrowid
        enqueue(con, "publish", publication_id, run_after=scheduled_at)
    db.event(f"clip:{clip_id}", f"Approved for {platform} ({mode}, {privacy})")
    return publication_id


def cancel(db: Database, publication_id: int) -> bool:
    """Withdraw an approval whose upload has not started."""
    with db.tx() as con:
        done = (
            con.execute(
                "UPDATE publications SET status='cancelled' WHERE id=? AND status='approved'", (publication_id,)
            ).rowcount
            == 1
        )
        if done:
            con.execute(
                "UPDATE jobs SET status='cancelled', updated_at=? WHERE kind='publish' AND target_id=?"
                " AND status='queued'",
                (time.time(), publication_id),
            )
    return done


def resolve(db: Database, publication_id: int, is_online: bool, url: str = "") -> bool:
    """Settle an uncertain post after a person looked at the platform."""
    if is_online:
        return (
            db.run(
                "UPDATE publications SET status='published', remote_url=?, published_at=?, error=NULL"
                " WHERE id=? AND status='needs_review'",
                clean(url),
                time.time(),
                publication_id,
            )
            == 1
        )
    return (
        db.run(
            "UPDATE publications SET status='failed', remote_state='{}' WHERE id=? AND status='needs_review'",
            publication_id,
        )
        == 1
    )


def next_planned(db: Database, settings: Settings, platform: str = "youtube") -> float:
    """The next free time of the posting plan. Rehearsals take no time away from real posts."""
    slots, live = schedule.times(db), current_mode(db, settings) == "live"
    with db.tx() as con:
        return schedule.next_free(con, platform, slots, settings.publishing.max_per_day, live=live)


def choose_by_hand(db: Database, clip_id: int, chosen: bool = True) -> None:
    """Approve a clip for Instagram, to be posted by the person. It stays on the list until marked as posted."""
    clip = _clip(db, clip_id)
    if clip["status"] != "rendered" or clip["low_score"] == 1:
        raise PermanentError(f"Clip {clip_id} is not ready to be posted")
    if db.one(
        "SELECT 1 FROM publications WHERE clip_id=? AND platform='instagram'" " AND status='published'",
        clip_id,
    ):
        raise DuplicateError(f"Clip {clip_id} is already published on Instagram")
    db.run("UPDATE clips SET chosen_by_hand=? WHERE id=?", time.time() if chosen else None, clip_id)


def accept_low_score(db: Database, clip_id: int) -> None:
    """A person watched a low-score clip and wants to keep it. Every post still needs its own approval."""
    if not db.run("UPDATE clips SET low_score=2 WHERE id=? AND low_score=1 AND status='rendered'", clip_id):
        raise PermanentError(f"Clip {clip_id} is not waiting for this decision")
    db.event(f"clip:{clip_id}", "Accepted by a person in spite of its low score")


_SITES = {"instagram": ("instagram.com",), "youtube": ("youtube.com", "youtu.be")}


def _post_link(platform: str, url: str) -> str:
    url = clean(url).strip()
    if not url:
        return ""
    parts = urlsplit(url if "://" in url else f"https://{url}")
    host = (parts.hostname or "").removeprefix("www.").removeprefix("m.")
    if parts.scheme not in ("http", "https") or host not in _SITES[platform] or not parts.path.strip("/"):
        raise PermanentError(
            f"This is not a link to a post on {platform.title()}. Leave it empty if you have none"
        )
    query = f"?{parts.query}" if platform == "youtube" and "v=" in parts.query else ""  # no tracking codes
    return f"https://www.{host}{parts.path.rstrip('/')}{query}"


def posted_by_hand(db: Database, clip_id: int, platform: str, posted_at: float, url: str = "") -> int:
    """Record a post the person made without this program. It counts like any other: never post this clip again."""
    if platform not in PLATFORMS:
        raise PermanentError(f"Unknown platform {platform!r}")
    if posted_at > time.time() + 60:
        raise PermanentError("The date lies in the future")
    link = _post_link(platform, url)
    clip = _clip(db, clip_id)
    if clip["status"] != "rendered":
        raise PermanentError(f"Clip {clip_id} is {clip['status']}, so it cannot have been posted")
    with db.tx() as con:
        twin = link and con.execute("SELECT clip_id FROM publications WHERE remote_url=?", (link,)).fetchone()
        if twin and twin["clip_id"] != clip_id:
            raise DuplicateError(f"This link already belongs to clip {twin['clip_id']}", twin["clip_id"])
        old = con.execute(
            "SELECT * FROM publications WHERE clip_id=? AND platform=?", (clip_id, platform)
        ).fetchone()
        if old and old["status"] in ("uploading", "published", "needs_review"):
            raise DuplicateError(f"Clip {clip_id} is already {old['status']} for {platform}", old["id"])
        if old:
            con.execute(
                "UPDATE jobs SET status='cancelled', updated_at=? WHERE kind='publish' AND target_id=?"
                " AND status='queued'",
                (time.time(), old["id"]),
            )
            con.execute("DELETE FROM publications WHERE id=?", (old["id"],))
        number = con.execute(
            "INSERT INTO publications (id, clip_id, platform, mode, status, privacy, approved_at, published_at,"
            " remote_url, by_hand) VALUES (?,?,?,'live','published','public',?,?,?,1)",
            (old["id"] if old else None, clip_id, platform, time.time(), posted_at, link or None),
        ).lastrowid
    db.event(f"clip:{clip_id}", f"Posted on {platform} by hand: {link or 'no link given'}")
    return number


def undo_by_hand(db: Database, publication_id: int) -> None:
    """Correct a mistake. Only for posts a person recorded; real uploads of this program stay on record."""
    if not db.run("DELETE FROM publications WHERE id=? AND by_hand=1", publication_id):
        raise PermanentError(f"Post {publication_id} was not recorded by hand")


def reject(db: Database, clip_id: int) -> None:
    """Discard a clip. It stays on record so that the same moment is not proposed again."""
    with db.tx() as con:
        busy = con.execute(
            "SELECT status FROM publications WHERE clip_id=? AND status IN"
            " ('uploading','published','needs_review')",
            (clip_id,),
        ).fetchone()
        if busy:
            raise PermanentError(f"Clip {clip_id} is already {busy['status']}")
        con.execute(
            "UPDATE jobs SET status='cancelled', updated_at=? WHERE kind='publish' AND status='queued' AND"
            " target_id IN (SELECT id FROM publications WHERE clip_id=?)",
            (time.time(), clip_id),
        )
        con.execute("UPDATE publications SET status='cancelled' WHERE clip_id=? AND status='approved'", (clip_id,))
        con.execute(
            "UPDATE clips SET status='rejected' WHERE id=? AND status IN ('rendered','failed','proposed')",
            (clip_id,),
        )


def edit_clip(
    db: Database, clip_id: int, title: str, description: str, hashtags: str, *, title_in_video: bool = False
) -> bool:
    """Change the texts of a clip. What was approved is what gets posted, so approved clips are locked.

    With `title_in_video`, a new title also means a new video. Returns whether one is being made."""
    title = shorten(clean(title), 100)
    if not title:
        raise PermanentError("The title cannot be empty")
    description = "\n".join(clean(line) for line in description.splitlines()).strip()
    tags = " ".join(dict.fromkeys("#" + t.strip("#,") for t in hashtags.split() if t.strip("#,")))
    with db.tx() as con:
        _unlocked(con, clip_id)
        old = con.execute("SELECT title, text, status FROM clips WHERE id=?", (clip_id,)).fetchone()
        con.execute(
            "UPDATE clips SET title=?, description=?, hashtags=? WHERE id=?", (title, description, tags, clip_id)
        )
        if title_in_video and old and old["title"] != title and old["text"]:
            _render_again(con, clip_id)
            return True
    return False


def _unlocked(con, clip_id: int) -> None:
    if con.execute("SELECT 1 FROM clips WHERE id=? AND status IN ('rejected','duplicate')", (clip_id,)).fetchone():
        raise PermanentError("This clip was set aside, so it cannot be edited.")
    if con.execute(
        "SELECT 1 FROM publications WHERE clip_id=? AND status IN ('approved','uploading',"
        "'published','needs_review')",
        (clip_id,),
    ).fetchone():
        raise PermanentError("This clip is approved or published. Cancel the approval to edit it.")


def _render_again(con, clip_id: int) -> None:
    con.execute(
        "UPDATE clips SET status='proposed', error=NULL WHERE id=? AND status IN ('rendered','failed','proposed')",
        (clip_id,),
    )
    # A render that is running right now read the old texts, so its result must not be the last word.
    # It also has to be looked at again before anyone posts it.
    con.execute("UPDATE clips SET revision=revision+1, chosen_by_hand=NULL WHERE id=?", (clip_id,))
    enqueue(con, "render", clip_id)


def clip_captions(db: Database, clip) -> list[Word]:
    """The words shown in a clip, relative to its start: corrected ones if a person edited them."""
    if clip["captions"]:
        return [Word(*w) for w in json.loads(clip["captions"])]
    row = db.one("SELECT * FROM transcripts WHERE source_id=?", clip["source_id"])
    if row is None:
        return []
    words = Transcript.loads(row["backend"], row["language"], row["words"]).words
    return captions.clip_words(words, clip["start"], clip["end"])


def edit_captions(db: Database, settings: Settings, clip_id: int, text: str) -> bool:
    """Correct the captions and make the video again. Returns whether anything changed."""
    clip = _clip(db, clip_id)
    old = clip_captions(db, clip)
    if settings.render.urdu_script == "roman":
        old = captions.in_latin_letters(old)
    new = captions.retime(old, clean(text))
    if [w.text for w in new] == [w.text for w in old]:
        return False
    with db.tx() as con:
        _unlocked(con, clip_id)
        # An empty list means: no captions. NULL means: not edited.
        con.execute("UPDATE clips SET captions=? WHERE id=?", (Transcript("", "", new).dumps(), clip_id))
        _render_again(con, clip_id)
    return True


def _reserve_slot(db: Database, settings: Settings, publication: Row) -> None:
    """Move a live post to 'uploading' if the posting limits allow it right now."""
    now, cfg = time.time(), settings.publishing
    with db.tx() as con:
        current = con.execute("SELECT status FROM publications WHERE id=?", (publication["id"],)).fetchone()
        if current["status"] == "uploading":
            return  # an interrupted attempt already holds its slot
        if current["status"] != "approved":
            raise PermanentError(f"This post is {current['status']}")
        recent = con.execute(
            "SELECT COALESCE(published_at, ?) AS at FROM publications WHERE platform=? AND mode='live' AND id<>?"
            " AND (status='uploading' OR published_at > ?) ORDER BY at",
            (now, publication["platform"], publication["id"], now - DAY),
        ).fetchall()
        planned = publication["scheduled_at"]
        if planned and now - planned > schedule.LATE:
            # The computer was off at that time. Every missed post gets a time of its own.
            slots = schedule.times(db)
            at = schedule.next_free(con, publication["platform"], slots, cfg.max_per_day, publication["id"], now)
            con.execute("UPDATE publications SET scheduled_at=? WHERE id=?", (at, publication["id"]))
            moved = at
        elif recent and len(recent) >= cfg.max_per_day:
            raise RetryLater(
                f"Daily limit of {cfg.max_per_day} posts reached",
                max(60, recent[-cfg.max_per_day]["at"] + DAY - now),
            )
        elif recent and now - recent[-1]["at"] < cfg.min_gap_minutes * 60:
            raise RetryLater(
                "Waiting between two posts", max(60, recent[-1]["at"] + cfg.min_gap_minutes * 60 - now)
            )
        else:
            moved = None
            con.execute("UPDATE publications SET status='uploading' WHERE id=?", (publication["id"],))
    if moved is not None:
        raise RetryLater("The planned time was missed, so the post was moved to the next free time", moved - now)


def publish_job(db: Database, settings: Settings, publication_id: int, publisher: Publisher | None = None) -> None:
    """Job: carry out one approval. Safe to repeat after a crash."""
    row = db.one("SELECT * FROM publications WHERE id=?", publication_id)
    if row is None or row["status"] not in ("approved", "uploading"):
        return
    clip = _clip(db, row["clip_id"])
    post = build_post(db, clip, row["platform"], row["privacy"])
    publisher = publisher or make_publisher(row["platform"], settings)
    publisher.check(post)
    if row["mode"] == "dry_run":
        folder = settings.home / "dry_run"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"clip{clip['id']}_{row['platform']}.json").write_text(
            json.dumps(
                {
                    "platform": row["platform"],
                    "privacy": post.privacy,
                    "title": post.title,
                    "description": post.description,
                    "tags": post.tags,
                    "video": str(post.video),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        db.run("UPDATE publications SET status='dry_run_ok' WHERE id=? AND status='approved'", publication_id)
        log.info("Dry run: clip %d would be posted to %s", clip["id"], row["platform"])
        return
    if current_mode(db, settings) != "live":
        raise PermanentError("Live publishing was switched off after this clip was approved")
    if publisher.missing():
        raise PermanentError(publisher.missing())
    _reserve_slot(db, settings, row)

    def save(state: dict) -> None:
        db.run("UPDATE publications SET remote_state=? WHERE id=?", json.dumps(state), publication_id)

    try:
        result = publisher.publish(post, json.loads(row["remote_state"]), save)
    except NeedsReview as exc:
        db.run("UPDATE publications SET status='needs_review', error=? WHERE id=?", str(exc), publication_id)
        raise
    except ConnectionExpired as exc:
        if row["platform"] == "youtube":
            remember_connection(db, "expired", str(exc))
        raise
    db.run(
        "UPDATE publications SET status='published', remote_id=?, remote_url=?, published_at=?, remote_state='{}',"
        " error=NULL WHERE id=?",
        result.remote_id,
        result.url,
        time.time(),
        publication_id,
    )
    db.event(f"clip:{clip['id']}", f"Published on {row['platform']}: {result.url or result.remote_id}")


def failed(db: Database, publication_id: int, message: str) -> None:
    db.run(
        "UPDATE publications SET status='failed', error=? WHERE id=? AND status IN ('approved','uploading')",
        message,
        publication_id,
    )
