"""Command line interface. Run `clipagent --help`."""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime
from pathlib import Path

from . import __version__, cleanup, ingest, rights, watch
from .config import Settings, load_settings
from .db import Database
from .doctor import cmd_doctor, cmd_models
from .errors import ClipAgentError, PermanentError
from .explain import explain, explain_search
from .jobs import OPEN_FAILURES, JobQueue
from .logs import setup_logging
from .pipeline import Pipeline
from .publish import schedule, service
from .quiet import harmless_messages


def _table(rows, columns: list[str]) -> None:
    if not rows:
        print("Nothing here yet.")
        return
    cells = [
        [str(row[c] if row[c] is not None else "")[: None if c in ("path", "remote_url") else 60] for c in columns]
        for row in rows
    ]
    widths = [max(len(c), *(len(r[i]) for r in cells)) for i, c in enumerate(columns)]
    for line in [columns, ["-" * w for w in widths], *cells]:
        print("  ".join(value.ljust(width) for value, width in zip(line, widths, strict=True)).rstrip())


def cmd_authorize(args, db: Database, settings: Settings) -> int:
    channel, video, name = args.channel or "", args.video or "", ""
    if channel and not re.fullmatch(r"UC[\w-]{22}", channel):
        link = ingest.look_up(channel)
        if not link.channel_id:
            raise PermanentError(link.note)
        channel, name = link.channel_id, link.channel_name
        print(f"Channel: {name or 'name unknown'} ({channel})")
    if video and not re.fullmatch(r"[\w-]{11}", video):
        video = ingest.parse_video_id(video)
    number = rights.add_authorization(
        db,
        args.kind,
        args.holder,
        args.evidence,
        channel_id=channel,
        video_id=video,
        channel_name=name,
        attribution=args.credit or "",
        watch=args.watch,
    )
    print(f"Authorization {number} saved.")
    return 0


def cmd_authorizations(args, db: Database, settings: Settings) -> int:
    _table(
        db.all(
            "SELECT id, kind, holder, COALESCE(video_id, channel_id) AS covers, watch,"
            " CASE WHEN revoked_at IS NULL THEN 'active' ELSE 'revoked' END AS state FROM authorizations"
        ),
        ["id", "kind", "holder", "covers", "watch", "state"],
    )
    return 0


def cmd_revoke(args, db: Database, settings: Settings) -> int:
    if not rights.revoke(db, args.id):
        raise PermanentError(f"There is no active authorization {args.id}")
    print(f"Authorization {args.id} revoked. Its clips can no longer be rendered or published.")
    return 0


def cmd_add(args, db: Database, settings: Settings) -> int:
    if Path(args.source).is_file():
        number = ingest.add_file(db, settings, Path(args.source), args.auth, args.title or "")
    else:
        try:
            number = ingest.add_youtube(db, args.source, args.auth)
        except PermanentError as exc:
            if "Not a YouTube" in str(exc):
                raise PermanentError(f"{args.source!r} is neither a file nor a YouTube video link") from exc
            raise
    print(f"Source {number} queued. The worker will process it.")
    return 0


def cmd_analyse(args, db: Database, settings: Settings) -> int:
    pipeline = Pipeline(db, settings)
    pipeline.analyse_again(args.source)
    print(f"Source {args.source} will be analysed again. Its saved transcript is used.")
    return 0


def cmd_dismiss(args, db: Database, settings: Settings) -> int:
    if args.job is None and not args.all:
        raise PermanentError("Name one failed job, or use --all")
    count = JobQueue(db).dismiss(None if args.all else args.job)
    if not count and not args.all:
        raise PermanentError("Only failed jobs can be dismissed, and never a post that needs your decision")
    print(f"{count} failures dismissed. They stay in the history: clipagent status --all")
    return 0


