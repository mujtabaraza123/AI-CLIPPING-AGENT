"""Titles, descriptions and hashtags, made from what is actually said in the clip."""

from __future__ import annotations

import re
from collections import Counter

from .highlights import Candidate

TITLE_LIMIT = 80
_TAGS = {
    "motivation": ["motivation", "mindset"],
    "comedy": ["comedy", "funny"],
    "education": ["learning", "facts"],
    "technology": ["technology", "tech"],
    "business": ["business", "entrepreneur"],
    "story": ["storytime"],
    "health": ["health", "wellness"],
    "sports": ["sports"],
    "entertainment": ["entertainment"],
    "visual": ["visuals"],
    "general": ["podcast"],
}
_STOP = set("""
a about actually after again all also always am an and any anything are around as ask at away back be
because been before being best better between big both but by came can cannot come could day did didn do
does doesn doing don done down each even ever every everyone everything few find first for from get gets
getting give go goes going gone gonna good got great had has have having he her here hers him his how i if
in into is isn it its just keep kind know last let like little ll long look lot made make makes making many
maybe me mean might more most much must my need never new next no nobody not nothing now of off oh ok okay
on once one only or other our out over own people put really re right said same say saying says see she
should so some someone something still stop such take tell tells than that the their them then there these
they thing things think this those three through time to told too try two under until up us use used very
want wanted wants was wasn way we well went were what when where which while who whole why will with without
won word would wouldn yeah year years yes you your yours
""".split())


def clean(text: str) -> str:
    """One line of plain text. YouTube rejects angle brackets in titles and descriptions."""
    return re.sub(r"\s+", " ", re.sub(r"[<>\x00-\x1f\x7f]", " ", text)).strip()


def shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    if " " in cut[limit // 2 :]:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:-") + "\u2026"


def keywords(text: str, count: int = 3) -> list[str]:
    words = [w for w in re.findall(r"[^\W\d_]{4,}", text.lower()) if w not in _STOP]
    return [w for w, n in Counter(words).most_common(count) if n > 1]


def describe(candidate: Candidate, source_title: str) -> dict[str, str]:
    """Return title, description and hashtags for a clip."""
    title = clean(candidate.title)
    if not title:
        hook = clean(candidate.hook).strip(" ,.;:-")
        title = hook if len(hook.split()) >= 3 else clean(candidate.text)
    title = shorten(title or clean(source_title) or "Highlight", TITLE_LIMIT)
    title = title[:1].upper() + title[1:]
    excerpt = shorten(clean(candidate.text), 300)
    lines = [excerpt[:1].upper() + excerpt[1:]] if excerpt else []
    if source_title:
        lines.append(f"From: {clean(source_title)}")
    tags = dict.fromkeys([*_TAGS[candidate.category], *keywords(candidate.text)])
    return {"title": title, "description": "\n\n".join(lines), "hashtags": " ".join(f"#{t}" for t in tags)}
