"""Finds the words in captions that a person should compare with the video: unclear ones, and every number,
date, percentage and section of a law. A wrong digit is a worse mistake than a wrong word."""

from __future__ import annotations

import html
import math
import re

from . import urdu
from .transcribe import Word

# Measured with large-v3-turbo on 16 real Urdu recordings (406 words, 74 of them wrong): below 0.6 there was not one
# word, below 0.9 were 15% of all words and half of the wrong ones. Smaller models are less sure of everything, so
# only the least certain share of a clip is marked, apart from words that are close to a guess.
UNSURE = 0.9
GUESS = 0.5
SHARE = 0.15
KINDS = {
    "unsure": ("unclear words", "#ffd6a5"),
    "number": ("numbers", "#bde0fe"),
    "date": ("dates", "#cdeac0"),
    "percent": ("percentages", "#e0c3fc"),
    "law": ("law sections", "#ffb3c1"),
}


def _keys(text: str) -> frozenset[str]:
    return frozenset(urdu.normalize(w) for w in text.split())


_NUMBERS = _keys(
    "two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen"
    " nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred hundreds thousand thousands million"
    " millions billion billions trillion half quarter third fourth fifth sixth seventh eighth ninth tenth zero"
    " lakh lakhs crore crores"
    " دو تین چار پانچ چھ چھے سات آٹھ دس گیارہ بارہ تیرہ چودہ پندرہ سولہ سترہ اٹھارہ انیس بیس اکیس بائیس تئیس چوبیس"
    " پچیس چھبیس ستائیس اٹھائیس انتیس تیس اکتیس بتیس تینتیس چونتیس پینتیس چھتیس سینتیس اڑتیس انتالیس چالیس اکتالیس"
    " بیالیس تینتالیس چوالیس پینتالیس چھیالیس سینتالیس اڑتالیس انچاس پچاس اکاون باون ترپن پچپن چھپن ستاون اٹھاون"
    " انسٹھ ساٹھ اکسٹھ باسٹھ تریسٹھ چونسٹھ پینسٹھ چھیاسٹھ سڑسٹھ اڑسٹھ انہتر ستر اکہتر تہتر چوہتر پچہتر چھہتر ستتر"
    " اٹھہتر اناسی اکیاسی بیاسی تراسی چوراسی پچاسی چھیاسی ستاسی اٹھاسی نواسی نوے اکیانوے بانوے ترانوے چورانوے پچانوے"
    " چھیانوے ستانوے اٹھانوے ننانوے سو ہزار ہزاروں لاکھ لاکھوں کروڑ کروڑوں ارب اربوں کھرب آدھا آدھی ڈیڑھ ڈھائی ساڑھے پونے"
    " دوسرا دوسری دوسرے تیسرا تیسری تیسرے چوتھا چوتھی چوتھے پانچواں پانچویں دسواں دسویں ہنڈرڈ تھاؤزنڈ ملین بلین"
)
_ROMAN_NUMBERS = frozenset(
    urdu.roman_key(w)
    for w in "teen chaar char paanch panch chay saat aath das gyarah barah terah chaudah pandrah solah satrah atharah"
    " unees bees pachees tees chalees pachas saath sattar assi nabbay hazar hazaron lakh lakhon crore croron arab"
    " kharab derh dhai saarhe adha teesra teesri chautha paanchwan".split()
)  # fmt: skip
# Also ordinary words ("one of us", "do", "better"). They count as numbers only next to another number or a unit.
_MAYBE = _keys("one first second single double ایک پہلا پہلی پہلے نو چون اسی بہتر سوا do aik ek sau nau")
_ROMAN_ONLY = _keys("do aik ek sau nau")  # "do" is an English word, too
_UNITS = _keys(
    "percent dollars dollar rupees rupee years year months month days day hours hour minutes minute weeks week km kg"
    " روپے روپیہ ڈالر سال سالوں مہینے مہینوں دن دنوں گھنٹے گھنٹوں منٹ ہفتے کلو بجے"
    " rupay rupaye saal mahine din ghante hafte baje"
)
_PERCENT = _keys("percent percentage % ٪ فیصد فیصدی پرسنٹ feesad fisad")
_MONTHS = _keys(
    "january february april june july august september october november december"
    " جنوری فروری مارچ اپریل مئی جون جولائی اگست ستمبر اکتوبر نومبر دسمبر محرم رمضان شوال"
    " janwari farwari julai agast sitambar aktubar"
)
_MONTHS_OR_WORDS = _keys("may march")  # "you may", "a march": a month only next to a number
_DAYS = _keys("monday tuesday wednesday thursday friday saturday sunday سوموار منگل بدھ جمعرات جمعہ ہفتہ اتوار")
_LAW = _keys(
    "section sections subsection sub-section article articles clause clauses act ordinance amendment rule rules schedule"
    " sro paragraph دفعہ دفعات آرٹیکل شق شقیں سیکشن کلاز ایکٹ آرڈیننس ترمیم قاعدہ رول شیڈول ذیلی"
    " dafa shiq article qanoon"
)
_LETTERS = _keys("الف ب ج د")  # subdivisions: "دفعہ 25 الف"
_DIGIT = re.compile("[0-9\u06f0-\u06f9\u0660-\u0669]")
_DATE = re.compile(r"\d{1,4}[/.\-]\d{1,2}[/.\-]\d{1,4}|(?:19|20)\d\d(?:s|ء)?")
_PART = re.compile(r"\(?[a-z0-9]{1,4}\)?(?:\([a-z0-9]+\))*", re.I)