def cmd_status(args, db: Database, settings: Settings) -> int:
    print("Sources")
    _table(
        db.all("SELECT id, title, status, error FROM sources ORDER BY id DESC LIMIT 20"),
        ["id", "title", "status", "error"],
    )
    for row in db.all(
        "SELECT id, title, analysis FROM sources WHERE status='no_highlights' ORDER BY id DESC LIMIT 5"
    ):
        summary = json.loads(row["analysis"]) if row["analysis"] else None
        what, todo = explain_search(summary)
        print(f"\nSource {row['id']} has no clips. {what} {todo}")
        for best in summary["best"] if summary else ():
            print(
                f"  {best['start']:7.1f}s to {best['end']:.1f}s  score {best['score']:.2f}"
                f"  {', '.join(best['weak'])}"
            )
        print(f"  To search again: clipagent analyse {row['id']}")
    failed = "status='failed'" if args.all else OPEN_FAILURES
    print("\nOpen or failed jobs")
    _table(
        db.all(
            "SELECT id, kind, target_id, status, attempts, error FROM jobs"
            f" WHERE status IN ('queued','running') OR ({failed})"
            " ORDER BY id DESC LIMIT ?",
            1000 if args.all else 20,
        ),
        ["id", "kind", "target_id", "status", "attempts", "error"],
    )
    print("\nPosts")
    _table(
        db.all(
            "SELECT id, clip_id, platform, mode, status, remote_url, error FROM publications"
            " ORDER BY id DESC LIMIT 20"
        ),
        ["id", "clip_id", "platform", "mode", "status", "remote_url", "error"],
    )
    return 0


def cmd_clips(args, db: Database, settings: Settings) -> int:
    _table(
        db.all(
            "SELECT id, source_id, ROUND(end-start) AS seconds, ROUND(score,2) AS score, category, status,"
            " CASE low_score WHEN 1 THEN 'Low score' WHEN 2 THEN 'accepted' ELSE '' END AS note,"
            " title, path FROM clips ORDER BY id DESC LIMIT 100"
        ),
        ["id", "source_id", "seconds", "score", "category", "status", "note", "title", "path"],
    )
    return 0


def _typed_yes() -> bool:
    try:
        return sys.stdin.isatty() and input("Type yes to continue: ").strip().lower() == "yes"
    except EOFError:
        return False


def cmd_mode(args, db: Database, settings: Settings) -> int:
    if args.mode:
        if args.mode == "live":
            print(
                "LIVE means: clips you approve from now on are really posted. Earlier rehearsals are not posted."
            )
            if not _typed_yes():
                print("Nothing was changed.")
                return 1
        service.switch_mode(db, settings, args.mode, confirmed=True)
    print(f"Mode: {service.current_mode(db, settings)}")
    return 0


def cmd_watch(args, db: Database, settings: Settings) -> int:
    if args.stop:
        watch.stop(db)
        print("The folder is not watched any more.")
        return 0
    if args.folder:
        print(f"Everything you put in {args.folder} will count as YOUR OWN content and be processed by itself.")
        if not _typed_yes():
            print("Nothing was changed.")
            return 1
        watch.begin(db, settings, args.folder, args.holder or "", confirmed=True)
    chosen = watch.current(db)
    print(f"Watched folder: {chosen['path']}" if chosen else "No folder is watched.")
    _table(
        db.all("SELECT path, state, message FROM watched_files ORDER BY seen_at DESC LIMIT 50"),
        ["state", "message", "path"],
    )
    return 0


def cmd_schedule(args, db: Database, settings: Settings) -> int:
    if args.times:
        schedule.set_times(db, settings, args.times)
    print(f"Posting times: {', '.join(schedule.times(db))}")
    print(f"Next free time: {datetime.fromtimestamp(service.next_planned(db, settings)):%a %d %b %Y, %H:%M}")
    return 0


def cmd_posted(args, db: Database, settings: Settings) -> int:
    try:
        at = datetime.fromisoformat(args.date).timestamp() if args.date else time.time()
    except ValueError as exc:
        raise PermanentError("Write the date like 2027-01-31") from exc
    number = service.posted_by_hand(db, args.clip, args.platform, at, args.url or "")
    print(f"Recorded as post {number}. Clip {args.clip} will not be posted on {args.platform} again.")
    return 0


