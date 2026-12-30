"""Streamlit dashboard. Start it with `clipagent dashboard` or `clipagent start`."""

from __future__ import annotations

import json
import tempfile
import time
from datetime import datetime
from pathlib import Path

import streamlit as st

from clipagent import ingest, rights
from clipagent.config import load_settings
from clipagent.db import Database
from clipagent.errors import ClipAgentError
from clipagent.jobs import JobQueue
from clipagent.logs import setup_logging
from clipagent.publish import service

st.set_page_config(page_title="Clip agent", page_icon="🎬", layout="wide")


@st.cache_resource
def _logging(folder: str) -> None:
    setup_logging(Path(folder))


try:
    settings = load_settings()
except ClipAgentError as error:
    st.error(f"The settings file has a problem: {error}")
    st.stop()
settings.ensure_dirs()
_logging(str(settings.logs_dir))
db = Database(settings.db_path)
MODE = settings.publishing.mode
NAMES = {"youtube": "YouTube", "instagram": "Instagram"}


def act(function, *args, success: str, **kwargs) -> None:
    """Run an action, remember its message, and reload the page with fresh data."""
    try:
        function(*args, **kwargs)
    except ClipAgentError as exc:
        st.session_state["flash"] = ("error", str(exc))
    else:
        st.session_state["flash"] = ("success", success)
        st.session_state["form_round"] = st.session_state.get("form_round", 0) + 1  # empties the forms
    st.rerun()


def when(timestamp: float | None) -> str:
    return datetime.fromtimestamp(timestamp).strftime("%d %b %Y, %H:%M") if timestamp else ""


def table(rows, times: tuple[str, ...] = ()) -> None:
    st.dataframe(
        [{k: when(r[k]) if k in times else r[k] for k in r.keys()} for r in rows], hide_index=True, width="stretch"
    )


def sidebar() -> None:
    st.sidebar.title("Clip agent")
    alive = db.one("SELECT COUNT(*) AS n FROM workers WHERE seen_at > ?", time.time() - 90)["n"]
    if alive:
        st.sidebar.success("Worker is running")
    else:
        st.sidebar.warning("Worker is stopped. Run `clipagent start` to process videos.")
    text = {
        "off": "Publishing is off.",
        "dry_run": "Dry run: approvals are rehearsed, nothing is posted.",
        "live": "LIVE: approved clips are really posted.",
    }[MODE]
    (st.sidebar.error if MODE == "live" else st.sidebar.info)(text)
    for platform in service.PLATFORMS:
        missing = service.make_publisher(platform, settings).missing()
        st.sidebar.caption(f"{NAMES[platform]}: {'not connected' if missing else 'connected'}")
    if st.sidebar.button("Refresh", width="stretch"):
        st.rerun()


def overview() -> None:
    def count(sql: str) -> int:
        return db.one(f"SELECT COUNT(*) AS n FROM {sql}")["n"]

    columns = st.columns(5)
    for column, (label, sql) in zip(
        columns,
        (
            ("Sources", "sources"),
            (
                "Clips to review",
                "clips c WHERE status='rendered' AND NOT EXISTS"
                " (SELECT 1 FROM publications WHERE clip_id=c.id)",
            ),
            ("Jobs waiting", "jobs WHERE status IN ('queued','running')"),
            ("Jobs failed", "jobs WHERE status='failed'"),
            ("Published", "publications WHERE status='published'"),
        ),
        strict=True,
    ):
        column.metric(label, count(sql))
    uncertain = count("publications WHERE status='needs_review'")
    if uncertain:
        st.error(f"{uncertain} posts need your decision. See Publishing.")
    st.subheader("Sources")
    rows = db.all(
        "SELECT s.id, s.title, s.kind, s.status, t.backend AS transcript, s.error, s.created_at AS added"
        " FROM sources s LEFT JOIN transcripts t ON t.source_id=s.id ORDER BY s.id DESC LIMIT 50"
    )
    if rows:
        table(rows, ("added",))
    else:
        st.info("No videos yet. Record an authorization and add a video under Add videos.")
    mix = db.all(
        "SELECT category, COUNT(*) AS clips FROM clips WHERE status='rendered' GROUP BY category"
        " ORDER BY clips DESC"
    )
    if mix:
        st.subheader("Category mix")
        st.bar_chart({r["category"]: r["clips"] for r in mix}, horizontal=True, height=60 + 40 * len(mix))


