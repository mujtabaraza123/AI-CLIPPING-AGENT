"""Bring authorized source videos into the local library."""

from __future__ import annotations

import logging
import re
import shutil
import sqlite3
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import requests

from . import media, rights
from .cleanup import require_space
from .config import Settings
from .db import Database
from .errors import ClipAgentError, DuplicateError, PermanentError, RetryLater
from .jobs import enqueue

log = logging.getLogger("clipagent.ingest")

_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
_OFFLINE = re.compile(
    r"(?i)name resolution|getaddrinfo|failed to resolve|network is unreachable|timed out|"
    r"connection (refused|reset|aborted)|no route to host|unable to connect|tunnel connection failed|"
    r"remote end closed|http error 5\d\d|temporary failure"
)
OFFLINE_DELAY = 600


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


def add_youtube(db: Database, url: str, authorization_id: int) -> int:
    """Register a video and queue its download."""
    video_id = parse_video_id(url)
    auth = rights.get_active(db, authorization_id)
    if auth["kind"] == "own_file":
        raise PermanentError("An own_file authorization does not cover YouTube videos")
    if auth["video_id"] and auth["video_id"] != video_id:
        raise PermanentError(f"Authorization {authorization_id} covers a different video")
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
                    info.duration,
                    time.time(),
                ),
            ).lastrowid
            enqueue(con, "ingest", source_id)
    except sqlite3.IntegrityError as exc:
        raise DuplicateError("This file was added at the same moment by another process") from exc
    return source_id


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
    info = _call_ytdlp(source["url"], {}, download=False)
    if info.get("id") != video_id:
        raise PermanentError("YouTube returned a different video than the one requested")
    rights.check_youtube(
        auth, video_id=video_id, channel_id=info.get("channel_id"), license_name=info.get("license")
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


def discover_channel(db: Database, settings: Settings, authorization_id: int) -> list[int]:
    """Job: queue new videos of a watched channel, found through YouTube's free public feed."""
    auth = rights.get_active(db, authorization_id)
    if not auth["watch"] or not auth["channel_id"]:
        return []
    try:
        response = requests.get(
            "https://www.youtube.com/feeds/videos.xml", params={"channel_id": auth["channel_id"]}, timeout=30
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        if isinstance(exc, requests.HTTPError) and exc.response.status_code == 404:
            raise PermanentError("YouTube has no feed for this channel ID") from exc
        raise RetryLater(f"The channel feed is not reachable: {exc}", OFFLINE_DELAY) from exc
    try:
        entries = ET.fromstring(response.content).findall("a:entry", _NS)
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