def cmd_approve(args, db: Database, settings: Settings) -> int:
    when = None
    if args.planned:
        when = service.next_planned(db, settings)
    elif args.at:
        try:
            when = datetime.fromisoformat(args.at).timestamp()
        except ValueError as exc:
            raise PermanentError("Write the time like 2027-01-31T18:30") from exc
    mode = service.current_mode(db, settings)
    if mode == "live" and not args.yes:
        clip = db.one("SELECT title FROM clips WHERE id=?", args.clip)
        privacy = "public" if args.platform == "instagram" else args.privacy or settings.publishing.youtube_privacy
        print(f"This will really post clip {args.clip} ({clip['title'] if clip else '?'}) on {args.platform}.")
        print("EVERYONE can see it at once." if privacy == "public" else f"It will be {privacy}.")
        if not _typed_yes():
            print("Nothing was approved.")
            return 1
    number = service.approve(db, settings, args.clip, args.platform, privacy=args.privacy, scheduled_at=when)
    print(f"Post {number} approved ({mode}).")
    return 0


def cmd_accept(args, db: Database, settings: Settings) -> int:
    service.accept_low_score(db, args.clip)
    print(f"Clip {args.clip} accepted. It can be approved now.")
    return 0


def cmd_reject(args, db: Database, settings: Settings) -> int:
    service.reject(db, args.clip)
    print(f"Clip {args.clip} rejected.")
    return 0


def cmd_cancel(args, db: Database, settings: Settings) -> int:
    if not service.cancel(db, args.post):
        raise PermanentError("Only an approved post whose upload has not started can be cancelled")
    print(f"Post {args.post} cancelled.")
    return 0


def cmd_resolve(args, db: Database, settings: Settings) -> int:
    if not service.resolve(db, args.post, args.outcome == "online", args.url or ""):
        raise PermanentError(f"Post {args.post} is not waiting for a review")
    print("Saved.")
    return 0


def cmd_retry(args, db: Database, settings: Settings) -> int:
    if not JobQueue(db).retry(args.job):
        raise PermanentError("Only failed jobs can be retried, and a failed post needs a new approval instead")
    print(f"Job {args.job} queued again.")
    return 0


def cmd_cleanup(args, db: Database, settings: Settings) -> int:
    files = cleanup.removable(db, settings)
    if not files:
        print("Nothing to delete: every file is still in use.")
        return 0
    for why, path in files:
        print(f"{path.stat().st_size / 1e6:8.0f} MB  {why}: {path}")
    if not args.yes:
        print("\nNothing was deleted. To delete these files, run: clipagent cleanup --yes")
        return 0
    print(f"Freed {cleanup.remove(files) / 1e6:.0f} MB.")
    return 0


def cmd_connect(args, db: Database, settings: Settings) -> int:
    from .publish.youtube import YouTubePublisher

    if args.platform == "youtube":
        publisher = YouTubePublisher(settings)
        found = publisher.misnamed_client()
        if found and not args.from_dashboard:
            print(f"Found {found.name}. The program expects it as {publisher.client_path}.")
            print("Rename it now? Nothing else changes, and its content is not shown.")
            if _typed_yes():
                publisher.adopt_client(found)
        service.remember_connection(db, "connecting")
        try:
            publisher.connect()
        except ClipAgentError as exc:
            service.remember_connection(db, "failed", str(exc))
            raise
        service.remember_connection(db, "ok")
        print("YouTube connected. The connection is stored only on this computer.")
        return 0
    problem = service.make_publisher("instagram", settings).missing()
    print(problem or "Instagram credentials found.")
    return 1 if problem else 0


def cmd_worker(args, db: Database, settings: Settings) -> int:
    pipeline = Pipeline(db, settings)
    worker = pipeline.worker()

    def stop(number, _frame) -> None:
        """First signal: finish the current job. Second: quit at once; the job is recovered at the next start."""
        worker.stop.set()
        signal.signal(number, signal.SIG_DFL)
        print("Stopping after the current job. Press Ctrl+C again to quit now.", file=sys.stderr)

    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, stop)
    if getattr(args, "once", False):
        pipeline.schedule_discovery()
        print(f"Processed {worker.drain()} jobs.")
    else:
        worker.run_forever(tick=pipeline.tick)
    return 0