def _authorization_form() -> None:
    kind = st.selectbox("What gives you the right to use it?", list(rights.KINDS), format_func=rights.KINDS.get)
    n = st.session_state.get("form_round", 0)  # input survives a mistake and is cleared after a success
    with st.form(f"authorize{n}"):
        holder = st.text_input("Rights holder", key=f"holder{n}")
        evidence = st.text_area(
            "Evidence", placeholder="For example: signed release of 3 May 2026, kept in Drive", key=f"evidence{n}"
        )
        channel = video = ""
        watch = False
        if kind in ("own_channel", "permission", "creative_commons"):
            channel = st.text_input("Channel ID", placeholder="UC...", key=f"channel{n}")
        if kind in ("permission", "creative_commons", "public_domain"):
            video = st.text_input("Video ID", help="Limits the authorization to one video", key=f"video{n}")
        if kind in ("own_channel", "permission", "creative_commons"):
            watch = st.checkbox("Process new videos of this channel automatically", key=f"watch{n}")
        credit = st.text_input("Credit line for every post (optional)", key=f"credit{n}")
        confirmed = st.checkbox("I confirm that this statement is true", key=f"confirm{n}")
        if st.form_submit_button("Save authorization"):
            if not confirmed:
                st.error("Please confirm the statement.")
            else:
                act(
                    rights.add_authorization,
                    db,
                    kind,
                    holder,
                    evidence,
                    channel_id=channel,
                    video_id=video,
                    attribution=credit,
                    watch=watch,
                    success="Authorization saved.",
                )


def _add_upload(upload, authorization: int, title: str) -> None:
    with tempfile.TemporaryDirectory(dir=settings.work_dir) as folder:
        path = Path(folder) / f"upload{Path(upload.name).suffix.lower()}"
        with open(path, "wb") as handle:
            while block := upload.read(1 << 20):
                handle.write(block)
        ingest.add_file(db, settings, path, authorization, title or Path(upload.name).stem)


def add_videos() -> None:
    active = db.all("SELECT * FROM authorizations WHERE revoked_at IS NULL ORDER BY id DESC")
    left, right = st.columns(2, gap="large")
    with left:
        st.subheader("1. Record your rights")
        _authorization_form()
    with right:
        st.subheader("2. Add a video")
        if not active:
            st.info("Every video needs an authorization. Save one first.")
            return
        names = {a["id"]: f"#{a['id']} {a['kind']}: {a['holder']}" for a in active}
        chosen = st.selectbox("Authorization", list(names), format_func=names.get)
        if next(a for a in active if a["id"] == chosen)["kind"] == "own_file":
            upload = st.file_uploader("Video file", type=["mp4", "mov", "mkv", "webm", "m4v", "avi"])
            title = st.text_input("Title")
            if st.button("Add file", disabled=upload is None):
                act(_add_upload, upload, chosen, title, success="File added to the queue.")
        else:
            url = st.text_input("YouTube link", key=f"url{st.session_state.get('form_round', 0)}")
            if st.button("Add video"):
                act(ingest.add_youtube, db, url, chosen, success="Video added to the queue.")
        st.subheader("Active authorizations")
        for a in active:
            row = st.columns([3, 1])
            row[0].write(
                f"**{names[a['id']]}** · {a['video_id'] or a['channel_id'] or 'local files'}"
                f"{' · watched' if a['watch'] else ''}"
            )
            if row[1].button("Revoke", key=f"revoke{a['id']}"):
                act(rights.revoke, db, a["id"], success="Authorization revoked.")


def _approval(clip) -> None:
    posts = {p["platform"]: p for p in db.all("SELECT * FROM publications WHERE clip_id=?", clip["id"])}
    for post in posts.values():
        st.caption(f"{NAMES[post['platform']]}: {post['status'].replace('_', ' ')}")
    platforms = [
        p
        for p in service.PLATFORMS
        if p not in posts or posts[p]["status"] in ("dry_run_ok", "failed", "cancelled")
    ]
    if MODE == "off" or not platforms:
        return
    key = clip["id"]
    cols = st.columns(2)
    platform = cols[0].selectbox("Platform", platforms, key=f"platform{key}", format_func=NAMES.get)
    if platform == "youtube":
        choices = ["private", "unlisted", "public"]
        privacy = cols[1].selectbox(
            "Privacy", choices, key=f"privacy{key}", index=choices.index(settings.publishing.youtube_privacy)
        )
    else:
        privacy = "public"
        cols[1].caption("Reels are always public.")
    at = None
    if st.checkbox("Post later", key=f"later{key}"):
        picked = st.datetime_input("When", key=f"when{key}")
        at = picked.timestamp() if picked else None
    ready = MODE != "live" or st.checkbox(
        f"Yes, really post this clip on {NAMES[platform]} ({privacy})", key=f"sure{key}{platform}{privacy}"
    )
    if st.button(
        "Approve" if MODE == "live" else "Approve (dry run)",
        key=f"approve{key}",
        type="primary",
        disabled=not ready,
    ):
        act(
            service.approve,
            db,
            settings,
            key,
            platform,
            privacy=privacy,
            scheduled_at=at,
            success=f"Clip {key} approved for {NAMES[platform]}.",
        )