def to_check(words: list[Word]) -> list[str | None]:
    """For each word: why a person should look at it, or None."""
    plain = [re.sub(r"^\W+|[^\w%٪)]+$", "", urdu.normalize(w.text)).lower() for w in words]
    roman = urdu.is_roman_urdu(" ".join(w.text for w in words))

    def number(k: int) -> bool:
        if not 0 <= k < len(words):
            return False
        parts = [plain[k], *plain[k].split("-")]  # thirty-eight
        return bool(_DIGIT.search(plain[k])) or any(p in _NUMBERS for p in parts) or (
            roman and urdu.roman_key(plain[k]) in _ROMAN_NUMBERS
        )  # fmt: skip

    def near(k: int, group: frozenset[str]) -> bool:
        return any(0 <= n < len(plain) and plain[n] in group for n in (k - 1, k + 1))

    marks: list[str | None] = []
    for k, text in enumerate(plain):
        beside = number(k - 1) or number(k + 1)
        ascii_digits = "".join(str(int(c)) if c.isdigit() else c for c in text)
        mark = None
        if text in _PERCENT or "%" in text or "٪" in text or (number(k) and near(k, _PERCENT)):
            mark = "percent"
        elif text in _MONTHS or text in _DAYS or (text in _MONTHS_OR_WORDS and beside):
            mark = "date"
        elif number(k):
            in_date = near(k, _MONTHS) or near(k, _MONTHS_OR_WORDS) or _DATE.fullmatch(ascii_digits)
            mark = "date" if in_date else "number"
        elif text in _MAYBE and (roman or text not in _ROMAN_ONLY) and (beside or near(k, _UNITS)):
            mark = "number"
        marks.append(mark)
    for k, text in enumerate(plain):
        if text not in _LAW:
            continue
        # "section 114 (1) (b)", "دفعہ 25 الف", "article ten": the number belongs to the law.
        end = k + 1
        if end < len(plain) and plain[end] in _keys("number no نمبر"):
            end += 1
        first = end
        while end < len(plain) and (
            number(end) or (end > first and plain[end] in _LETTERS) or (end > first and len(plain[end]) <= 4 and _PART.fullmatch(plain[end]) and "(" in words[end].text)
        ):  # fmt: skip
            end += 1
        before = k > 0 and marks[k - 1] in ("number", "date")  # "the 2001 ordinance"
        if end > first or before:
            for n in range(k - 1 if before else k, max(end, k + 1) if end > first else k + 1):
                marks[n] = "law"
        elif text not in _keys("act rule rules schedule article section paragraph رول"):
            marks[k] = "law"  # words that hardly mean anything else
    doubtful = sorted(w.prob for w in words if w.prob < UNSURE)[: math.ceil(len(words) * SHARE)]
    limit = max(doubtful[-1:] + [0.0])
    return [
        m or ("unsure" if w.prob < GUESS or (w.prob < UNSURE and w.prob <= limit) else None)
        for m, w in zip(marks, words, strict=True)
    ]


def summary(marks: list[str | None]) -> str:
    counts = {kind: marks.count(kind) for kind in KINDS}
    return ", ".join(f"{n} {KINDS[kind][0]}" for kind, n in counts.items() if n)


def as_html(shown: list[Word], marks: list[str | None]) -> str:
    """The captions with coloured words. Everything from the transcript is escaped."""
    parts = []
    for word, mark in zip(shown, marks, strict=True):
        text = html.escape(word.text)
        if mark:
            label, colour = KINDS[mark]
            text = (
                f'<span title="{label}" style="background:{colour};color:#111;border-radius:4px;padding:0 3px">'
                f"{text}</span>"
            )
        parts.append(text)
    return f'<div dir="auto" style="line-height:1.9">{" ".join(parts)}</div>'
