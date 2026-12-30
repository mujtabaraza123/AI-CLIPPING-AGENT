"""Turns technical errors into plain words with a next step. The original text stays available for experts."""

from __future__ import annotations

import re

# (pattern in the technical message, what happened, what to do)
_KNOWN = [
    (r"No space left|disk is full|Errno 28", "The disk is full.", "Delete files you no longer need, then press Retry."),
    (
        r"confirm you.re not a bot|HTTP Error 429|Too Many Requests",
        "YouTube is refusing automatic downloads from this connection right now.",
        "Wait a few hours. If it is your own video, download it in YouTube Studio and add it as a file instead.",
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
    (r"no longer accepts", "The connection to the platform has expired.", "Connect the account again (see docs/PUBLISHING.md), then approve the clip again."),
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
