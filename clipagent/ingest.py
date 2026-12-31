"""Bring authorized source videos into the local library."""

from __future__ import annotations

import logging
import re
import shutil
import sqlite3
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

import requests

from . import media, rights
from .cleanup import require_space
from .config import Settings
from .db import Database
from .errors import BotCheck, ClipAgentError, DuplicateError, PermanentError, RetryLater, RightsError
from .jobs import enqueue

log = logging.getLogger("clipagent.ingest")

_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
_OFFLINE = re.compile(
    r"(?i)name resolution|getaddrinfo|failed to resolve|network is unreachable|timed out|"
    r"connection (refused|reset|aborted)|no route to host|unable to connect|tunnel connection failed|"
    r"remote end closed|http error 5\d\d|temporary failure"
)
OFFLINE_DELAY = 600
_BOT_CHECK = re.compile(r"(?i)confirm you.{1,3}re not a bot|http error 429|too many requests")
_REFUSED = "youtube_refused_at"
LEAVE_ALONE = 24 * 3600  # after a refusal, watched channels are not checked for this long
ASK_AGAIN = 3600  # not even when a person presses Retry


def parse_video_id(url: str) -> str:
    """Accept only YouTube video links. The canonical URL is rebuilt from the ID, never passed through."""
    url = url.strip()
    parts = urlsplit(url if "://" in url else f"https://{url}")
    host = (parts.hostname or "").lower()
    video_id = ""
    if parts.scheme in ("http", "https") and host in _HOSTS:
        path = [p for p in parts.path.split("/") if p]
        if host == "youtu.be":
            video_id = path[0] if path else ""
        elif path[:1] == ["watch"]:
            video_id = parse_qs(parts.query).get("v", [""])[0]
        elif len(path) == 2 and path[0] in ("shorts", "live", "embed"):
            video_id = path[1]
    if not re.fullmatch(r"[\w-]{11}", video_id):
        raise PermanentError("Not a YouTube video link")
    return video_id


def youtube_paused(db: Database, seconds: float = LEAVE_ALONE) -> bool:
    """Has YouTube refused a download recently?"""
    return time.time() - (db.preference(_REFUSED) or 0) < seconds


@dataclass(frozen=True)
class Link:
    """What a pasted YouTube link points to. An empty name: YouTube could not be asked."""

    channel_id: str = ""
    channel_name: str = ""
    video_id: str = ""
    video_title: str = ""
    note: str = ""


def look_up(text: str) -> Link:
    """Find the channel behind a link to a video or a channel. IDs and @names are understood too.

    Only the public name is asked for, never the video itself, and nothing here says who may use it."""
    text = text.strip()
    if re.fullmatch(r"UC[\w-]{22}", text):
        return _by_channel_id(text)
    if re.fullmatch(r"@[\w.\-·]{3,30}", text):
        return _by_handle(text)
    try:
        video_id = parse_video_id(text)
    except PermanentError:
        parts = urlsplit(text if "://" in text else f"https://{text}")
        path = [unquote(p) for p in parts.path.split("/") if p]
        if parts.scheme in ("http", "https") and (parts.hostname or "").lower() in _HOSTS - {"youtu.be"} and path:
            if path[0] == "channel" and len(path) > 1 and re.fullmatch(r"UC[\w-]{22}", path[1]):
                return _by_channel_id(path[1])
            if re.fullmatch(r"@[\w.\-·]{3,30}", path[0]):
                return _by_handle(path[0])
            if path[0] in ("c", "user") and len(path) > 1 and re.fullmatch(r"[\w.\-]{1,100}", path[1]):
                return _by_handle(f"{path[0]}/{path[1]}")
        raise PermanentError(
            "This is not a link to a YouTube video or channel. Open the video or the channel in your browser, copy"
            " the address from the top of the window and paste it here"
        ) from None
    try:
        response = requests.get(
            "https://www.youtube.com/oembed",
            params={"url": f"https://www.youtube.com/watch?v={video_id}", "format": "json"},
            timeout=20,
        )
        if response.status_code in (400, 401, 403, 404):
            raise PermanentError(
                "YouTube gives no information about this video. It may be private or deleted, or not allow being"
                " shown on other sites. Paste the link to the channel instead"
            )
        response.raise_for_status()
        about = response.json()
        name, title = str(about.get("author_name") or ""), str(about.get("title") or "")
        page = urlsplit(str(about.get("author_url") or "")).path.strip("/")
    except (requests.RequestException, ValueError, AttributeError) as exc:
        raise ClipAgentError(f"YouTube is not reachable, so the channel of this video is unknown: {exc}") from exc
    try:
        channel = look_up(f"https://www.youtube.com/{page}")
    except ClipAgentError:
        channel = Link(
            note="YouTube did not tell the ID of the channel. A permission for this one video is possible."
        )
    return replace(channel, video_id=video_id, video_title=title, channel_name=channel.channel_name or name)


