"""Streamlit dashboard. Start it with `clipagent dashboard` or `clipagent start`."""

from __future__ import annotations

import json
import logging
import re
import shutil
import tempfile
import time
from datetime import datetime
from pathlib import Path

import streamlit as st

from clipagent import captions, cleanup, desktop, facts, ingest, rights, watch
from clipagent.config import load_settings
from clipagent.db import Database
from clipagent.errors import ClipAgentError
from clipagent.explain import explain, explain_search
from clipagent.jobs import DISMISSABLE, OPEN_FAILURES, JobQueue
from clipagent.logs import setup_logging
from clipagent.pipeline import Pipeline
from clipagent.publish import schedule, service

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
MODE = service.current_mode(db, settings)
PAGE_SIZE = 8
INSTAGRAM_CONNECTED = service.make_publisher("instagram", settings).missing() is None
VIDEO_TYPES = ["mp4", "mov", "mkv", "webm", "m4v", "avi"]
PRIVACY = {
    "private": "Private: only you",
    "unlisted": "Unlisted: everyone with the link",
    "public": "Public: everyone",
}
NAMES = {"youtube": "YouTube", "instagram": "Instagram"}


WORKING = {
    "ingesting": "fetching the video",
    "transcribing": "listening to the speech. This is the longest step",
    "analyzing": "looking for good moments",
}
STATES = {
    "approved": "approved, waiting to be posted",
    "uploading": "being posted now",
    "dry_run_ok": "rehearsal finished, nothing was posted",
    "published": "published",
    "failed": "failed",
    "needs_review": "needs your decision (see Publishing)",
    "cancelled": "cancelled",
}


def act(function, *args, success: str, **kwargs) -> None:
    """Run an action, remember its message, and reload the page with fresh data."""
    try:
        function(*args, **kwargs)
    except ClipAgentError as exc:
        st.session_state["flash"] = ("error", problem(str(exc)))
    except Exception as exc:  # never show a person a stack trace
        logging.getLogger("clipagent.dashboard").exception("Action failed")
        st.session_state["flash"] = ("error", problem(f"{type(exc).__name__}: {exc}"))
    else:
        st.session_state["flash"] = ("success", success)
        st.session_state["week_round"] = st.session_state.get("week_round", 0) + 1  # empties the forms
    st.rerun()


def plain(text: str | None) -> str:
    """Titles come from other people. Without this, one could show links or load pictures from elsewhere."""
    return re.sub(r"([\\`*_{}\[\]()#!|<>$~:])", r"\\\1", text or "")


def problem(message: str | None) -> str:
    what, todo = explain(message)
    return f"{what} **What to do:** {todo}" if todo else what


def show_problem(message: str | None) -> None:
    """Plain words first; the technical text for whoever helps."""
    st.error(problem(message))
    if message and explain(message)[0] != message.strip():
        with st.expander("Technical details"):
            st.code(message, language=None, wrap_lines=True)


def banner() -> None:
    """Visible on every page: is anything really posted?"""
    if MODE == "live":
        st.error("**LIVE MODE.** Clips you approve are really posted on your YouTube channel.", icon="🔴")
    elif MODE == "off":
        st.info("**PUBLISHING IS OFF.** You can only make and review clips.", icon="⚪")
    else:
        st.warning("**DRY RUN.** Nothing is posted. Approving a clip only rehearses the post.", icon="🧪")


def when(timestamp: float | None) -> str:
    return datetime.fromtimestamp(timestamp).strftime("%d %b %Y, %H:%M") if timestamp else ""


def table(rows, times: tuple[str, ...] = ()) -> None:
    st.dataframe(
        [{k: when(r[k]) if k in times else r[k] for k in r.keys()} for r in rows], hide_index=True, width="stretch"
    )


def _mode_switch() -> None:
    if MODE == "off":
        st.caption("Publishing is off in config.toml.")
        return
    if MODE == "live":
        waiting = db.one("SELECT COUNT(*) AS n FROM publications WHERE status='approved' AND mode='live'")["n"]
        if waiting:
            st.caption(f"{waiting} approved clips wait to be posted. In DRY RUN they are not posted and must be"
                       " approved again.")  # fmt: skip
        if st.button("Switch to DRY RUN", width="stretch"):
            act(service.switch_mode, db, settings, "dry_run", success="DRY RUN: nothing is posted any more.")
        return
    with st.expander("Switch to LIVE"):
        st.write(
            "In LIVE mode, each clip you approve is **really posted**. Clips you approved in DRY RUN are not"
            " posted; they need a new approval."
        )
        sure = st.checkbox("Yes, I want to post for real", key="live_sure")
        if st.button("Switch to LIVE now", type="primary", disabled=not sure):
            st.session_state.pop("live_sure", None)
            act(
                service.switch_mode,
                db,
                settings,
                "live",
                confirmed=True,
                success="LIVE: approved clips are posted.",
            )


