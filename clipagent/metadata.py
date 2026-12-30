"""Titles, descriptions and hashtags, made from what is actually said in the clip."""

from __future__ import annotations

import re
from collections import Counter

from . import urdu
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


_STOP_URDU = {
    urdu.normalize(w)
    for w in """کے کی ہے میں سے اور ہیں کو کا پر اس ایک کہ نے یہ کیا یا کرنے وہ بھی جو نہیں ان طور ہو زیادہ تھا کر آپ لئے لیے گیا بہت
    کرتے بعد تک جس والے ساتھ کسی تھے اپنے تو جاتا تھی لیکن اپنی کرنا ہوئے کم کچھ ہوتا ہی ہوتی جب ہونے کہا اگر گئے طرح سب لوگوں والی وجہ
    سکتے دیا پاس کوئی ہوتے اسے سکتا پہلے رہے کریں گئی جانے کرتا بات دوسرے جہاں جائے صرف انہوں ہوا جن تمام کرتی اکثر لوگ جیسے ہمارے ہماری
    آپکو مجھے میرا میری میرے ہوں ہوگا چاہیے چاہئے کیونکہ شاید ہمیشہ کیسے کیوں یعنی مطلب انہیں رہا رہی اپنا ہمیں تمہیں والا جاتے جاتی""".split()
}
_STOP_ROMAN = {
    urdu.roman_key(w)
    for w in """hain hota hoti hote karna karne karte karta karti kartay nahi nahin bohat bahut lekin magar kyunke agar phir
    unke unki unko iske iski isko uske uski usko mein main mera meri mere hamara hamari hamare humein tumhein mujhe
    apna apne apni kisi kuch koi sirf raha rahi rahe gaya gayi gaye diya liya kiya wala wali wale jaise kaise kyun
    yeh woh aap tha thi hoga hogi honge baat bhi aur saath baad pehle zyada chahiye hamesha matlab yani logon""".split()
}
_FILLER_START = re.compile(
    r"^(?:(?:and|but|so|now|well|oh|okay|ok|you know|i mean|um+|uh+|yeah|like|aur|lekin|to|toh|acha)\b,?|"
    r"(?:اور|لیکن|تو|اچھا|مگر)\s)\s*(?=\S+\s+\S+\s+\S)",
    re.I,
)
_LOOSE_END = re.compile(
    r"\s+(?:a|an|the|and|or|but|of|to|in|on|at|for|with|as|is|was|that|this|by|from|ka|ki|ke|ko|se|mein|aur|jo|ne|"
    r"کا|کی|کے|کو|سے|میں|اور|جو|نے|کہ)$",
    re.I,
)


def clean(text: str) -> str:
    """One line of plain text. YouTube rejects angle brackets in titles and descriptions."""
    return re.sub(r"\s+", " ", re.sub(r"[<>\x00-\x1f\x7f]", " ", text)).strip()


def shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    clause = max(cut.rfind(mark) for mark in (", ", "; ", ": ", "\u060c "))
    if clause >= limit // 2:
        return cut[:clause]
    if " " in cut[limit // 2 :]:
        cut = cut.rsplit(" ", 1)[0]
    while _LOOSE_END.search(cut):
        cut = _LOOSE_END.sub("", cut)
    return cut.rstrip(" ,;:-") + "\u2026"


def keywords(text: str, count: int = 3) -> list[str]:
    roman = urdu.is_roman_urdu(text)
    found: Counter[str] = Counter()
    written: dict[str, str] = {}
    for word in re.findall(rf"(?:[^\W\d_]|[{urdu.ARABIC}])+", text.lower()):
        key = urdu.normalize(word)
        if len(key) < 4 or key in _STOP or key in _STOP_URDU:
            continue
        if roman:
            key = urdu.roman_key(word)
            if key in _STOP_ROMAN:
                continue
        found[key] += 1
        written.setdefault(key, word)
    return [written[k] for k, n in found.most_common(count) if n > 1]


def describe(candidate: Candidate, source_title: str, *, roman: bool = False) -> dict[str, str]:
    """Return title, description and hashtags for a clip. `roman` writes Urdu in Latin letters."""

    def written(text: str) -> str:
        return " ".join(map(urdu.romanize_word, text.split())) if roman else text

    title = clean(candidate.title)
    if not title:
        hook = clean(candidate.hook).strip(" ,.;:-\u06d4\u060c")
        title = hook if len(hook.split()) >= 3 else clean(candidate.text)
        title = _FILLER_START.sub("", title)
    title = shorten(written(title) or clean(source_title) or "Highlight", TITLE_LIMIT)
    title = title[:1].upper() + title[1:]
    excerpt = shorten(clean(written(candidate.text)), 300)
    lines = [excerpt[:1].upper() + excerpt[1:]] if excerpt else []
    if source_title:
        lines.append(f"From: {clean(source_title)}")
    tags = dict.fromkeys([*_TAGS[candidate.category], *keywords(candidate.text)])
    return {"title": title, "description": "\n\n".join(lines), "hashtags": " ".join(f"#{t}" for t in tags)}
