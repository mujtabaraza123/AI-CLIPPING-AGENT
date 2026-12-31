"""SQLite storage. WAL mode lets the worker and the dashboard share one file safely."""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .logs import redact

SCHEMA_VERSION = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS authorizations (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN
    ('own_channel','permission','creative_commons','public_domain','own_file')),
  channel_id TEXT, video_id TEXT,
  holder TEXT NOT NULL, evidence TEXT NOT NULL, attribution TEXT NOT NULL DEFAULT '',
  watch INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL, revoked_at REAL
);
CREATE TABLE IF NOT EXISTS sources (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('youtube','file')),
  external_id TEXT NOT NULL UNIQUE,
  url TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '',
  channel_id TEXT, channel_name TEXT, license TEXT,
  authorization_id INTEGER NOT NULL REFERENCES authorizations(id),
  path TEXT, sha256 TEXT UNIQUE, duration REAL,
  status TEXT NOT NULL DEFAULT 'queued', error TEXT,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS transcripts (
  source_id INTEGER PRIMARY KEY REFERENCES sources(id),
  backend TEXT NOT NULL, language TEXT NOT NULL, words TEXT NOT NULL, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS clips (
  id INTEGER PRIMARY KEY,
  source_id INTEGER NOT NULL REFERENCES sources(id),
  start REAL NOT NULL, end REAL NOT NULL,
  score REAL NOT NULL, category TEXT NOT NULL, reasons TEXT NOT NULL DEFAULT '[]',
  text TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL, description TEXT NOT NULL, hashtags TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'proposed' CHECK (status IN
    ('proposed','rendered','duplicate','failed','rejected')),
  duplicate_of INTEGER REFERENCES clips(id),
  path TEXT, thumbnail TEXT, srt TEXT, layout TEXT, frame_hashes TEXT, error TEXT,
  created_at REAL NOT NULL,
  UNIQUE (source_id, start, end)
);
CREATE TABLE IF NOT EXISTS publications (
  id INTEGER PRIMARY KEY,
  clip_id INTEGER NOT NULL REFERENCES clips(id),
  platform TEXT NOT NULL CHECK (platform IN ('youtube','instagram')),
  mode TEXT NOT NULL CHECK (mode IN ('dry_run','live')),
  status TEXT NOT NULL CHECK (status IN
    ('approved','uploading','dry_run_ok','published','failed','needs_review','cancelled')),
  privacy TEXT NOT NULL,
  scheduled_at REAL, approved_at REAL NOT NULL, published_at REAL,
  remote_state TEXT NOT NULL DEFAULT '{}', remote_id TEXT, remote_url TEXT, error TEXT,
  UNIQUE (clip_id, platform)
);
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL, target_id INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','done','failed','cancelled')),
  attempts INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL DEFAULT 4,
  run_after REAL NOT NULL, lease_until REAL, worker TEXT, error TEXT,
  created_at REAL NOT NULL, updated_at REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS jobs_active ON jobs (kind, target_id) WHERE status IN ('queued','running');
CREATE INDEX IF NOT EXISTS jobs_ready ON jobs (status, run_after);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, level TEXT NOT NULL, subject TEXT NOT NULL, message TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS preferences (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS watched_files (
  path TEXT PRIMARY KEY, size INTEGER NOT NULL, mtime REAL NOT NULL,
  state TEXT NOT NULL, message TEXT NOT NULL DEFAULT '', seen_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS workers (name TEXT PRIMARY KEY, seen_at REAL NOT NULL);
"""


# Columns added after the first version. Older databases get them when they are opened; their data stays as it is.
ADDED_COLUMNS = (
    ("clips", "captions", "TEXT"),  # words corrected by a person
    ("clips", "revision", "INTEGER NOT NULL DEFAULT 0"),  # grows when the video must be made again
    ("clips", "low_score", "INTEGER NOT NULL DEFAULT 0"),  # below the minimum: offered for review only
    ("clips", "chosen_by_hand", "REAL"),  # approved for Instagram, to be posted by the person
    ("sources", "analysis", "TEXT"),  # what the last search for moments found, for explanations
    ("jobs", "dismissed_at", "REAL"),  # a person has seen this failure and hid it
    ("authorizations", "channel_name", "TEXT"),
    ("publications", "by_hand", "INTEGER NOT NULL DEFAULT 0"),  # posted by the person, not by this program
)


class Database:
    """Opens a short-lived connection per transaction, so it is safe to share between threads."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.tx() as con:
            version = con.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise RuntimeError(f"{path} was created by a newer version of clipagent")
        con = self._connect()
        try:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript(SCHEMA)
            for table, name, kind in ADDED_COLUMNS:
                if name not in [row["name"] for row in con.execute(f"PRAGMA table_info({table})")]:
                    try:
                        con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
                    except sqlite3.OperationalError as exc:  # another process was faster
                        if "duplicate column" not in str(exc):
                            raise
            con.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        finally:
            con.close()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        return con

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """A write transaction: commits on success, rolls back on any exception."""
        con = self._connect()
        try:
            con.execute("BEGIN IMMEDIATE")
            try:
                yield con
            except BaseException:
                con.execute("ROLLBACK")
                raise
            con.execute("COMMIT")
        finally:
            con.close()

    def all(self, sql: str, *args) -> list[sqlite3.Row]:
        con = self._connect()
        try:
            return con.execute(sql, args).fetchall()
        finally:
            con.close()

    def one(self, sql: str, *args) -> sqlite3.Row | None:
        rows = self.all(sql, *args)
        return rows[0] if rows else None

    def run(self, sql: str, *args) -> int:
        """Execute one write; returns the number of rows changed."""
        with self.tx() as con:
            return con.execute(sql, args).rowcount

    def preference(self, key: str, default=None):
        """A choice made in the dashboard. (Everything else is configured in config.toml.)"""
        row = self.one("SELECT value FROM preferences WHERE key=?", key)
        return json.loads(row["value"]) if row else default

    def prefer(self, key: str, value) -> None:
        self.run(
            "INSERT INTO preferences (key, value, updated_at) VALUES (?,?,?)"
            " ON CONFLICT (key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            key,
            json.dumps(value),
            time.time(),
        )

    def event(self, subject: str, message: str, level: str = "info") -> None:
        self.run(
            "INSERT INTO events (ts, level, subject, message) VALUES (?,?,?,?)",
            time.time(),
            level,
            subject,
            redact(message),
        )