def _youtube_connection() -> None:
    publisher = service.make_publisher("youtube", settings)
    saved = db.preference(service.YOUTUBE_STATE) or {}
    state = saved.get("state")
    if state == "connecting" and time.time() - saved["at"] < 330:
        st.info("Finish the connection on Google's page in your browser, then press Refresh.")
        return
    if misnamed := publisher.misnamed_client():
        st.warning(f"The file **{plain(misnamed.name)}** looks like your YouTube file, but has the wrong name.")
        if st.button("Fix the file name", width="stretch"):
            act(publisher.adopt_client, misnamed, success="Renamed. Now press Connect YouTube.")
        return
    if state == "failed":
        st.error(problem(saved["message"]))
    if publisher.missing() or not publisher.token_path.exists():
        st.caption("YouTube: not connected")
        if publisher.client_path.exists():
            _connect_button("Connect YouTube")
    elif state == "expired":
        st.error("**The YouTube connection has ended.** Nothing can be posted until you renew it.")
        _connect_button("Reconnect YouTube", primary=True)
    else:
        with st.expander("YouTube: connected"):
            made = publisher.token_path.stat().st_mtime
            st.caption(f"Since {when(made)}. Google ends the connection of a test app after 7 days.")
            if state == "unknown":
                st.caption("It could not be checked: no internet.")
            _connect_button("Reconnect YouTube")


def _connect_button(label: str, primary: bool = False) -> None:
    if st.button(label, width="stretch", type="primary" if primary else "secondary"):

        def connect() -> None:
            service.remember_connection(db, "connecting")
            desktop.connect_youtube()

        act(connect, success="Google's page opens in your browser. Choose your channel there and allow uploading.")


def sidebar() -> None:
    st.sidebar.title("Clip agent")
    alive = db.one("SELECT COUNT(*) AS n FROM workers WHERE seen_at > ?", time.time() - 90)["n"]
    if alive:
        st.sidebar.success("Worker is running")
    else:
        st.sidebar.warning("Worker is stopped: videos are not processed. Use the start script.")
    with st.sidebar:
        _mode_switch()
        _youtube_connection()
        st.caption("Instagram: " + ("connected" if INSTAGRAM_CONNECTED else "you post by hand (see Review)"))
    if st.sidebar.button("Refresh", width="stretch"):
        st.rerun()


def _name(source) -> str:
    return plain(source["title"]) or f"Video {source['id']} ({plain(source['url']) or 'file'})"


def _failed_videos() -> None:
    """Videos that failed and whose failure nobody has dismissed."""
    for source in db.all(
        "SELECT s.*, (SELECT j.id FROM jobs j WHERE j.target_id=s.id"
        " AND j.kind IN ('ingest','transcribe','analyze') AND j.status='failed' ORDER BY j.id DESC) AS job,"
        " (SELECT j.dismissed_at FROM jobs j WHERE j.target_id=s.id AND j.kind IN"
        " ('ingest','transcribe','analyze') AND j.status='failed' ORDER BY j.id DESC) AS dismissed_at"
        " FROM sources s WHERE s.status='failed' ORDER BY s.id DESC LIMIT 50"
    ):
        if source["dismissed_at"]:
            continue
        with st.container(border=True):
            text, button = st.columns([5, 1])
            with text:
                st.write(f"**{_name(source)}** could not be processed.")
                show_problem(source["error"])
            if source["job"] and button.button("Dismiss", key=f"dismiss_source{source['id']}"):
                act(JobQueue(db).dismiss, source["job"], success="Hidden here. It stays in the history.")
            if source["kind"] == "youtube" and not source["path"]:
                _file_instead(source)


def _file_instead(source) -> None:
    key = source["id"]
    with st.expander("Add the file"):
        upload = st.file_uploader("The same video as a file", type=VIDEO_TYPES, key=f"instead{key}")
        same = st.checkbox(
            f"This file is the video {source['url']}, and permission #{source['authorization_id']} covers it",
            key=f"same{key}",
        )
        if st.button("Use this file", key=f"use{key}", disabled=not (upload and same)):
            act(
                _with_upload,
                upload,
                lambda path: ingest.attach_file(db, settings, key, path),
                success="File added. The video is being processed.",
            )


def _videos_without_moments() -> None:
    for source in db.all("SELECT * FROM sources WHERE status='no_highlights' ORDER BY id DESC LIMIT 20"):
        summary = json.loads(source["analysis"]) if source["analysis"] else None
        what, todo = explain_search(summary)
        with st.container(border=True):
            st.warning(f"**{_name(source)}** has no clips. {what}" + (f" **What to do:** {todo}" if todo else ""))
            if summary and summary["best"]:
                _best_moments(summary)
            if st.button("Analyse again", key=f"again{source['id']}"):
                act(
                    Pipeline(db, settings).analyse_again,
                    source["id"],
                    success="The video is being analysed again.",
                )


def _best_moments(summary: dict) -> None:
    st.dataframe(
        [
            {
                "from": f"{int(b['start'] // 60)}:{int(b['start'] % 60):02}",
                "seconds": round(b["end"] - b["start"]),
                "score": f"{b['score']:.2f}",
                "needed": f"{summary['min_score']:.2f}",
                "what lowered it": ", ".join(b["weak"]) or "nothing in particular",
            }
            for b in summary["best"]
        ],
        hide_index=True,
        width="stretch",
    )


