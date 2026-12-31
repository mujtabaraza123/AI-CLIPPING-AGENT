"""A persistent job queue with leases, retries and crash recovery.

A running job holds a lease that a heartbeat thread keeps extending. If the process dies the lease
runs out and the job goes back in the queue, so work continues where it stopped.
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from sqlite3 import Connection, Row

from .db import Database
from .errors import PermanentError, RetryLater
from .logs import redact

log = logging.getLogger("clipagent.jobs")

LEASE_SECONDS = 120
BACKOFF_BASE = 30
BACKOFF_MAX = 3600

# Never hidden: a post that may or may not be online. (An older failed job of the same post counts too.)
DISMISSABLE = (
    "NOT (kind='publish' AND EXISTS"
    " (SELECT 1 FROM publications p WHERE p.id=jobs.target_id AND p.status='needs_review'))"
)
# Failures that still ask for attention.
OPEN_FAILURES = f"status='failed' AND (dismissed_at IS NULL OR NOT {DISMISSABLE})"

Handler = Callable[[int], None]
FailureHook = Callable[[str, int, str], None]


def enqueue(con: Connection, kind: str, target_id: int, run_after: float | None = None) -> bool:
    """Add a job unless the same one is already queued or running. Returns whether it was added."""
    now = time.time()
    cursor = con.execute(
        "INSERT INTO jobs (kind, target_id, run_after, created_at, updated_at) VALUES (?,?,?,?,?)"
        " ON CONFLICT DO NOTHING",
        (kind, target_id, run_after or now, now, now),
    )
    return cursor.rowcount == 1


class JobQueue:
    def __init__(self, db: Database, lease_seconds: float = LEASE_SECONDS):
        self.db = db
        self.lease_seconds = lease_seconds

    def recover(self) -> list[Row]:
        """Requeue jobs whose worker disappeared; fail, and return, those that keep killing it."""
        now = time.time()
        with self.db.tx() as con:
            failed = con.execute(
                "UPDATE jobs SET status='failed', lease_until=NULL, updated_at=?,"
                " error='The worker stopped unexpectedly on every attempt'"
                " WHERE status='running' AND lease_until < ? AND attempts >= max_attempts RETURNING *",
                (now, now),
            ).fetchall()
            requeued = con.execute(
                "UPDATE jobs SET status='queued', lease_until=NULL, worker=NULL, run_after=?, updated_at=?"
                " WHERE status='running' AND lease_until < ?",
                (now, now, now),
            ).rowcount
        if failed or requeued:
            log.warning("Recovered interrupted jobs: %d requeued, %d failed", requeued, len(failed))
        return failed

    def claim(self, worker: str) -> Row | None:
        now = time.time()
        with self.db.tx() as con:
            return con.execute(
                "UPDATE jobs SET status='running', worker=?, attempts=attempts+1, lease_until=?, updated_at=?"
                " WHERE id = (SELECT id FROM jobs WHERE status='queued' AND run_after <= ?"
                " ORDER BY run_after, id LIMIT 1) RETURNING *",
                (worker, now + self.lease_seconds, now, now),
            ).fetchone()

    def extend(self, job_id: int, worker: str) -> bool:
        now = time.time()
        return (
            self.db.run(
                "UPDATE jobs SET lease_until=?, updated_at=? WHERE id=? AND worker=? AND status='running'",
                now + self.lease_seconds,
                now,
                job_id,
                worker,
            )
            == 1
        )

    def finish(self, job: Row) -> None:
        self.db.run(
            "UPDATE jobs SET status='done', error=NULL, lease_until=NULL, updated_at=?"
            " WHERE id=? AND worker=? AND status='running'",
            time.time(),
            job["id"],
            job["worker"],
        )

    def postpone(self, job: Row, error: RetryLater) -> None:
        now = time.time()
        self.db.run(
            "UPDATE jobs SET status='queued', attempts=attempts-1, run_after=?, error=?, lease_until=NULL,"
            " updated_at=? WHERE id=? AND worker=? AND status='running'",
            now + error.delay,
            redact(str(error)),
            now,
            job["id"],
            job["worker"],
        )

    def fail(self, job: Row, error: Exception) -> bool:
        """Schedule a retry, or give up. Returns True when the failure is final."""
        now = time.time()
        final = isinstance(error, PermanentError) or job["attempts"] >= job["max_attempts"]
        delay = min(BACKOFF_BASE * 2 ** (job["attempts"] - 1), BACKOFF_MAX)
        self.db.run(
            "UPDATE jobs SET status=?, run_after=?, error=?, lease_until=NULL, updated_at=?"
            " WHERE id=? AND worker=? AND status='running'",
            "failed" if final else "queued",
            now + delay,
            redact(f"{type(error).__name__}: {error}")[:2000],
            now,
            job["id"],
            job["worker"],
        )
        return final

    def retry(self, job_id: int) -> bool:
        """Manually requeue a failed job. Posts are excluded: they need a new approval instead."""
        now = time.time()
        return (
            self.db.run(
                "UPDATE OR IGNORE jobs SET status='queued', attempts=0, run_after=?, error=NULL, updated_at=?,"
                " dismissed_at=NULL"
                " WHERE id=? AND status='failed' AND kind<>'publish'",
                now,
                now,
                job_id,
            )
            == 1
        )

    def dismiss(self, job_id: int | None = None) -> int:
        """Hide failures a person has seen (all of them without an ID). They stay in the history.

        A post that may be online stays visible until someone has checked it."""
        return self.db.run(
            f"UPDATE jobs SET dismissed_at=? WHERE status='failed' AND dismissed_at IS NULL AND {DISMISSABLE}"
            " AND id=COALESCE(?, id)",
            time.time(),
            job_id,
        )


class Worker:
    def __init__(
        self,
        queue: JobQueue,
        handlers: Mapping[str, Handler],
        on_failure: FailureHook | None = None,
        name: str | None = None,
    ):
        self.queue = queue
        self.handlers = handlers
        self.on_failure = on_failure
        self.name = name or f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self.stop = threading.Event()

    def _seen(self) -> None:
        self.queue.db.run(
            "INSERT INTO workers (name, seen_at) VALUES (?,?)"
            " ON CONFLICT (name) DO UPDATE SET seen_at=excluded.seen_at",
            self.name,
            time.time(),
        )

    def _heartbeat(self, job_id: int, done: threading.Event) -> None:
        while not done.wait(self.queue.lease_seconds / 4):
            try:
                self._seen()
                if not self.queue.extend(job_id, self.name):
                    return
            except Exception:  # a locked database must not kill the heartbeat
                log.exception("Heartbeat failed; will try again")

    def run_one(self) -> bool:
        """Process one ready job. Returns False when nothing is ready."""
        for lost in self.queue.recover():
            if self.on_failure:
                self.on_failure(lost["kind"], lost["target_id"], lost["error"])
        job = self.queue.claim(self.name)
        if job is None:
            return False
        subject = f"{job['kind']}:{job['target_id']}"
        log.info("Start %s (attempt %d)", subject, job["attempts"])
        done = threading.Event()
        beat = threading.Thread(target=self._heartbeat, args=(job["id"], done), daemon=True)
        beat.start()
        started = time.monotonic()
        try:
            handler = self.handlers.get(job["kind"])
            if handler is None:
                raise PermanentError(f"No handler for job kind {job['kind']!r}")
            handler(job["target_id"])
        except RetryLater as exc:
            self.queue.postpone(job, exc)
            log.info("Postponed %s by %.0fs: %s", subject, exc.delay, exc)
            self.queue.db.event(subject, f"Postponed: {exc}")
        except Exception as exc:
            final = self.queue.fail(job, exc)
            log.log(
                logging.ERROR if final else logging.WARNING,
                "%s %s: %s",
                "Failed" if final else "Will retry",
                subject,
                exc,
                exc_info=not isinstance(exc, PermanentError),
            )
            self.queue.db.event(
                subject, f"{'Failed' if final else 'Will retry'}: {exc}", "error" if final else "warning"
            )
            if final and self.on_failure:
                self.on_failure(job["kind"], job["target_id"], redact(str(exc)))
        else:
            self.queue.finish(job)
            log.info("Done %s in %.1fs", subject, time.monotonic() - started)
            self.queue.db.event(subject, f"Done in {time.monotonic() - started:.1f}s")
        finally:
            done.set()
            beat.join(timeout=5)
        return True

    def drain(self) -> int:
        """Run until no job is ready."""
        count = 0
        while not self.stop.is_set() and self.run_one():
            count += 1
        return count

    def run_forever(self, poll_seconds: float = 3, tick: Callable[[], None] | None = None) -> None:
        log.info("Worker %s started", self.name)
        try:
            while not self.stop.is_set():
                self._seen()
                if tick:
                    try:
                        tick()
                    except Exception:
                        log.exception("Periodic task failed")
                if not self.run_one():
                    self.stop.wait(poll_seconds)
        finally:
            self.queue.db.run("DELETE FROM workers WHERE name=?", self.name)
            log.info("Worker %s stopped", self.name)