def _by_channel_id(channel_id: str) -> Link:
    try:
        return Link(channel_id, ET.fromstring(_feed(channel_id)).findtext("a:title", "", _NS).strip())
    except (ClipAgentError, ET.ParseError) as exc:
        if isinstance(exc, PermanentError):
            raise
        return Link(channel_id, note="The name of the channel could not be read. Check the ID yourself.")


def _by_handle(page: str) -> Link:
    # The channel page, without opening any of its videos.
    info = _call_ytdlp(
        f"https://www.youtube.com/{quote(page, safe='@/')}",
        {"extract_flat": True, "playlist_items": "1", "noplaylist": False},
        download=False,
    )
    channel_id = str(info.get("channel_id") or "")
    if not re.fullmatch(r"UC[\w-]{22}", channel_id):
        raise PermanentError("YouTube shows no channel at this address. Check the link")
    return Link(channel_id, str(info.get("channel") or info.get("uploader") or ""))


def add_youtube(db: Database, url: str, authorization_id: int) -> int:
    """Register a video and queue its download."""
    video_id = parse_video_id(url)
    auth = rights.get_active(db, authorization_id)
    if auth["kind"] == "own_file":
        raise PermanentError("An own_file authorization does not cover YouTube videos")
    if auth["video_id"] and auth["video_id"] != video_id:
        raise PermanentError(
            f"Permission #{authorization_id} is only for one other video ({auth['video_id']}). For this video,"
            " record your right to use it first"
        )
    with db.tx() as con:
        existing = con.execute("SELECT id FROM sources WHERE external_id=?", (f"youtube:{video_id}",)).fetchone()
        if existing:
            raise DuplicateError(f"Video {video_id} is already source {existing['id']}", existing["id"])
        source_id = con.execute(
            "INSERT INTO sources (kind, external_id, url, authorization_id, created_at)"
            " VALUES ('youtube',?,?,?,?)",
            (f"youtube:{video_id}", f"https://www.youtube.com/watch?v={video_id}", authorization_id, time.time()),
        ).lastrowid
        enqueue(con, "ingest", source_id)
    return source_id


def add_file(db: Database, settings: Settings, path: Path, authorization_id: int, title: str = "") -> int:
    """Copy a local video into the library and queue it."""
    path = Path(path)
    rights.check_file(rights.get_active(db, authorization_id))
    target, digest, duration = _into_library(db, settings, path)
    try:
        with db.tx() as con:
            source_id = con.execute(
                "INSERT INTO sources (kind, external_id, title, authorization_id, path, sha256, duration,"
                " created_at) VALUES ('file',?,?,?,?,?,?,?)",
                (
                    f"file:{digest}",
                    title.strip() or path.stem,
                    authorization_id,
                    str(target),
                    digest,
                    duration,
                    time.time(),
                ),
            ).lastrowid
            enqueue(con, "ingest", source_id)
    except sqlite3.IntegrityError as exc:
        raise DuplicateError("This file was added at the same moment by another process") from exc
    return source_id


