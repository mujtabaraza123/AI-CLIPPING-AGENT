"""Subtitles: burned-in word-by-word captions (ASS) and a plain SRT file."""

from __future__ import annotations

import difflib
import re
from collections.abc import Iterable

from . import urdu
from .config import RenderSettings
from .transcribe import Word

MAX_WORDS = 4
MAX_CHARS = 20
MAX_GAP = 0.7
TITLE_SECONDS = 4.0
_RTL = re.compile("[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufeff]")


def clip_words(words: Iterable[Word], start: float, end: float) -> list[Word]:
    """Words spoken inside the clip, with times relative to its start."""
    length = end - start
    return [
        Word(max(0.0, w.start - start), min(length, w.end - start), w.text, w.prob)
        for w in words
        if (w.start + w.end) / 2 > start and (w.start + w.end) / 2 < end
    ]


def editable(words: list[Word]) -> str:
    """The caption text as a person edits it: one caption per line."""
    return "\n".join(" ".join(w.text for w in group) for group in group_words(words))


def retime(words: list[Word], text: str) -> list[Word]:
    """Give corrected text the timing of the original words. Unchanged words keep their exact times."""
    new = text.split()
    old = [w.text for w in words]
    result: list[Word] = []
    for change, a, b, c, d in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if change == "equal":
            result += words[a:b]
        elif d > c:
            if b > a:
                start, end = words[a].start, words[b - 1].end
            else:  # added words share the gap, or borrow time from the neighbours
                start = result[-1].end if result else 0.0
                end = words[a].start if a < len(words) else start + 0.4 * (d - c)
                if end - start < 0.15 * (d - c) and result:
                    last = result.pop()
                    c -= 1
                    new[c] = last.text
                    start = last.start
                end = max(end, start + 0.05 * (d - c))
            each = (end - start) / (d - c)
            result += [
                Word(round(start + i * each, 3), round(start + (i + 1) * each, 3), new[c + i])
                for i in range(d - c)
            ]
    return result


def in_latin_letters(words: list[Word]) -> list[Word]:
    return [Word(w.start, w.end, urdu.romanize_word(w.text), w.prob) for w in words]


def group_words(words: list[Word]) -> list[list[Word]]:
    """Short groups that can be read at a glance, broken at pauses and sentence ends."""
    groups: list[list[Word]] = []
    for word in words:
        current = groups[-1] if groups else None
        if (
            current is None
            or len(current) >= MAX_WORDS
            or sum(len(w.text) + 1 for w in current) + len(word.text) > MAX_CHARS
            or word.start - current[-1].end > MAX_GAP
            or re.search(r"[.!?\u06d4\u061f\u0964]$", current[-1].text)
        ):
            groups.append([word])
        else:
            current.append(word)
    return groups


def _ass_time(seconds: float) -> str:
    cs = max(0, round(seconds * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02}:{cs // 100 % 60:02}.{cs % 100:02}"


def _srt_time(seconds: float) -> str:
    ms = max(0, round(seconds * 1000))
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def _escape(text: str) -> str:
    """Braces and backslashes are commands in ASS, and transcripts are not trusted input."""
    return re.sub(r"[{}\\\x00-\x1f]", " ", text).strip()


def _color(value: str) -> str:
    match = re.fullmatch(r"#([0-9a-fA-F]{2})([0-9a-fA-F]{2})([0-9a-fA-F]{2})", value)
    red, green, blue = match.groups() if match else ("FF", "E6", "00")
    return f"&H00{blue}{green}{red}".upper()


def build_ass(words: list[Word], settings: RenderSettings, title: str = "", *, title_low: bool = False) -> str:
    """`title_low` puts the title above the captions instead of at the top, where a cropped face would be."""
    font = _escape(settings.font).replace(",", " ")
    scale = settings.height / 1920
    size, margin = round(settings.font_size * scale), round(90 * scale)
    # The lower fifth and the top edge stay free: both apps cover them with their own controls.
    style = (
        f"Style: {{}},{font},{{}},&H00FFFFFF,&H00FFFFFF,{{}},-1,0,0,0,100,100,0,0,"
        f"{{}},{margin},{margin},{{}},-1"
    )  # -1: detect the text direction
    title_place, title_margin = (2, round(700 * scale)) if title_low else (8, round(230 * scale))
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {settings.width}",
        f"PlayResY: {settings.height}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold,"
        " Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment,"
        " MarginL, MarginR, MarginV, Encoding",
        style.format(
            "Caption",
            size,
            "&H00000000,&H80000000",
            f"1,{round(6 * scale)},{round(2 * scale)},2",
            round(470 * scale),
        ),
        style.format(
            "Title",
            round(size * 0.72),
            "&H30000000,&H30000000",
            f"4,0,{round(18 * scale)},{title_place}",
            title_margin,
        ),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    if title and settings.hook_title:
        lines.append(f"Dialogue: 1,{_ass_time(0)},{_ass_time(TITLE_SECONDS)},Title,,0,0,0,,{_escape(title)}")
    accent = _color(settings.highlight_color)
    if settings.captions:
        groups = group_words([w for w in words if _escape(w.text)])
        for index, group in enumerate(groups):
            following = groups[index + 1][0].start if index + 1 < len(groups) else float("inf")
            if any(_RTL.search(w.text) for w in group):
                # Colour tags split the text into runs, which puts right-to-left words in the wrong order.
                last = min(group[-1].end + 0.25, following)
                if last - group[0].start >= 0.01:
                    lines.append(
                        f"Dialogue: 0,{_ass_time(group[0].start)},{_ass_time(last)},Caption,,0,0,0,,"
                        + " ".join(_escape(w.text) for w in group)
                    )
                continue
            for i, word in enumerate(group):
                begin = word.start
                finish = group[i + 1].start if i + 1 < len(group) else min(word.end + 0.25, following)
                if finish - begin < 0.01:
                    continue
                text = " ".join(
                    f"{{\\1c{accent}&}}{_escape(w.text)}{{\\1c&H00FFFFFF&}}" if k == i else _escape(w.text)
                    for k, w in enumerate(group)
                )
                lines.append(f"Dialogue: 0,{_ass_time(begin)},{_ass_time(finish)},Caption,,0,0,0,,{text}")
    return "\n".join(lines) + "\n"


def build_srt(words: list[Word]) -> str:
    return "\n".join(
        f"{n}\n{_srt_time(g[0].start)} --> {_srt_time(max(g[-1].end, g[0].start + 0.1))}\n"
        f"{' '.join(w.text for w in g).replace('-->', '->')}\n"
        for n, g in enumerate(group_words(words), 1)
    )