def review() -> None:
    status = st.segmented_control(
        "Show",
        ["rendered", "failed", "duplicate", "rejected"],
        default="rendered",
        format_func=lambda s: "ready" if s == "rendered" else s,
    )
    clips = db.all(
        "SELECT c.*, s.title AS source_title, t.backend FROM clips c JOIN sources s ON s.id=c.source_id"
        " LEFT JOIN transcripts t ON t.source_id=s.id WHERE c.status=? ORDER BY c.id DESC LIMIT 30",
        status or "rendered",
    )
    if not clips:
        st.info("No clips here.")
    for clip in clips:
        with st.container(border=True):
            picture, texts, decision = st.columns([1.1, 2, 1.4], gap="medium")
            with picture:
                if clip["path"] and Path(clip["path"]).exists():
                    st.video(clip["path"])
                    st.caption(clip["path"])
                else:
                    st.caption("No video file")
            with texts, st.form(f"edit{clip['id']}", border=False):
                title = st.text_input("Title", clip["title"], max_chars=100)
                description = st.text_area("Description", clip["description"], height=140)
                hashtags = st.text_input("Hashtags", clip["hashtags"])
                if st.form_submit_button("Save texts"):
                    act(service.edit_clip, db, clip["id"], title, description, hashtags, success="Texts saved.")
            with decision:
                st.write(
                    f"**Clip {clip['id']}** · {clip['category']} · score {clip['score']:.2f}"
                    f" · {clip['end'] - clip['start']:.0f}s"
                )
                st.caption(f"{clip['source_title']} at {int(clip['start'] // 60)}:{int(clip['start'] % 60):02}")
                reasons = json.loads(clip["reasons"])
                if reasons:
                    st.caption("Picked for: " + ", ".join(reasons))
                if clip["backend"] == "pocketsphinx":
                    st.warning("Captions come from the basic offline recogniser. Check them for mistakes.")
                if clip["error"]:
                    st.error(clip["error"])
                if clip["duplicate_of"]:
                    st.caption(f"Repeats clip {clip['duplicate_of']}")
                if clip["status"] == "rendered":
                    _approval(clip)
                    if st.button("Reject", key=f"reject{clip['id']}"):
                        act(service.reject, db, clip["id"], success=f"Clip {clip['id']} rejected.")


def publishing() -> None:
    posts = db.all(
        "SELECT p.*, c.title FROM publications p JOIN clips c ON c.id=p.clip_id ORDER BY p.id DESC LIMIT 100"
    )
    if not posts:
        st.info("No approvals yet. Approve clips under Review.")
        return
    for post in posts:
        if post["status"] == "needs_review":
            with st.container(border=True):
                st.error(f"Is **{post['title']}** already on {NAMES[post['platform']]}? {post['error'] or ''}")
                yes, no = st.columns(2)
                if yes.button("Yes, it is online", key=f"online{post['id']}"):
                    act(service.resolve, db, post["id"], True, success="Marked as published.")
                if no.button("No, it is not there", key=f"offline{post['id']}"):
                    act(service.resolve, db, post["id"], False, success="You can approve the clip again.")
        elif post["status"] == "approved":
            line, button = st.columns([3, 1])
            line.write(
                f"Waiting: **{post['title']}** on {NAMES[post['platform']]} ({post['mode']})"
                f"{', ' + when(post['scheduled_at']) if post['scheduled_at'] else ''}"
            )
            if button.button("Cancel", key=f"cancel{post['id']}"):
                act(service.cancel, db, post["id"], success="Approval withdrawn.")
    table(
        db.all(
            "SELECT p.id, c.title, p.platform, p.mode, p.status, p.privacy, p.published_at AS published,"
            " p.remote_url AS link, p.error FROM publications p JOIN clips c ON c.id=p.clip_id"
            " ORDER BY p.id DESC LIMIT 100"
        ),
        ("published",),
    )


def jobs() -> None:
    for job in db.all("SELECT * FROM jobs WHERE status='failed' ORDER BY id DESC LIMIT 20"):
        line, button = st.columns([3, 1])
        line.write(f"**{job['kind']} {job['target_id']}** failed: {job['error']}")
        if job["kind"] != "publish" and button.button("Retry", key=f"retry{job['id']}"):
            act(JobQueue(db).retry, job["id"], success="Job queued again.")
    st.subheader("Queue")
    table(
        db.all(
            "SELECT id, kind, target_id AS target, status, attempts, run_after AS due, error FROM jobs"
            " ORDER BY status IN ('running','queued') DESC, id DESC LIMIT 100"
        ),
        ("due",),
    )
    st.subheader("Activity")
    table(db.all("SELECT ts AS time, level, subject, message FROM events ORDER BY id DESC LIMIT 200"), ("time",))
    log_file = settings.logs_dir / "clipagent.log"
    if log_file.exists():
        with st.expander("Log file"):
            st.code(
                "\n".join(log_file.read_text(encoding="utf-8", errors="replace").splitlines()[-200:]),
                language=None,
            )


sidebar()
# The container is always there: if it came and went, the tabs below would be rebuilt and jump to the first.
notice = st.container()
if "flash" in st.session_state:
    level, message = st.session_state.pop("flash")
    getattr(notice, level)(message)
for tab, page in zip(
    st.tabs(["Overview", "Add videos", "Review", "Publishing", "Jobs and logs"]),
    (overview, add_videos, review, publishing, jobs),
    strict=True,
):
    with tab:
        page()
