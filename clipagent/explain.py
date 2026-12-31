"""Turns technical errors into plain words with a next step. The original text stays available for experts."""

from __future__ import annotations

import re

# (pattern in the technical message, what happened, what to do)
_KNOWN = [
    (r"No space left|disk is full|Errno 28", "The disk is full.", "Delete files you no longer need, then press Retry."),
    (
        r"confirm you.re not a bot|HTTP Error 429|Too Many Requests",
        "YouTube refused the download: it asks for proof that a person is watching. This is YouTube's decision, not a"
        " fault of your computer or your video. The agent does not try to get around it and has stopped trying.",
        "Add the video as a file instead. For your own video: open YouTube Studio, choose Content, click the three dots"
        " next to the video and then Download. Then press 'Add the file' next to the video on the Overview page.",
    ),
    (
        r"Private video|members-only|This video is (?:private|unavailable)|Video unavailable|has been removed|"
        r"age-restricted|confirm your age|Join this channel",
        "YouTube does not let this video be downloaded (private, removed or restricted).",
        "Check the link. For your own video, download it in YouTube Studio and add it as a file.",
    ),
    (
        r"not reachable|Connection|timed? ?out|Name or service|getaddrinfo|Temporary failure|Unable to download|"
        r"tunnel|Network is unreachable",
        "The internet connection failed or the site could not be reached.",
        "Check your internet connection. The agent tries again by itself.",
    ),
    (
        r"Whisper model .* not downloaded",
        "The speech recognition model has not been downloaded yet.",
        "Connect to the internet and wait. This is needed only once.",
    ),
    (r"ffmpeg.*not found|Install FFmpeg", "FFmpeg is not installed.", "Run the setup script again, or run: clipagent doctor"),
    (
        r"Not a readable media file|no video stream|no usable duration|Invalid data found",
        "This file is not a video that can be read. It may be damaged or incomplete.",
        "Play it on your computer. If it plays, convert it to MP4 and add it again.",
    ),
    (r"longer than \d+ minutes", "The video is longer than allowed.", "Raise max_duration_minutes in config.toml, or use a shorter video."),
    (r"shorter than the minimum", "The video is too short to cut clips from it.", "Add a longer video."),
    (r"stopped unexpectedly", "The program was closed or crashed several times during this job.", "Close other programs to free memory, then press Retry."),
    (r"MemoryError|Unable to allocate|bad_alloc|Cannot allocate", "The computer ran out of memory.", 'Close other programs. For Urdu, set urdu_model = "small" in config.toml.'),
    (r"no longer accepts", "The connection to the platform has ended. Google ends the connection of a test app after 7 days.", "Press 'Reconnect YouTube' in the bar on the left, then approve the clip again."),
    (r"[Aa]uthorization .*(?:revoked|not cover|expired)|no longer authorized|No active authorization", "The permission for this video was withdrawn or does not cover it.", "Record a valid authorization under Add videos."),
    (r"Permission denied|Access is denied", "The agent may not read or write a file.", "Close programs that use the file, and check the folder's permissions."),
]  # fmt: skip


def explain(message: str | None) -> tuple[str, str]:
    """Return what happened and what to do about it. Unknown messages come back unchanged."""
    text = (message or "").strip()
    for pattern, what, todo in _KNOWN:
        if re.search(pattern, text):
            return what, todo
    return text or "Unknown problem", ""


def explain_search(summary: dict | None) -> tuple[str, str]:
    """Why a search for moments ended the way it did, and what can be done."""
    if not summary:
        return (
            "No moment reached the minimum score. (This was checked by an older version, which kept no details.)",
            "Press 'Analyse again'. The saved transcript is used, so it takes only a moment.",
        )
    if summary.get("again"):
        done = []
        if summary["added"]:
            done.append(f"{summary['added']} new clips are being made")
        if summary["promoted"]:
            done.append(f"{summary['promoted']} low-score clips now count as good ones")
        if done:
            return f"Analysed again: {' and '.join(done)}.", ""
        return "Analysed again: nothing new was found. The clips you have already cover the best moments.", ""
    if summary["found"]:
        return f"{summary['found']} good moments were found.", ""
    best = max((b["score"] for b in summary["best"]), default=0)
    reason = {
        "no_speech": "Hardly any speech was heard, and no part stands out by its sound.",
        "no_length": f"The {summary['words']} words are spread too thinly: no stretch of speech is long enough for a clip.",
        "unclear": "The speech was hard to understand, so the captions would be full of mistakes.",
        "incomplete": "No stretch begins and ends with a whole sentence.",
        "weak": f"The best moment scored {best:.2f}, below the minimum of {summary['min_score']:.2f}.",
    }[summary["why"]]
    text = f"No good moment was found among {summary['words']} words. {reason}"
    if summary["low"]:
        return text, (
            f"The best {summary['low']} are offered under Review, marked 'Low score'. Watch them and decide yourself."
        )
    return text, {
        "no_speech": "Check that the video has sound. Videos without speech rarely make good clips.",
        "unclear": "Use a recording with a clearer voice, or put a subtitle file (.srt) with the same name next to it.",
    }.get(summary["why"], "Try a longer video, or lower min_score under [highlights] in config.toml.")