def _analyse_again() -> None:
    """For videos that have clips: a newer version, or other settings, may find more."""
    rows = db.all(
        "SELECT * FROM sources s WHERE status IN ('ready','no_highlights') AND path IS NOT NULL"
        " AND EXISTS (SELECT 1 FROM transcripts WHERE source_id=s.id) ORDER BY id DESC LIMIT 200"
    )
    if not rows:
        return
    with st.expander("Look for more moments in a video"):
        st.caption("Uses the saved transcript, so it is quick. Clips you have are kept and never made twice.")
        names = {r["id"]: f"{r['id']}: {r['title']}" for r in rows}
        chosen = st.selectbox("Video", list(names), format_func=names.get)
        analysis = next(r["analysis"] for r in rows if r["id"] == chosen)
        if analysis:
            st.write(f"Last time: {explain_search(json.loads(analysis))[0]}")
            _best_moments(json.loads(analysis))
        if st.button("Analyse this video again"):
            act(Pipeline(db, settings).analyse_again, chosen, success="The video is being analysed again.")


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
            ("Jobs failed", f"jobs WHERE {OPEN_FAILURES}"),
            ("Published", "publications WHERE status='published'"),
        ),
        strict=True,
    ):
        column.metric(label, count(sql))
    uncertain = count("publications WHERE status='needs_review'")
    if uncertain:
        st.error(f"{uncertain} posts need your decision. See Publishing.")
    _failed_videos()
    _videos_without_moments()
    st.subheader("Sources")
    rows = db.all(
        "SELECT s.id, s.title, s.kind, s.status, t.backend AS transcript, s.error, s.created_at AS added"
        " FROM sources s LEFT JOIN transcripts t ON t.source_id=s.id ORDER BY s.id DESC LIMIT 50"
    )
    for row in rows[:5]:
        if row["status"] in WORKING:
            st.info(f"**{plain(row['title'])}**: {WORKING[row['status']]}{_progress(row['id'])}")
    if rows:
        table(rows, ("added",))
        _analyse_again()
    else:
        st.info("No videos yet. Record an authorization and add a video under Add videos.")
    mix = db.all(
        "SELECT category, COUNT(*) AS clips FROM clips WHERE status='rendered' GROUP BY category"
        " ORDER BY clips DESC"
    )
    if mix:
        st.subheader("Category mix")
        st.bar_chart({r["category"]: r["clips"] for r in mix}, horizontal=True, height=60 + 40 * len(mix))


def _find_link(text: str) -> None:
    st.session_state["link"] = None
    st.session_state["link"] = ingest.look_up(text)


def _pasted_link(kind: str) -> tuple[bool, ingest.Link | None, bool]:
    """Ask for a normal link. Returns whether to go on, what it points to, and whether only that video is meant."""
    text = st.text_input(
        "Link to the channel, or to any video of it" if kind != "public_domain" else "Link to the video",
        placeholder="https://www.youtube.com/...",
        key="rights_link",
    )
    if st.button("Find the channel", disabled=not text.strip()):
        with st.spinner("Asking YouTube for the name..."):
            act(_find_link, text, success="Please check what was found.")
    link = st.session_state.get("link")
    if not link:
        st.caption("Paste the link and press the button. You see the name before anything is saved.")
        return False, None, False
    with st.container(border=True):
        st.write(f"Channel: **{plain(link.channel_name) or 'name unknown'}**")
        if link.video_id:
            st.write(f"Video: **{plain(link.video_title) or link.video_id}**")
        st.caption(link.note or f"Channel ID: {link.channel_id}")
    if kind == "own_channel" and not link.channel_id:
        st.error("The channel could not be identified. Paste the link to the channel itself.")
        return False, link, False
    if kind == "public_domain" and not link.video_id:
        st.error("Public domain is recorded for one video at a time. Paste the link to the video.")
        return False, link, False
    if kind in ("own_channel", "public_domain") or not link.video_id:
        return True, link, kind == "public_domain"
    if not link.channel_id:
        return True, link, True
    only = st.radio(
        "What does the permission cover?",
        [True, False],
        format_func=lambda one: (
            "Only this video" if one else f"All videos of {link.channel_name or 'the channel'}"
        ),
    )
    return True, link, only


def _authorization_form() -> None:
    kind = st.selectbox("What gives you the right to use it?", list(rights.KINDS), format_func=rights.KINDS.get)
    link, only = None, False
    if kind != "own_file":
        found, link, only = _pasted_link(kind)
        if not found:
            return
    n = st.session_state.get("form_round", 0)  # input survives a mistake and is cleared after a success
    with st.form(f"authorize{n}"):
        holder = st.text_input("Rights holder", key=f"holder{n}")
        evidence = st.text_area(
            "Evidence", placeholder="For example: signed release of 3 May 2026, kept in Drive", key=f"evidence{n}"
        )
        watch = False
        if link and not only:
            watch = st.checkbox("Process new videos of this channel automatically", key=f"watch{n}")
        credit = st.text_input("Credit line for every post (optional)", key=f"credit{n}")
        what = "my own files"
        if link:
            name = plain(link.channel_name or link.channel_id)
            what = f"the video “{plain(link.video_title or link.video_id)}”" if only else f"the videos of “{name}”"
        confirmed = st.checkbox(f"I confirm that I have the right to use {what}", key=f"confirm{n}")
        if st.form_submit_button("Save authorization"):
            if not confirmed:
                st.error("Please confirm the statement. A link alone does not give you the right to use a video.")
            else:
                act(
                    _save_authorization,
                    kind,
                    holder,
                    evidence,
                    channel_id=link.channel_id if link and not only else "",
                    video_id=link.video_id if link and only else "",
                    channel_name=link.channel_name if link else "",
                    attribution=credit,
                    watch=watch,
                    success="Authorization saved.",
                )


def _save_authorization(kind: str, holder: str, evidence: str, **details) -> None:
    rights.add_authorization(db, kind, holder, evidence, **details)
    st.session_state.pop("link", None)