def attach_file(db: Database, settings: Settings, source_id: int, path: Path) -> None:
    """Use a file from this computer for a YouTube video that could not be downloaded.

    The caller must have asked the person to confirm that it is the same video: that cannot be checked here."""
    source = db.one("SELECT * FROM sources WHERE id=?", source_id)
    if source is None or source["kind"] != "youtube":
        raise PermanentError("Only a YouTube video can be replaced by a file")
    if source["path"]:
        raise PermanentError("This video is here already")
    auth = rights.check_source(db, source_id)
    if auth["kind"] == "creative_commons" and not source["license"]:
        raise RightsError(
            "This permission depends on the Creative Commons mark on YouTube, which could not be read. If you hold"
            " the rights to the file in another way, record that and add the file under Add videos"
        )
    path = Path(path)
    target, digest, duration = _into_library(db, settings, path)
    with db.tx() as con:
        con.execute(
            "UPDATE sources SET path=?, sha256=?, duration=?, status='queued', error=NULL,"
            " title=CASE title WHEN '' THEN ? ELSE title END WHERE id=?",
            (str(target), digest, duration, path.stem, source_id),
        )
        con.execute(
            "UPDATE jobs SET dismissed_at=? WHERE kind='ingest' AND target_id=? AND status='failed'"
            " AND dismissed_at IS NULL",
            (time.time(), source_id),
        )
        con.execute(
            "UPDATE jobs SET run_after=? WHERE kind='ingest' AND target_id=? AND status='queued'",
            (time.time(), source_id),
        )
        enqueue(con, "ingest", source_id)
    db.event(f"source:{source_id}", "The person added a file for this YouTube video and confirmed it is the same")


def _into_library(db: Database, settings: Settings, path: Path) -> tuple[Path, str, float]:
    """Check and copy a video file. Returns the copy, its checksum and its duration."""
    if not path.is_file():
        raise PermanentError(f"File not found: {path}")
    info = media.probe(path)
    _check_duration(info.duration, settings)
    digest = media.sha256(path)
    existing = db.one("SELECT id FROM sources WHERE sha256=?", digest)
    if existing:
        raise DuplicateError(f"This file is already source {existing['id']}", existing["id"])
    settings.ensure_dirs()
    target = settings.sources_dir / f"{digest[:16]}{path.suffix.lower()}"
    part = target.with_name(f"{target.stem}.part{target.suffix}")
    require_space(settings.sources_dir, path.stat().st_size)
    shutil.copyfile(path, part)
    part.replace(target)
    # A subtitle file next to the video is used instead of speech recognition.
    for suffix in (".srt", ".vtt"):
        sidecar = path.with_suffix(suffix)
        if sidecar.is_file():
            shutil.copyfile(sidecar, target.with_suffix(suffix))
            break
    return target, digest, info.duration


def _check_duration(duration: float, settings: Settings) -> None:
    if duration > settings.ingest.max_duration_minutes * 60:
        raise PermanentError(f"Video is longer than {settings.ingest.max_duration_minutes} minutes")
    if duration < settings.highlights.min_seconds:
        raise PermanentError(f"Video is shorter than the minimum clip ({settings.highlights.min_seconds:.0f}s)")


def _call_ytdlp(url: str, options: dict, download: bool) -> dict:
    import yt_dlp

    base = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,
        "socket_timeout": 30,
        "logger": logging.getLogger("clipagent.ytdlp"),
    }
    try:
        with yt_dlp.YoutubeDL(base | options) as ydl:
            return ydl.extract_info(url, download=download)
    except yt_dlp.utils.DownloadError as exc:
        message = re.sub(r"\x1b\[[\d;]*m", "", str(exc))
        if _OFFLINE.search(message):
            raise RetryLater(f"YouTube is not reachable: {message[:300]}", OFFLINE_DELAY) from exc
        if _BOT_CHECK.search(message):
            raise BotCheck(message[:500]) from exc
        if re.search(r"(?i)private video|video unavailable|removed by|members-only|copyright", message):
            raise PermanentError(message[:500]) from exc
        raise ClipAgentError(message[:500]) from exc


def ingest_source(db: Database, settings: Settings, source_id: int) -> None:
    """Job: verify rights, download if needed, and record the media facts. Safe to repeat."""
    source = db.one("SELECT * FROM sources WHERE id=?", source_id)
    if source is None:
        raise PermanentError(f"Source {source_id} does not exist")
    auth = rights.check_source(db, source_id)
    if source["kind"] == "file":
        rights.check_file(auth)
        if not Path(source["path"]).exists():
            raise PermanentError("The library copy of this file is missing")
        return
    if source["path"] and Path(source["path"]).exists():
        return

    video_id = source["external_id"].removeprefix("youtube:")
    # Metadata first: rights are checked before a single byte of video is fetched.
    if youtube_paused(db, ASK_AGAIN):
        raise BotCheck("Less than an hour ago YouTube said: Sign in to confirm you're not a bot. Not asked again")
    try:
        _download(db, settings, source, auth, video_id)
    except BotCheck:
        db.prefer(_REFUSED, time.time())
        raise


