"""Connects the stages: ingest, transcribe, analyze, render. Publishing waits for a person.

Every stage checks whether its result already exists, so repeating one after a crash is harmless.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import replace
from pathlib import Path

import numpy as np

from . import dedupe, highlights, ingest, media, metadata, rights
from .cleanup import require_space
from .config import Settings
from .db import Database
from .errors import PermanentError
from .jobs import JobQueue, Worker, enqueue
from .publish import service
from .render import render_clip
from .transcribe import Transcript, Word, transcribe

log = logging.getLogger("clipagent.pipeline")


class Pipeline:
    def __init__(self, db: Database, settings: Settings):
        self.db = db
        self.settings = settings

    def worker(self) -> Worker:
        return Worker(
            JobQueue(self.db),
            {
                "ingest": self.ingest,
                "transcribe": self.transcribe,
                "analyze": self.analyze,
                "render": self.render,
                "publish": self.publish,
                "discover": self.discover,
            },
            on_failure=self.on_failure,
        )

    def _source(self, source_id: int):
        rights.check_source(self.db, source_id)
        return self.db.one("SELECT * FROM sources WHERE id=?", source_id)

    def _stage(self, source_id: int, status: str) -> None:
        self.db.run("UPDATE sources SET status=?, error=NULL WHERE id=?", status, source_id)

    def _next(self, kind: str, source_id: int) -> None:
        with self.db.tx() as con:
            enqueue(con, kind, source_id)

    def _levels_path(self, source_id: int) -> Path:
        return self.settings.work_dir / f"levels_{source_id}.npy"

    def ingest(self, source_id: int) -> None:
        self._stage(source_id, "ingesting")
        ingest.ingest_source(self.db, self.settings, source_id)
        self._next("transcribe", source_id)

    def transcribe(self, source_id: int) -> None:
        source = self._source(source_id)
        self._stage(source_id, "transcribing")
        levels_path = self._levels_path(source_id)
        known = self.db.one("SELECT 1 FROM transcripts WHERE source_id=?", source_id)
        if not known or not levels_path.exists():
            self.settings.ensure_dirs()
            video = Path(source["path"])
            if media.probe(video).has_audio:
                wav = self.settings.work_dir / f"audio_{source_id}.wav"
                if not wav.exists():
                    require_space(self.settings.work_dir, int(source["duration"] or 0) * 32_000)
                if not wav.exists():  # kept while waiting for the Whisper model
                    media.extract_audio(video, wav)
                levels = media.loudness_curve(wav)
                if not known:
                    sidecar = next(
                        (p for p in (video.with_suffix(".srt"), video.with_suffix(".vtt")) if p.exists()), None
                    )
                    progress = self.settings.work_dir / f"speech_{source_id}.json"
                    self._save_transcript(source_id, transcribe(wav, self.settings.transcribe, sidecar, progress))
                    progress.unlink(missing_ok=True)
                wav.unlink(missing_ok=True)
            else:
                levels = np.full(int(source["duration"] * 10) + 1, -80.0)
                if not known:
                    self._save_transcript(source_id, Transcript("none", "und", []))
            np.save(levels_path, levels)
        self._next("analyze", source_id)

    def _save_transcript(self, source_id: int, transcript: Transcript) -> None:
        self.db.run(
            "INSERT OR REPLACE INTO transcripts VALUES (?,?,?,?,?)",
            source_id,
            transcript.backend,
            transcript.language,
            transcript.dumps(),
            time.time(),
        )
        log.info("Source %d: %d words by %s", source_id, len(transcript.words), transcript.backend)

    def _words(self, source_id: int):
        row = self.db.one("SELECT * FROM transcripts WHERE source_id=?", source_id)
        if row is None:
            raise PermanentError("The transcript is missing")
        return Transcript.loads(row["backend"], row["language"], row["words"]).words

    def analyze(self, source_id: int) -> None:
        source = self._source(source_id)
        self._stage(source_id, "analyzing")
        if not self.db.one("SELECT 1 FROM clips WHERE source_id=?", source_id):
            found = highlights.find_highlights(
                self._words(source_id),
                np.load(self._levels_path(source_id)),
                source["duration"],
                self.settings.highlights,
            )
            roman = self.settings.render.urdu_script == "roman"
            rows = []
            for candidate in found:
                hashes = dedupe.frame_hashes(
                    Path(source["path"]), candidate.start, candidate.end - candidate.start
                )
                rows.append((candidate, hashes, metadata.describe(candidate, source["title"], roman=roman)))
            with self.db.tx() as con:
                existing = con.execute(
                    "SELECT id, source_id, start, end, text, frame_hashes FROM clips"
                ).fetchall()
                for candidate, hashes, meta in rows:
                    clip = {
                        "source_id": source_id,
                        "start": candidate.start,
                        "end": candidate.end,
                        "text": candidate.text,
                        "frame_hashes": hashes,
                    }
                    original = dedupe.find_duplicate(clip, existing)
                    clip_id = con.execute(
                        "INSERT INTO clips (source_id, start, end, score, category, reasons, text, title,"
                        " description, hashtags, status, duplicate_of, frame_hashes, created_at)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            source_id,
                            candidate.start,
                            candidate.end,
                            candidate.score,
                            candidate.category,
                            json.dumps(candidate.reasons),
                            candidate.text,
                            meta["title"],
                            meta["description"],
                            meta["hashtags"],
                            "duplicate" if original else "proposed",
                            original,
                            json.dumps(hashes),
                            time.time(),
                        ),
                    ).lastrowid
                    existing.append(clip | {"id": clip_id, "frame_hashes": json.dumps(hashes)})
                    if not original:
                        enqueue(con, "render", clip_id)
            if not rows:
                log.info("Source %d has no moment above the minimum score", source_id)
        self._stage(
            source_id,
            "ready" if self.db.one("SELECT 1 FROM clips WHERE source_id=?", source_id) else "no_highlights",
        )

    def render(self, clip_id: int) -> None:
        while True:  # again if a person changes the title or captions meanwhile
            clip = self.db.one("SELECT * FROM clips WHERE id=?", clip_id)
            if clip is None or clip["status"] not in ("proposed", "failed"):
                return
            source = self._source(clip["source_id"])
            require_space(self.settings.clips_dir)
            edited = clip["captions"] is not None
            words = service.clip_captions(self.db, clip)
            result = render_clip(
                Path(source["path"]),
                clip["start"],
                clip["end"],
                [Word(w.start + clip["start"], w.end + clip["start"], w.text, w.prob) for w in words],
                self.settings.clips_dir / f"clip_{clip_id:05}.mp4",
                # Edited captions are used exactly as the person wrote them.
                replace(self.settings.render, urdu_script="urdu") if edited else self.settings.render,
                clip["title"] if clip["text"] else "",
            )
            if self.db.run(
                "UPDATE clips SET status='rendered', path=?, thumbnail=?, srt=?, layout=?, error=NULL WHERE id=?"
                " AND status IN ('proposed','failed') AND revision=?",
                str(result.path),
                str(result.thumbnail),
                str(result.srt) if result.srt else None,
                result.layout,
                clip_id,
                clip["revision"],
            ):
                return

    def publish(self, publication_id: int) -> None:
        service.publish_job(self.db, self.settings, publication_id)

    def discover(self, authorization_id: int) -> None:
        added = ingest.discover_channel(self.db, self.settings, authorization_id)
        if added:
            self.db.event(f"authorization:{authorization_id}", f"Found {len(added)} new videos")

    def schedule_discovery(self) -> None:
        """Queue a feed check for every watched channel that is due."""
        due = time.time() - self.settings.ingest.discover_every_hours * 3600
        with self.db.tx() as con:
            for row in con.execute(
                "SELECT id FROM authorizations a WHERE watch=1 AND revoked_at IS NULL AND NOT EXISTS"
                " (SELECT 1 FROM jobs WHERE kind='discover' AND target_id=a.id AND updated_at > ?)",
                (due,),
            ).fetchall():
                enqueue(con, "discover", row["id"])

    def on_failure(self, kind: str, target_id: int, message: str) -> None:
        if kind in ("ingest", "transcribe", "analyze"):
            self.db.run("UPDATE sources SET status='failed', error=? WHERE id=?", message, target_id)
        elif kind == "render":
            self.db.run(
                "UPDATE clips SET status='failed', error=? WHERE id=? AND status='proposed'", message, target_id
            )
        elif kind == "publish":
            service.failed(self.db, target_id, message)