def _with_upload(upload, use) -> None:
    with tempfile.TemporaryDirectory(dir=settings.work_dir) as folder:
        path = Path(folder) / f"upload{Path(upload.name).suffix.lower()}"
        with open(path, "wb") as handle:
            while block := upload.read(1 << 20):
                handle.write(block)
        use(path)


def _watch_folder() -> None:
    st.subheader("Watch folder")
    chosen = watch.current(db)
    if chosen:
        folder = Path(chosen["path"])
        st.write(f"Videos you put in **{plain(chosen['path'])}** are processed by themselves.")
        if not folder.is_dir():
            st.warning("The folder cannot be found right now. Is the drive connected?")
        files = db.all("SELECT * FROM watched_files ORDER BY seen_at DESC LIMIT 20")
        words = {
            "new": "being copied",
            "queued": "waiting",
            "added": "added",
            "known": "was added before",
            "gone": "taken away",
            "skipped": "not watched any more",
            "problem": "problem",
        }
        if files:
            st.dataframe(
                [
                    {
                        "file": Path(f["path"]).name,
                        "state": words.get(f["state"], f["state"]),
                        "note": explain(f["message"])[0] if f["message"] else "",
                    }
                    for f in files
                ],
                hide_index=True,
                width="stretch",
            )
        if st.button("Stop watching"):
            act(watch.stop, db, success="The folder is not watched any more. Its videos and clips stay.")
        return
    with st.expander("Set up a watch folder"):
        st.write("Put videos in one folder, and the agent makes clips from them. You still approve each clip.")
        folder = st.text_input("Folder (it is made if it does not exist)", str(Path.home() / "Videos" / "To clip"))
        holder = st.text_input("Your name", key="watch_holder")
        sure = st.checkbox("Everything I will ever put in this folder is **my own** content", key="watch_sure")
        if st.button("Start watching", disabled=not sure):
            act(
                watch.begin,
                db,
                settings,
                folder,
                holder,
                confirmed=sure,
                success="The folder is watched. New videos appear within a minute.",
            )


def add_videos() -> None:
    _add_forms()
    _watch_folder()


def _add_forms() -> None:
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
        names = {
            a["id"]: f"#{a['id']} {rights.KINDS[a['kind']]}: {a['channel_name'] or a['holder']}"
            + (" (one video)" if a["video_id"] else "")
            for a in active
        }
        chosen = st.selectbox("Authorization", list(names), format_func=names.get)
        if next(a for a in active if a["id"] == chosen)["kind"] == "own_file":
            upload = st.file_uploader("Video file", type=VIDEO_TYPES)
            title = st.text_input("Title")
            if st.button("Add file", disabled=upload is None):
                name = title or Path(upload.name).stem
                act(
                    _with_upload,
                    upload,
                    lambda path: ingest.add_file(db, settings, path, chosen, name),
                    success="File added to the queue.",
                )
        else:
            url = st.text_input("YouTube link", key=f"url{st.session_state.get('form_round', 0)}")
            if st.button("Add video"):
                act(ingest.add_youtube, db, url, chosen, success="Video added to the queue.")
        st.subheader("Active authorizations")
        for a in active:
            row = st.columns([3, 1])
            row[0].write(
                f"**{plain(names[a['id']])}** · {a['video_id'] or a['channel_id'] or 'local files'}"
                f"{' · watched' if a['watch'] else ''}"
            )
            if row[1].button("Revoke", key=f"revoke{a['id']}"):
                act(rights.revoke, db, a["id"], success="Authorization revoked.")


def _copy_button(text: str, key: str) -> None:
    """Copies in the browser. The text stands below, too, for the case that the browser does not allow it."""
    data = json.dumps(text).replace("<", "\\u003c")  # cannot end the script early
    page = f"""<button id="b" style="font:14px sans-serif;padding:.45rem .8rem;border:1px solid #bbb;
      border-radius:.5rem;background:#fff;color:#222;cursor:pointer;width:100%">Copy caption</button><script>
      const text = {data}, b = document.getElementById("b");
      b.onclick = async () => {{
        let ok = true;
        try {{ await navigator.clipboard.writeText(text); }} catch (e) {{
          const t = document.createElement("textarea");
          t.value = text; document.body.append(t); t.select();
          ok = document.execCommand("copy"); t.remove();
        }}
        b.textContent = ok ? "Copied" : "Please copy the text below";
        setTimeout(() => b.textContent = "Copy caption", 2500);
      }};</script>"""
    if hasattr(st, "iframe"):
        st.iframe(page, height=50)
    else:
        from streamlit.components.v1 import html

        html(page, height=50)
    with st.expander("Show the caption"):
        st.code(text, language=None, wrap_lines=True)


