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

from . import dedupe, highlights, ingest, media, metadata, rights, watch
from .cleanup import require_space
from .config import Settings
from .db import Database
from .errors import PermanentError
from .explain import explain_search
from .jobs import JobQueue, Worker, enqueue
from .publish import service
from .render import render_clip
from .transcribe import Transcript, Word, transcribe

log = logging.getLogger("clipagent.pipeline")
# Seconds until the YouTube connection is checked again. An ended one stays ended until a new one is made.
LOOK_AGAIN = {"ok": 6 * 3600, "unknown": 900, "connecting": 360, "failed": 600, "expired": float("inf")}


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
                "reanalyze": self.reanalyze,
                "render": self.render,
                "publish": self.publish,
                "discover": self.discover,
                "import": lambda number: watch.bring_in(self.db, self.settings, number),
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
        self._stage(source_id, "transcribing")
        self._listen(source_id)
        self._next("analyze", source_id)

    def _listen(self, source_id: int) -> None:
        """Make the transcript and the loudness curve, unless they exist."""
        source = self._source(source_id)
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
        if not self.db.one("SELECT 1 FROM clips WHERE source_id=?", source_id):
            self._search(source_id)
        self._finish_analysis(source_id)

    def reanalyze(self, source_id: int) -> None:
        """Search again with the saved transcript. Existing clips are never repeated or changed."""
        self._listen(source_id)
        self._search(source_id)
        self._finish_analysis(source_id)

    def analyse_again(self, source_id: int) -> None:
        """Ask for a new search. The saved transcript is used, so this is quick."""
        source = self._source(source_id)
        if source is None:
            raise PermanentError(f"Source {source_id} does not exist")
        if not self.db.one("SELECT 1 FROM transcripts WHERE source_id=?", source_id):
            raise PermanentError("This video has not been transcribed yet, so there is nothing to analyse again")
        if not Path(source["path"] or "").is_file():
            raise PermanentError("The library copy of this video was cleaned up. Add the file again to analyse it")
        with self.db.tx() as con:
            if con.execute(
                "SELECT 1 FROM jobs WHERE kind IN ('ingest','transcribe','analyze','reanalyze') AND target_id=?"
                " AND status IN ('queued','running')",
                (source_id,),
            ).fetchone():
                raise PermanentError("This video is being worked on already")
            enqueue(con, "reanalyze", source_id)
            con.execute("UPDATE sources SET status='queued', error=NULL WHERE id=?", (source_id,))

    def _finish_analysis(self, source_id: int) -> None:
        found = self.db.one("SELECT 1 FROM clips WHERE source_id=?", source_id)
        self._stage(source_id, "ready" if found else "no_highlights")

    def _search(self, source_id: int) -> None:
        source = self._source(source_id)
        self._stage(source_id, "analyzing")
        old = self.db.all("SELECT * FROM clips WHERE source_id=?", source_id)
        # Low-score clips nobody has decided about may turn out to be good after all.
        undecided = [
            c
            for c in old
            if c["low_score"] == 1
            and c["status"] in ("proposed", "rendered", "failed")
            and not self.db.one("SELECT 1 FROM publications WHERE clip_id=?", c["id"])
        ]
        settled = [c for c in old if c["id"] not in {u["id"] for u in undecided}]
        report = highlights.search(
            self._words(source_id),
            np.load(self._levels_path(source_id)),
            source["duration"],
            self.settings.highlights,
            [(c["start"], c["end"]) for c in settled],
        )
        promoted, new = {}, []
        for candidate in report.chosen:
            span = (candidate.start, candidate.end)
            twin = next((c for c in undecided if dedupe.time_overlap(span, (c["start"], c["end"])) > 0.5), None)
            if twin:
                promoted[twin["id"]] = candidate.score
            elif not any(highlights.shared(span, (c["start"], c["end"])) > 1 for c in undecided):
                new.append((candidate, 0))
        if not old:
            new += [(candidate, 1) for candidate in report.low]
        roman = self.settings.render.urdu_script == "roman"
        rows = []
        for candidate, low in new:
            hashes = dedupe.frame_hashes(Path(source["path"]), candidate.start, candidate.end - candidate.start)
            rows.append((candidate, low, hashes, metadata.describe(candidate, source["title"], roman=roman)))
        added = 0
        with self.db.tx() as con:
            for clip_id, score in promoted.items():
                con.execute("UPDATE clips SET low_score=0, score=? WHERE id=?", (score, clip_id))
            existing = con.execute("SELECT id, source_id, start, end, text, frame_hashes FROM clips").fetchall()
            for candidate, low, hashes, meta in rows:
                clip = {
                    "source_id": source_id,
                    "start": candidate.start,
                    "end": candidate.end,
                    "text": candidate.text,
                    "frame_hashes": hashes,
                }
                original = dedupe.find_duplicate(clip, existing)
                if original and old:
                    continue  # a search that is repeated must not collect more and more duplicates
                clip_id = con.execute(
                    "INSERT INTO clips (source_id, start, end, score, category, reasons, text, title,"
                    " description, hashtags, status, duplicate_of, frame_hashes, created_at, low_score)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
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
                        low,
                    ),
                ).lastrowid
                existing.append(clip | {"id": clip_id, "frame_hashes": json.dumps(hashes)})
                if not original:
                    added += 1
                    enqueue(con, "render", clip_id)
            summary = report.summary | {
                "found": len(report.chosen),
                "low": 0 if old else len(report.low),
                "added": added,
                "promoted": len(promoted),
                "again": bool(old),
                "at": time.time(),
            }
            con.execute("UPDATE sources SET analysis=? WHERE id=?", (json.dumps(summary), source_id))
        log.info("Source %d: %s", source_id, explain_search(summary)[0])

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

    def tick(self) -> None:
        """Regular duties of the worker, between two jobs."""
        self.schedule_discovery()
        watch.look(self.db)
        self.check_connection()

    def check_connection(self) -> None:
        """Notice an ended YouTube connection before a post fails because of it."""
        publisher = service.make_publisher("youtube", self.settings)
        if publisher.missing():
            return
        known = self.db.preference(service.YOUTUBE_STATE)
        if known:
            newer = publisher.token_path.stat().st_mtime > known["at"]
            if not newer and time.time() - known["at"] < LOOK_AGAIN[known["state"]]:
                return
        service.remember_connection(self.db, publisher.connection())

    def schedule_discovery(self) -> None:
        """Queue a feed check for every watched channel that is due."""
        if ingest.youtube_paused(self.db):
            return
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
        elif kind == "reanalyze":
            self._finish_analysis(target_id)  # what was there before is still there; the job shows the error
        elif kind == "render":
            self.db.run(
                "UPDATE clips SET status='failed', error=? WHERE id=? AND status='proposed'", message, target_id
            )
        elif kind == "import":
            watch.failed(self.db, target_id, message)
        elif kind == "publish":
            service.failed(self.db, target_id, message)
