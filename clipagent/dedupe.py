"""Duplicate detection for clips. (Sources are unique by video ID and by file hash in the database.)

A new clip is a duplicate when it
  * overlaps an existing clip of the same source,
  * says nearly the same words as any existing clip (catches re-uploads of the same talk), or
  * has almost no speech and looks the same as a clip from another source.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from pathlib import Path

import numpy as np

from . import media

TIME_OVERLAP = 0.5
TEXT_SIMILARITY = 0.6
FRAME_DISTANCE = 6  # mean differing bits out of 64
MIN_WORDS = 8
FRAME_COUNT = 8


def time_overlap(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Shared time as a fraction of the shorter clip."""
    shared = min(a[1], b[1]) - max(a[0], b[0])
    return max(0.0, shared) / max(1e-6, min(a[1] - a[0], b[1] - b[0]))


def tokens(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower().replace("'", "").replace("\u2019", ""))


def text_similarity(a: str, b: str) -> float:
    """Shared three-word sequences as a fraction of the shorter text's."""

    def shingles(text: str) -> set[tuple[str, ...]]:
        words = tokens(text)
        return {tuple(words[i : i + 3]) for i in range(len(words) - 2)}

    first, second = shingles(a), shingles(b)
    if min(len(first), len(second)) < MIN_WORDS - 2:
        return 0.0
    return len(first & second) / min(len(first), len(second))


def frame_hashes(video: Path, start: float, duration: float) -> list[int]:
    """Difference hashes: robust to scaling, re-encoding and brightness changes."""
    frames = media.sample_frames(video, start, duration, FRAME_COUNT, 9, 8).astype(np.int16)
    bits = (frames[:, :, 1:] > frames[:, :, :-1]).reshape(len(frames), 64)
    return [int("".join("1" if bit else "0" for bit in row), 2) for row in bits]


def frame_distance(a: list[int], b: list[int]) -> float:
    if not a or not b:
        return 64.0
    pairs = list(zip(a, b, strict=False))
    return sum((x ^ y).bit_count() for x, y in pairs) / len(pairs)


def find_duplicate(clip: dict, others: Iterable) -> int | None:
    """Return the ID of an existing clip that `clip` repeats. Rows need the clips table's columns."""
    wordless = len(tokens(clip["text"])) < MIN_WORDS
    for other in others:
        if other["source_id"] == clip["source_id"]:
            if time_overlap((clip["start"], clip["end"]), (other["start"], other["end"])) > TIME_OVERLAP:
                return other["id"]
        if text_similarity(clip["text"], other["text"]) > TEXT_SIMILARITY:
            return other["id"]
        if (
            wordless
            and other["source_id"] != clip["source_id"]
            and other["frame_hashes"]
            and len(tokens(other["text"])) < MIN_WORDS
            and frame_distance(clip["frame_hashes"], json.loads(other["frame_hashes"])) <= FRAME_DISTANCE
        ):
            return other["id"]
    return None