def _dashboard_command(port: int, module: str = "streamlit") -> list[str]:
    # Bound to this computer only: the dashboard has no login and can approve posts.
    return [
        sys.executable,
        "-m",
        module,
        "run",
        str(Path(__file__).with_name("dashboard.py")),
        "--server.address",
        "127.0.0.1",
        "--server.port",
        str(port),
        "--server.headless",  # otherwise its first start waits for an e-mail address in the terminal
        "true",
        "--server.maxUploadSize",
        "4000",
        "--client.toolbarMode",
        "minimal",  # no "Deploy" button: nothing here belongs on a public server
        "--browser.gatherUsageStats",
        "false",
    ]


def _child_environment(args) -> dict[str, str]:
    env = dict(os.environ)
    env.setdefault("STREAMLIT_LOGGER_HIDE_WELCOME_MESSAGE", "true")  # includes advice for programmers
    if args.config:
        env["CLIPAGENT_CONFIG"] = str(Path(args.config).resolve())
    return env


def _port_open(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(1)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def _open_browser(args) -> None:
    """Show the dashboard as soon as it answers."""

    def wait() -> None:
        for _ in range(120):
            if _port_open(args.port):
                webbrowser.open(f"http://127.0.0.1:{args.port}")
                return
            time.sleep(0.5)

    if not args.no_browser:
        threading.Thread(target=wait, daemon=True).start()


def _already_running(args) -> bool:
    if not _port_open(args.port):
        return False
    print(f"The clip agent seems to be running already: http://127.0.0.1:{args.port}")
    print("If that page shows something else, start with another number: clipagent start --port 8600")
    return True


def cmd_dashboard(args, db: Database, settings: Settings) -> int:
    if _already_running(args):
        return 1
    _open_browser(args)
    return subprocess.call(_dashboard_command(args.port), env=_child_environment(args))


def cmd_start(args, db: Database, settings: Settings) -> int:
    if _already_running(args):
        return 1
    dashboard = subprocess.Popen(
        _dashboard_command(args.port, "clipagent.serve"), env=_child_environment(args), stdin=subprocess.PIPE
    )
    _open_browser(args)
    print(f"Dashboard: http://127.0.0.1:{args.port}  (Ctrl+C stops everything)")
    try:
        return cmd_worker(args, db, settings)
    finally:
        dashboard.terminate()
        try:
            dashboard.wait(10)
        except subprocess.TimeoutExpired:
            dashboard.kill()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="clipagent", description="Turn authorized videos into vertical clips.")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--config", help="settings file (default: config.toml)")
    parser.add_argument("-v", "--verbose", action="store_true")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def add(name: str, function, text: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=text, description=text)
        sub.set_defaults(function=function)
        return sub

    add("doctor", cmd_doctor, "check everything and explain problems in simple words")
    p = add("models", cmd_models, "download the free speech recognition model now instead of at first use")
    p.add_argument("--urdu", action="store_true", help="also download the larger model for Urdu (1.6 GB)")
    p = add("authorize", cmd_authorize, "record the right to reuse a channel, a video or your own files")
    p.add_argument("kind", choices=list(rights.KINDS))
    p.add_argument("--holder", required=True, help="who owns the material")
    p.add_argument("--evidence", required=True, help="why you may use it, and where the proof is kept")
    p.add_argument("--channel", help="link to the channel or to any video of it, or its ID")
    p.add_argument("--video", help="link to the only video this covers, or its ID")
    p.add_argument("--credit", help="credit line added to every post")
    p.add_argument("--watch", action="store_true", help="process new videos of this channel automatically")
    add("authorizations", cmd_authorizations, "list authorizations")
    p = add("revoke", cmd_revoke, "withdraw an authorization")
    p.add_argument("id", type=int)
    p = add("add", cmd_add, "add a YouTube link or a local video file")
    p.add_argument("source")
    p.add_argument("--auth", type=int, required=True, help="authorization that covers it")
    p.add_argument("--title")
    p = add("status", cmd_status, "show sources, jobs and posts")
    p.add_argument("--all", action="store_true", help="also show failures that were dismissed")
    for name in ("analyse", "analyze"):
        p = add(name, cmd_analyse, "look for moments again, using the saved transcript")
        p.add_argument("source", type=int)
    p = add("dismiss", cmd_dismiss, "hide failed jobs you have seen; they stay in the history")
    p.add_argument("job", type=int, nargs="?")
    p.add_argument("--all", action="store_true", help="every failure, except posts that need your decision")
    add("clips", cmd_clips, "list clips")
    p = add("approve", cmd_approve, "approve one clip for one platform")
    p.add_argument("clip", type=int)
    p.add_argument("platform", choices=service.PLATFORMS)
    p.add_argument("--privacy", choices=["private", "unlisted", "public"], help="YouTube only")
    p.add_argument("--at", help="local time to post, for example 2027-01-31T18:30")
    p.add_argument("--planned", action="store_true", help="post at the next free time of your schedule")
    p.add_argument("--yes", action="store_true", help="do not ask for confirmation in live mode")
    p = add("accept", cmd_accept, "keep a clip marked 'Low score' after watching it")
    p.add_argument("clip", type=int)
    p = add("reject", cmd_reject, "discard a clip")
    p.add_argument("clip", type=int)
    p = add("cancel", cmd_cancel, "withdraw an approval before its upload starts")
    p.add_argument("post", type=int)
    p = add("resolve", cmd_resolve, "settle a post marked needs_review after checking the platform")
    p.add_argument("post", type=int)
    p.add_argument("outcome", choices=["online", "not-online"])
    p.add_argument("--url")
    p = add("retry", cmd_retry, "run a failed job again")
    p.add_argument("job", type=int)
    p = add("cleanup", cmd_cleanup, "show files that are no longer needed, and delete them with --yes")
    p.add_argument("--yes", action="store_true", help="really delete them")
    p = add("connect", cmd_connect, "connect YouTube, or check the Instagram credentials")
    p.add_argument("platform", choices=service.PLATFORMS)
    p.add_argument("--from-dashboard", action="store_true", help=argparse.SUPPRESS)
    p = add("mode", cmd_mode, "show or change the mode: rehearsal (dry_run) or real posting (live)")
    p.add_argument("mode", choices=["dry_run", "live"], nargs="?")
    p = add("schedule", cmd_schedule, "show or set the daily posting times for YouTube")
    p.add_argument("times", nargs="?", help='for example "12:30, 18:00"')
    p = add("watch", cmd_watch, "process every video in one folder that holds only your own content")
    p.add_argument("folder", nargs="?")
    p.add_argument("--holder", help="your name")
    p.add_argument("--stop", action="store_true")
    p = add("posted", cmd_posted, "record that you posted a clip by hand")
    p.add_argument("clip", type=int)
    p.add_argument("platform", choices=service.PLATFORMS)
    p.add_argument("--date", help="the day, for example 2027-01-31 (default: now)")
    p.add_argument("--url", help="link to the post")
    p = add("worker", cmd_worker, "process jobs until stopped")
    p.add_argument("--once", action="store_true", help="stop when no job is ready")
    for name, function, text in (
        ("dashboard", cmd_dashboard, "open the dashboard"),
        ("start", cmd_start, "run the worker and the dashboard together"),
    ):
        p = add(name, function, text)
        p.add_argument("--port", type=int, default=8501)
        p.add_argument("--no-browser", action="store_true", help="do not open the browser")
    return parser


def main(argv: list[str] | None = None) -> int:
    harmless_messages()
    args = build_parser().parse_args(argv)
    try:
        settings = load_settings(args.config)
        settings.ensure_dirs()
        setup_logging(settings.logs_dir, args.verbose)
        return args.function(args, Database(settings.db_path), settings)
    except ClipAgentError as exc:
        what, todo = explain(str(exc))
        print(f"Error: {what}" + (f"\nWhat to do: {todo}" if todo else ""), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