def _by_hand(clip, post, place: str = "review") -> None:
    """Instagram without a connection: everything that is needed to post from the phone or the website."""
    key = f"{place}{clip['id']}"
    if post and post["status"] in ("uploading", "needs_review"):
        return
    if post and post["status"] == "published":
        if post["by_hand"]:
            link = f" · {post['remote_url']}" if post["remote_url"] else ""
            st.caption(f"By hand on {when(post['published_at'])}{link}")
            if st.button("Undo: it was not posted", key=f"undo{key}"):
                act(service.undo_by_hand, db, post["id"], success="The record was removed.")
        return
    st.markdown("**Post on Instagram by hand**")
    if st.button("Open clip folder", key=f"folder{key}", width="stretch"):
        act(desktop.show_in_folder, Path(clip["path"]), success="The folder opens in another window.")
    try:
        ready = service.build_post(db, clip, "instagram", "public")
        _copy_button(service.make_publisher("instagram", settings).caption(ready), f"copy{key}")
    except ClipAgentError as exc:
        show_problem(str(exc))
        return
    with st.expander("Mark as posted by hand"):
        day = st.date_input("Date", key=f"hand_day{key}", max_value="today", format="DD/MM/YYYY")
        link = st.text_input("Link to the post (optional)", key=f"hand_link{key}")
        if st.button("Save", key=f"hand_save{key}"):
            today = day == datetime.now().date()
            at = time.time() if today else datetime.combine(day, datetime.min.time()).timestamp() + 12 * 3600
            act(
                service.posted_by_hand,
                db,
                clip["id"],
                "instagram",
                at,
                link,
                success=f"Recorded. Clip {clip['id']} counts as posted on Instagram and is not offered again.",
            )


def _when(key: str, platform: str = "youtube", planned_first: bool = False) -> float | None:
    """When to post: at once, at the next free time of the plan, or at a chosen time."""
    names = {
        "now": "As soon as possible",
        "plan": f"In my schedule (next free: {when(service.next_planned(db, settings, platform))})",
        "pick": "At a time I choose",
    }
    order = ["plan", "now"] if planned_first else list(names)
    choice = st.radio("When?", order, format_func=names.get, key=f"when{key}")
    if choice == "plan":
        return service.next_planned(db, settings, platform)
    if choice == "pick":
        picked = st.datetime_input("Date and time", key=f"at{key}")
        return picked.timestamp() if picked else None
    return None