def _download(db: Database, settings: Settings, source, auth, video_id: str) -> None:
    source_id = source["id"]
    info = _call_ytdlp(source["url"], {}, download=False)
    if info.get("id") != video_id:
        raise PermanentError("YouTube returned a different video than the one requested")
    rights.check_youtube(
        auth,
        video_id=video_id,
        channel_id=info.get("channel_id"),
        license_name=info.get("license"),
        channel_name=info.get("channel") or info.get("uploader"),
    )
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
        raise RetryLater("The stream has not finished yet", 3600)
    _check_duration(float(info.get("duration") or 0), settings)
    db.run(
        "UPDATE sources SET title=?, channel_id=?, channel_name=?, license=? WHERE id=?",
        info.get("title") or video_id,
        info.get("channel_id"),
        info.get("channel") or info.get("uploader"),
        info.get("license"),
        source_id,
    )

    settings.ensure_dirs()
    require_space(settings.sources_dir, int(info.get("filesize_approx") or 0))
    height = settings.ingest.max_height
    _call_ytdlp(
        source["url"],
        {
            "format": f"bv*[height<={height}]+ba/b[height<={height}]/bv*+ba/b",
            "merge_output_format": "mp4",
            "outtmpl": {"default": str(settings.sources_dir / "yt_%(id)s.%(ext)s").replace("\\", "/")},
            "continuedl": True,
            "retries": 5,
            "fragment_retries": 5,
        },
        download=True,
    )
    path = settings.sources_dir / f"yt_{video_id}.mp4"
    if not path.exists():
        finished = [
            p for p in settings.sources_dir.glob(f"yt_{video_id}.*") if p.suffix in (".mkv", ".webm", ".mov")
        ]
        if not finished:
            raise ClipAgentError("The download finished without producing a video file")
        path = finished[0]
    media_info = media.probe(path)
    digest = media.sha256(path)
    twin = db.one("SELECT id FROM sources WHERE sha256=? AND id<>?", digest, source_id)
    if twin:
        raise DuplicateError(f"Identical to source {twin['id']}", twin["id"])
    db.run(
        "UPDATE sources SET path=?, sha256=?, duration=? WHERE id=?",
        str(path),
        digest,
        media_info.duration,
        source_id,
    )


_NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}


def _feed(channel_id: str) -> bytes:
    try:
        response = requests.get(
            "https://www.youtube.com/feeds/videos.xml", params={"channel_id": channel_id}, timeout=30
        )
        response.raise_for_status()
        return response.content
    except requests.RequestException as exc:
        if isinstance(exc, requests.HTTPError) and exc.response.status_code == 404:
            raise PermanentError("YouTube has no feed for this channel ID") from exc
        raise RetryLater(f"The channel feed is not reachable: {exc}", OFFLINE_DELAY) from exc


def discover_channel(db: Database, settings: Settings, authorization_id: int) -> list[int]:
    """Job: queue new videos of a watched channel, found through YouTube's free public feed."""
    auth = rights.get_active(db, authorization_id)
    if not auth["watch"] or not auth["channel_id"]:
        return []
    try:
        entries = ET.fromstring(_feed(auth["channel_id"])).findall("a:entry", _NS)
    except ET.ParseError as exc:
        raise ClipAgentError("The channel feed is not valid XML") from exc
    added = []
    for entry in entries:
        if len(added) >= settings.ingest.discover_max_new:
            break
        if entry.findtext("yt:channelId", namespaces=_NS) != auth["channel_id"]:
            continue
        video_id = entry.findtext("yt:videoId", default="", namespaces=_NS)
        try:
            added.append(add_youtube(db, f"https://youtu.be/{video_id}", authorization_id))
        except PermanentError:  # already known, or outside this authorization
            continue
    return added