def _approval(clip) -> None:
    posts = {p["platform"]: p for p in db.all("SELECT * FROM publications WHERE clip_id=?", clip["id"])}
    for post in posts.values():
        st.caption(f"{NAMES[post['platform']]}: {STATES.get(post['status'], post['status'])}")
        if post["status"] == "failed":
            show_problem(post["error"])
    if not INSTAGRAM_CONNECTED:
        _by_hand(clip, posts.get("instagram"))
    platforms = [
        p
        for p in service.PLATFORMS
        if (p == "youtube" or INSTAGRAM_CONNECTED)
        and (p not in posts or posts[p]["status"] in ("dry_run_ok", "failed", "cancelled"))
    ]
    if MODE == "off" or not platforms:
        return
    key = clip["id"]
    st.markdown("**Post with this program**")
    platform = platforms[0]
    if len(platforms) > 1:
        platform = st.selectbox("Platform", platforms, key=f"platform{key}", format_func=NAMES.get)
    privacy = "public"
    if platform == "youtube":
        privacy = st.radio(
            "Who can see it on YouTube?", list(PRIVACY), key=f"privacy{key}", format_func=PRIVACY.get, index=0
        )
    else:
        st.caption("Reels are always public.")
    at = _when(f"{key}", platform)
    ready = True
    if privacy == "public":
        # Its key changes with every choice, so an old tick never counts for a new decision.
        ready = st.checkbox(
            f"I understand: **everyone** can see this clip on {NAMES[platform]}",
            key=f"public{key}{platform}{MODE}",
        )
    if MODE == "live":
        ready &= st.checkbox(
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


def _caption_words(clip) -> tuple[list, list]:
    """The words of the captions as recognised, and as they are shown in the video."""
    words = service.clip_captions(db, clip)
    if settings.render.urdu_script == "roman" and clip["captions"] is None:
        return words, captions.in_latin_letters(words)
    return words, words


def _to_check(clip) -> None:
    """Colours what a person should compare with the video."""
    words, shown = _caption_words(clip)
    marks = facts.to_check(words)
    if not any(marks):
        return
    st.caption(f"Please compare with the video: {facts.summary(marks)}")
    st.html(facts.as_html(shown, marks))


def _text_fields(clip, locked: bool = False, place: str = "review") -> tuple:
    """Input fields for all texts. Returns what stands in them, and the captions only if they were changed."""
    key = f"{place}{clip['id']}_{clip['revision']}"
    shown = captions.editable(_caption_words(clip)[1])
    title = st.text_input("Title", clip["title"], max_chars=100, disabled=locked, key=f"title{key}")
    description = st.text_area("Description", clip["description"], height=110, disabled=locked, key=f"desc{key}")
    hashtags = st.text_input("Hashtags", clip["hashtags"], disabled=locked, key=f"tags{key}")
    text = shown
    if clip["text"]:
        text = st.text_area(
            "Captions in the video",
            shown,
            height=140,
            disabled=locked,
            key=f"words{key}",
            help="Correct wrong words here. The timing is kept. Empty the box for a video without captions.",
        )
    return title, description, hashtags, text if text.split() != shown.split() else None


def _save_texts(clip, title: str, description: str, hashtags: str, text: str | None) -> bool:
    """Returns whether the video is being made again."""
    again = service.edit_clip(
        db, clip["id"], title, description, hashtags, title_in_video=settings.render.hook_title
    )
    if text is not None:
        again = service.edit_captions(db, settings, clip["id"], text) or again
    return again


def _texts(clip, locked: bool) -> None:
    with st.form(f"edit{clip['id']}_{clip['revision']}", border=False):
        fields = _text_fields(clip, locked)
        if st.form_submit_button("Save changes", disabled=locked):
            act(
                _save_texts,
                clip,
                *fields,
                success="Saved. If you changed the title or captions, the video is being made again.",
            )
    _to_check(clip)
    if locked and clip["status"] not in ("rejected", "duplicate"):
        st.caption("Approved clips are locked. Cancel the approval under Publishing to edit.")


def _clip_card(clip) -> None:
    with st.container(border=True):
        picture, texts, decision = st.columns([1.1, 2, 1.4], gap="medium")
        path = Path(clip["path"]) if clip["path"] else None
        with picture:
            if clip["status"] == "proposed":
                st.info("The video is being made. Press Refresh in a moment.")
            elif path and path.exists():
                st.video(str(path))
                st.caption(f"File: {path.name}")
            else:
                st.caption("No video file")
        locked = bool(
            db.one(
                "SELECT 1 FROM publications WHERE clip_id=? AND status IN"
                " ('approved','uploading','published','needs_review')",
                clip["id"],
            )
        )
        with texts:
            _texts(clip, locked or clip["status"] in ("rejected", "duplicate"))
        with decision:
            st.write(
                f"**Clip {clip['id']}** · {clip['category']} · score {clip['score']:.2f}"
                f" · {clip['end'] - clip['start']:.0f}s"
            )
            st.caption(f"{plain(clip['source_title'])} at {int(clip['start'] // 60)}:{int(clip['start'] % 60):02}")
            if clip["low_score"]:
                st.warning(
                    "**Low score.** For review only: nothing better was found in this video."
                    if clip["low_score"] == 1
                    else "**Low score**, accepted by you."
                )
            reasons = json.loads(clip["reasons"])
            if reasons:
                st.caption("Picked for: " + ", ".join(reasons))
            if clip["backend"] == "pocketsphinx":
                st.warning("Captions come from the basic offline recogniser. Check them for mistakes.")
            elif clip["language"] == "ur" and not clip["captions"]:
                st.warning("Urdu captions are made by a computer. Read them before you approve.")
            if clip["error"]:
                show_problem(clip["error"])
            if clip["duplicate_of"]:
                st.caption(f"Repeats clip {clip['duplicate_of']}")
            if clip["status"] == "rendered" and clip["low_score"] == 1:
                if st.button("Accept this clip", key=f"accept{clip['id']}", help="After that you can approve it"):
                    act(service.accept_low_score, db, clip["id"], success=f"Clip {clip['id']} accepted.")
            elif clip["status"] == "rendered":
                _approval(clip)
            if clip["status"] in ("rendered", "failed") and st.button("Reject", key=f"reject{clip['id']}"):
                act(service.reject, db, clip["id"], success=f"Clip {clip['id']} rejected.")


def review() -> None:
    labels = {
        "rendered": "Ready",
        "proposed": "Being made",
        "failed": "Failed",
        "duplicate": "Duplicates",
        "rejected": "Rejected",
    }
    counts = {r["status"]: r["n"] for r in db.all("SELECT status, COUNT(*) AS n FROM clips GROUP BY status")}
    status = (
        st.segmented_control(
            "Show",
            list(labels),
            default="rendered",
            format_func=lambda s: f"{labels[s]} ({counts.get(s, 0)})",
            key="review_status",
        )
        or "rendered"
    )
    pages = max(1, -(-counts.get(status, 0) // PAGE_SIZE))
    page = st.number_input(f"Page (of {pages})", 1, pages, key=f"page_{status}") if pages > 1 else 1
    clips = db.all(
        "SELECT c.*, s.title AS source_title, t.backend, t.language FROM clips c"
        " JOIN sources s ON s.id=c.source_id LEFT JOIN transcripts t ON t.source_id=s.id"
        " WHERE c.status=? ORDER BY c.id DESC LIMIT ? OFFSET ?",
        status,
        PAGE_SIZE,
        (page - 1) * PAGE_SIZE,
    )
    if not clips:
        st.info("No clips here.")
    for clip in clips:
        _clip_card(clip)


UNDECIDED = (
    "c.status='rendered' AND c.chosen_by_hand IS NULL AND NOT EXISTS (SELECT 1 FROM publications p WHERE"
    " p.clip_id=c.id AND (p.status IN ('approved','uploading','published','needs_review')"
    " OR (p.status='dry_run_ok' AND ?<>'live')))"
)
AT_ONCE = 10


def weekly() -> None:
    """Many clips on one page, one button at the end. Every tick is the approval of one clip for one platform."""
    total = db.one(f"SELECT COUNT(*) AS n FROM clips c WHERE {UNDECIDED}", MODE)["n"]
    st.write(f"**{total} clips wait for your decision.** Watch, correct, tick, and press the button at the end.")
    st.caption(
        "Nothing is ticked for you. Clips without a tick stay here for the next time."
        " For a second platform later, use the Review page."
    )
    clips = db.all(
        "SELECT c.*, s.title AS source_title, t.backend, t.language FROM clips c"
        f" JOIN sources s ON s.id=c.source_id LEFT JOIN transcripts t ON t.source_id=s.id WHERE {UNDECIDED}"
        " ORDER BY c.low_score=1, c.score DESC, c.id LIMIT ?",
        MODE,
        AT_ONCE,
    )
    if clips:
        _weekly_form(clips)
    _instagram_list()


def _weekly_form(clips) -> None:
    left, right = st.columns(2)
    with left:
        privacy = st.radio(
            "Who can see the YouTube clips?", list(PRIVACY), format_func=PRIVACY.get, key="week_privacy"
        )
    with right:
        planned = _when("week", planned_first=True) is not None
    decisions = {}
    # Confirmations count once. Ticks stay until they are carried out.
    round_ = st.session_state.get("week_round", 0)
    with st.form("weekly"):
        for clip in clips:
            with st.container(border=True):
                picture, texts, decision = st.columns([1.1, 2, 1.2], gap="medium")
                with picture:
                    path = Path(clip["path"])
                    if path.exists():
                        st.video(str(path))
                    else:
                        st.caption("The video file is missing")
                with texts:
                    fields = _text_fields(clip, place="week")
                    _to_check(clip)
                with decision:
                    st.write(f"**Clip {clip['id']}** · score {clip['score']:.2f}")
                    st.caption(plain(clip["source_title"]))
                    key = f"{clip['id']}_{clip['revision']}"  # a video that was made again needs new ticks
                    accepted = clip["low_score"] != 1 or st.checkbox(
                        "**Low score**: I watched it and accept it", key=f"week_low{key}"
                    )
                    youtube = MODE != "off" and st.checkbox("Approve for YouTube", key=f"week_yt{key}")
                    instagram = st.checkbox(
                        "Approve for Instagram",
                        help="It goes on the list below. You post it by hand.",
                        key=f"week_ig{key}",
                    )
                    rejected = st.checkbox("Reject", key=f"week_no{key}")
                decisions[clip["id"]] = (clip, fields, accepted, youtube, instagram, rejected)
        sure = True
        if privacy == "public":
            sure = st.checkbox(
                "I understand: **everyone** can see the clips I ticked for YouTube", key=f"week_all{round_}"
            )
        if MODE == "live":
            sure &= st.checkbox(
                f"Yes, really post the clips I ticked on YouTube ({privacy})", key=f"week_live{round_}"
            )
        if st.form_submit_button("Save my decisions", type="primary"):
            _decide(decisions, privacy, planned, sure)


def _decide(decisions: dict, privacy: str, planned: bool, sure: bool) -> None:
    """Carry out each decision by itself: a problem with one clip does not stop the others."""
    done, problems = [], []
    for number, (clip, fields, accepted, youtube, instagram, rejected) in decisions.items():
        try:
            if rejected:
                if youtube or instagram:
                    raise ClipAgentError("both approved and rejected. Nothing was done")
                service.reject(db, number)
                done.append(f"{number} rejected")
                continue
            changed = fields != (clip["title"], clip["description"], clip["hashtags"], None)
            if changed and _save_texts(clip, *fields):
                done.append(f"{number} saved. Its video is made again and comes back here for approval")
                continue
            if changed:
                done.append(f"{number} saved")
            if not (youtube or instagram):
                continue
            if not accepted:
                raise ClipAgentError("has a low score. Accept it with its own tick first")
            if youtube and not sure:
                raise ClipAgentError("not approved for YouTube: the confirmation at the end is missing")
            if clip["low_score"] == 1:
                service.accept_low_score(db, number)
            if youtube:
                at = service.next_planned(db, settings) if planned else None
                service.approve(db, settings, number, "youtube", privacy=privacy, scheduled_at=at)
                done.append(f"{number} approved for YouTube" + (f" on {when(at)}" if at else ""))
            if instagram:
                service.choose_by_hand(db, number)
                done.append(f"{number} is on your Instagram list")
        except ClipAgentError as exc:
            problems.append(f"Clip {number}: {problem(str(exc))}")
        except Exception as exc:  # never show a person a stack trace
            logging.getLogger("clipagent.dashboard").exception("Decision failed")
            problems.append(f"Clip {number}: {problem(f'{type(exc).__name__}: {exc}')}")
    text = "\n".join(f"- {line}" for line in [*problems, *(f"Clip {d}" for d in done)]) or "Nothing was ticked."
    st.session_state["flash"] = ("error" if problems else "success", text)
    st.session_state["form_round"] = st.session_state.get("form_round", 0) + 1
    st.rerun()


def _instagram_list() -> None:
    waiting = db.all(
        "SELECT * FROM clips c WHERE chosen_by_hand IS NOT NULL AND status='rendered' AND NOT EXISTS"
        " (SELECT 1 FROM publications WHERE clip_id=c.id AND platform='instagram' AND status='published')"
        " ORDER BY chosen_by_hand LIMIT 30"
    )
    if not waiting:
        return
    st.subheader(f"To post on Instagram by hand ({len(waiting)})")
    for clip in waiting:
        with st.expander(f"Clip {clip['id']}: {plain(clip['title'])}"):
            post = db.one("SELECT * FROM publications WHERE clip_id=? AND platform='instagram'", clip["id"])
            _by_hand(clip, post, "list")
            if st.button("Take off this list", key=f"unlist{clip['id']}"):
                act(service.choose_by_hand, db, clip["id"], False, success="Taken off the list.")


def _plan() -> None:
    with st.expander(f"Posting times for YouTube: {', '.join(schedule.times(db))}"):
        st.write(
            f"One clip is posted at each time, and never more than {settings.publishing.max_per_day} a day. If the"
            " computer was off, missed clips move to the next free times; they are not posted together."
        )
        text = st.text_input("Times", ", ".join(schedule.times(db)), key="plan_times")
        if st.button("Save times"):
            act(schedule.set_times, db, settings, text, success="Saved. It applies to approvals from now on.")


def publishing() -> None:
    _plan()
    posts = db.all(
        "SELECT p.*, c.title FROM publications p JOIN clips c ON c.id=p.clip_id ORDER BY p.id DESC LIMIT 100"
    )
    if not posts:
        st.info("No approvals yet. Approve clips under Review.")
        return
    for post in posts:
        if post["status"] == "needs_review":
            with st.container(border=True):
                st.error(
                    f"Is **{plain(post['title'])}** already on {NAMES[post['platform']]}? {post['error'] or ''}"
                )
                yes, no = st.columns(2)
                if yes.button("Yes, it is online", key=f"online{post['id']}"):
                    act(service.resolve, db, post["id"], True, success="Marked as published.")
                if no.button("No, it is not there", key=f"offline{post['id']}"):
                    act(service.resolve, db, post["id"], False, success="You can approve the clip again.")
        elif post["status"] == "approved":
            line, button = st.columns([3, 1])
            line.write(
                f"Waiting: **{plain(post['title'])}** on {NAMES[post['platform']]} ({post['mode']})"
                f"{', ' + when(post['scheduled_at']) if post['scheduled_at'] else ''}"
            )
            if button.button("Cancel", key=f"cancel{post['id']}"):
                act(service.cancel, db, post["id"], success="Approval withdrawn.")
    table(
        db.all(
            "SELECT p.id, c.title, p.platform, CASE p.by_hand WHEN 1 THEN 'by hand' ELSE p.mode END AS mode,"
            " p.status, p.privacy, p.published_at AS published,"
            " p.remote_url AS link, p.error FROM publications p JOIN clips c ON c.id=p.clip_id"
            " ORDER BY p.id DESC LIMIT 100"
        ),
        ("published",),
    )


JOBS = {
    "ingest": "Fetching video",
    "transcribe": "Listening to video",
    "analyze": "Finding moments in video",
    "reanalyze": "Finding more moments in video",
    "render": "Making clip",
    "publish": "Posting",
    "discover": "Checking channel",
    "import": "Bringing in file",
}


def _disk() -> None:
    st.subheader("Disk space")
    st.write(f"{shutil.disk_usage(settings.home).free / 1e9:.0f} GB free.")
    files = cleanup.removable(db, settings)
    if not files:
        st.caption("Nothing to clean up: every file is still in use.")
        return
    size = sum(path.stat().st_size for _, path in files) / 1e6
    with st.expander(f"Clean up {len(files)} files ({size:.0f} MB)"):
        st.write("Rejected clips, and the library copies of videos whose clips are all rejected or published.")
        st.dataframe([{"file": p.name, "why": why} for why, p in files], hide_index=True, width="stretch")
        sure = st.checkbox("Yes, delete these files for good")
        if st.button("Delete files", disabled=not sure):
            act(cleanup.remove, files, success="Files deleted. The records stay, so nothing is made twice.")


def _progress(source_id: int) -> str:
    """Long recordings are recognised in parts, and each finished part is on disk."""
    try:
        state = json.loads((settings.work_dir / f"speech_{source_id}.json").read_text(encoding="utf-8"))
        return f" (part {state['done'] + 1} of {len(state['run'][-1]) - 1})"
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return ""


def jobs() -> None:
    failures = db.all(
        f"SELECT *, {DISMISSABLE} AS dismissable FROM jobs WHERE {OPEN_FAILURES} ORDER BY id DESC LIMIT 20"
    )
    if any(job["dismissable"] for job in failures):
        head, button = st.columns([3, 1])
        head.caption("Dismissed failures disappear from here. They stay in the queue table below.")
        if button.button("Dismiss all"):
            act(JobQueue(db).dismiss, success="All hidden, except posts that need your decision.")
    for job in failures:
        line, button = st.columns([3, 1])
        with line:
            st.write(f"**{JOBS.get(job['kind'], job['kind'])} {job['target_id']}** failed.")
            show_problem(job["error"])
        if job["kind"] != "publish" and button.button("Retry", key=f"retry{job['id']}"):
            act(JobQueue(db).retry, job["id"], success="Job queued again.")
        if job["dismissable"]:
            if button.button("Dismiss", key=f"dismiss{job['id']}"):
                act(JobQueue(db).dismiss, job["id"], success="Hidden here. It stays in the history.")
        else:
            button.caption("Needs your decision under Publishing, so it cannot be hidden.")
    _disk()
    st.subheader("Queue")
    table(
        db.all(
            "SELECT id, kind, target_id AS target, CASE WHEN dismissed_at IS NULL THEN status"
            " ELSE status || ' (dismissed)' END AS status, attempts, run_after AS due, error FROM jobs"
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
banner()
# The container is always there: if it came and went, the tabs below would be rebuilt and jump to the first.
notice = st.container()
if "flash" in st.session_state:
    level, message = st.session_state.pop("flash")
    if message.startswith("- "):  # results of a long page, whose button is far below this place
        st.toast(message)
    getattr(notice, level)(message)
for tab, page in zip(
    st.tabs(["Overview", "Add videos", "Review", "Weekly review", "Publishing", "Jobs and logs"]),
    (overview, add_videos, review, weekly, publishing, jobs),
    strict=True,
):
    with tab:
        page()
