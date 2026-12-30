"""The words that make a moment interesting, in English, Urdu script and Roman Urdu.

Mixed speech ("Success ka secret kya hai?") is matched against all three lists at once. The Roman Urdu list is
used only for text recognised as Roman Urdu, because some of its words ("to", "is", "me") are English too.
"""

from __future__ import annotations

import re
from functools import cache

from . import urdu


class Terms:
    """One concept in three writings. `en` is a regular expression, the others are word lists split by '|'."""

    def __init__(self, en: str = "", ur: str = "", roman: str = "", *, start: bool = False, any_case: bool = True):
        lead = "^" if start else ""

        def build(options: list[str]) -> re.Pattern | None:
            options = [o for o in dict.fromkeys(options) if o]
            options.sort(key=len, reverse=True)
            return re.compile(rf"{lead}\b(?:{'|'.join(options)})(?!\w)") if options else None

        self.en = re.compile(rf"{lead}\b(?:{en})\b", re.I if any_case else 0) if en else None
        self.ur = build([re.escape(urdu.normalize(t.strip())) for t in ur.split("|")])
        self.roman = build([urdu.roman_keys(t) for t in roman.split("|")])

    def count(self, text: Text) -> int:
        total = len(self.en.findall(text.plain)) if self.en and text.latin else 0
        if text.urdu and self.ur:
            total += len(self.ur.findall(text.urdu))
        if text.roman and self.roman:
            total += len(self.roman.findall(text.roman))
        return total

    def __contains__(self, text: Text) -> bool:
        return self.count(text) > 0


class Text:
    """A sentence prepared for matching."""

    def __init__(self, plain: str, roman: bool | None = None):
        self.plain = plain
        self.latin = bool(re.search("[A-Za-z]", plain))
        self.urdu = urdu.normalize(plain) if urdu.has_urdu(plain) else ""
        self.is_roman = urdu.is_roman_urdu(plain) if roman is None else roman
        self.roman = urdu.roman_keys(plain) if self.is_roman and self.latin else ""


@cache
def _strong(name: str) -> Terms:
    return Terms(*CATEGORIES[name])


# Clear signs of a topic, and words that only hint at it because they have other everyday meanings.
CATEGORIES: dict[str, tuple[str, str, str]] = {
    "motivation": (
        r"success\w*|succeed\w*|fail\w*|dreams?|disciplin\w*|motivat\w*|never give up|believe in|habits?|mindset|"
        r"courage|persist\w*|hustle|winning|winners?|hard work|self[- ]?help|achiev\w*",
        "کامیابی|کامیاب|ناکامی|ناکام|محنت|خواب|خوابوں|ہمت|حوصلہ|ہار نہ|ہار نہیں|یقین|عادت|عادتیں|موٹیویشن|سکسیس|منزل|جذبہ",
        "kamyabi|kamyab|nakami|nakam|mehnat|khwab|khwabon|himmat|hosla|haar nahi|haar mat|yaqeen|adat|manzil|jazba",
    ),
    "comedy": (
        r"funny|hilarious|jokes?|laugh\w*|awkward|ridiculous|prank\w*|embarrass\w*|comedy|comedian",
        "مزاحیہ|لطیفہ|لطیفے|ہنسی|ہنس|ہنسنا|مذاق|مزاق|کامیڈی|قہقہہ",
        "mazahiya|lateefa|lateefay|hansi|hans|hansna|mazak|mazaq|comedy|qehqaha",
    ),
    "education": (
        r"learn\w*|explain\w*|science|scientists?|research\w*|stud(?:y|ies|ied)|experiments?|brain|teach\w*|"
        r"students?|universit\w*|colleges?|professors?|education\w*",
        "تعلیم|علم|سیکھنا|سیکھیں|سیکھو|سیکھ|پڑھائی|استاد|طالب علم|سائنس|سائنسدان|تحقیق|یونیورسٹی|سکول|اسکول|کتاب",
        "taleem|ilm|seekhna|seekhein|seekho|seekh|parhai|ustad|science|tehqeeq|university|kitab",
    ),
    "technology": (
        r"artificial intelligence|software|computers?|coding|robots?|algorithms?|internet|programm(?:er|ers|ing)|"
        r"technolog\w*|smartphones?|chatgpt|gadgets?",
        "ٹیکنالوجی|کمپیوٹر|سافٹ ویئر|انٹرنیٹ|موبائل|روبوٹ|مصنوعی ذہانت|کوڈنگ|ایپ|ویب سائٹ",
        "technology|computer|software|internet|mobile|robot|coding|app|website",
    ),
    "business": (
        r"money|business\w*|invest\w*|customers?|marketing|sales|profits?|income|millionaires?|billionaires?|"
        r"entrepreneur\w*|salary|wealth\w*|rich",
        "کاروبار|بزنس|پیسہ|پیسے|پیسا|سرمایہ|سرمایہ کاری|منافع|گاہک|کمائی|آمدنی|تجارت|نوکری|تنخواہ|روپے|مارکیٹنگ",
        "karobar|business|paisa|paise|paisay|sarmaya|munafa|gahak|kamai|amdani|tijarat|naukri|tankhwah|rupay|marketing",
    ),
    "story": (
        r"i remember|one day|that night|when i was|years ago|once upon|my (?:father|mother|brother|sister|friend|"
        r"wife|husband|son|daughter)|grew up|there was an? (?:\w+ )?(?:man|woman|boy|girl)",
        "ایک دن|ایک بار|ایک دفعہ|ایک مرتبہ|مجھے یاد ہے|سال پہلے|اس رات|میرے والد|میری والدہ|میری ماں|میرے ابو|میری امی|"
        "میرا دوست|میرا بھائی|کہانی|قصہ|واقعہ",
        "aik din|aik bar|aik dafa|aik martaba|mujhe yaad hai|saal pehle|us raat|mere walid|meri walida|meri maa|"
        "mere abu|meri ammi|mera dost|mera bhai|kahani|qissa|waqia",
    ),
    "health": (
        r"health\w*|sleep\w*|exercises?|workouts?|diets?|doctors?|muscles?|calories|anxiety|depress\w*|medicines?",
        "صحت|نیند|ورزش|خوراک|ڈاکٹر|بیماری|علاج|دوا|دوائی|ڈپریشن|وزن",
        "sehat|neend|warzish|khoraak|doctor|beemari|ilaaj|dawa|dawai|depression|wazan",
    ),
    "sports": (
        r"goals? scored|championship|football\w*|cricket\w*|basketball|tennis|olympic\w*|athletes?|world cup|"
        r"tournaments?|stadium|wickets?",
        "کرکٹ|فٹبال|فٹ بال|کھلاڑی|کھلاڑیوں|میچ|ورلڈ کپ|ٹورنامنٹ|وکٹ|ہاکی|چھکا",
        "cricket|football|khilari|khilariyon|match|world cup|tournament|wicket|hockey|chakka",
    ),
    "entertainment": (
        r"movies?|films?|music|songs?|actors?|actress\w*|celebrit\w*|concerts?|album|netflix|hollywood|bollywood|"
        r"singers?",
        "فلم|فلمیں|گانا|گانے|موسیقی|اداکار|اداکارہ|گلوکار|ڈرامہ|ڈرامے",
        "film|filmein|gana|gane|mausiqi|adakar|adakara|gulukar|drama|dramay",
    ),
}
_HINTS: dict[str, Terms] = {
    "motivation": Terms(r"goals?|believe|win|strong|try"),
    "education": Terms(r"history|facts?|school|books?|knowledge|lessons?", "سبق|سوال", "sabaq|sawal"),
    "technology": Terms(r"apps?|phones?|data|code|online|digital|machines?|startups?"),
    "business": Terms(r"company|companies|sell\w*|sold|price\w*|market|dollars?|millions?|billions?|store|bank"),
    "story": Terms(r"suddenly|happened|the moment|remember", "اچانک", "achanak"),
    "health": Terms(r"food|stress|body|weight|pain|sick"),
    "sports": Terms(r"games?|teams?|match|players?|coach\w*|training|race"),
    "entertainment": Terms(r"famous|show|stage|dance"),
}
_AI = Terms("AI", any_case=False)  # capitals only: "Ai" is also a name


def category_hits(text: Text) -> dict[str, float]:
    hits = {name: 1.0 * _strong(name).count(text) for name in CATEGORIES}
    hits["technology"] += _AI.count(text)
    for name, terms in _HINTS.items():
        hits[name] += 0.4 * terms.count(text)
    return {name: value for name, value in hits.items() if value}


HOOKS: list[tuple[Terms, float, str]] = [
    (
        Terms(
            r"(?:nobody|no one|never|nobody ever) (?:tells?|told|talks?|knows?|knew|realizes?)",
            "کوئی نہیں بتاتا|کوئی نہیں بتائے گا|کوئی نہیں جانتا|کسی کو نہیں پتا|کسی نے نہیں بتایا|کسی کو نہیں معلوم",
            "koi nahi batata|koi nahi bataye ga|koi nahi janta|kisi ko nahi pata|kisi ne nahi bataya|kisi ko nahi maloom",
        ),
        0.7,
        "nobody-tells-you hook",
    ),
    (
        Terms(
            r"secret|truth|mistakes?|the problem with|the reason|biggest|worst|best|greatest|most important",
            "راز|سچ|حقیقت|غلطی|غلطیاں|سب سے بڑا|سب سے بڑی|سب سے اہم|اصل وجہ|بہترین",
            "raaz|sach|haqeeqat|ghalti|ghaltiyan|sab se bara|sab se bari|sab se ahem|asal wajah|behtareen",
        ),
        0.5,
        "strong claim",
    ),
    (
        Terms(
            r"what if|imagine|did you know|have you ever|guess what|listen|let me tell you",
            "کیا آپ جانتے ہیں|کیا آپ کو پتا ہے|کیا آپ کو معلوم ہے|کیا آپ نے کبھی|سوچیں|سوچیے|ذرا سوچیں|سنیں|تصور کریں|"
            "کیا ہوگا اگر|میں آپ کو بتاتا ہوں",
            "kya aap jante hain|kya aap ko pata hai|kya aap ko maloom hai|kya aap ne kabhi|sochein|sochiye|zara socho|"
            "sunein|suno|tasawwur karein|kya hoga agar|main aap ko batata hoon",
        ),
        0.6,
        "direct invitation",
    ),
    (
        Terms(
            r"how|why|what|who|when|where|is|are|do|does|can|would|should",
            "کیا|کیوں|کیسے|کون|کب|کہاں|کتنا|کتنے|کتنی|آخر کیوں",
            "kya|kyun|kaise|kaun|kab|kahan|kitna|kitne|kitni|akhir kyun",
            start=True,
        ),
        0.35,
        "opens with a question",
    ),
    (Terms(r"you|your|you're", "آپ|تم|آپ کو|آپ کی|آپ کا|تمہیں|تمہارا|تمہاری", "aap|tum|tumhein|tumhara|tumhari"), 0.2,
     "speaks to the viewer"),
    (
        Terms(
            r"\d[\d,.]*%?|two|three|four|five|ten|hundred|thousand|million|billion",
            "دو|تین|چار|پانچ|دس|سو|ہزار|لاکھ|کروڑ|ارب|فیصد",
            "do|teen|char|paanch|das|hazar|lakh|crore|arab|feesad",
        ),
        0.25,
        "uses a number",
    ),
    (
        Terms(
            r"stop|don't|never|always|everyone|everything",
            "کبھی نہیں|کبھی بھی|ہمیشہ|مت کریں|مت کرو|ہر کوئی|سب کچھ|بند کرو|چھوڑ دو|چھوڑ دیں",
            "kabhi nahi|kabhi bhi|hamesha|mat karein|mat karo|har koi|sab kuch|band karo|chor do|chor dein",
        ),
        0.3,
        "absolute wording",
    ),
    (
        Terms(
            r"when i was|i remember|one day|years ago|the first time|there was an? (?:\w+ )?(?:man|woman|boy|girl)",
            "جب میں|مجھے یاد ہے|ایک دن|ایک بار|ایک دفعہ|سال پہلے|پہلی بار|پہلی دفعہ",
            "jab main|mujhe yaad hai|aik din|aik bar|aik dafa|saal pehle|pehli bar|pehli dafa",
        ),
        0.45,
        "opens a story",
    ),
]  # fmt: skip

EMOTION = Terms(
    r"amazing|incredible|insane|crazy|shock\w*|unbelievable|love[ds]?|hate[ds]?|afraid|fear\w*|scared|"
    r"terrif\w*|angry|cry|cried|crying|beautiful|dangerous|powerful|impossible|surpris\w*|suddenly|secret\w*|"
    r"truth|lie[ds]?|lying|change[ds]? (?:my|your|everything)|die[ds]?|death|alive|wow|oh my god|literally|"
    r"wrong|huge|perfect|destroy\w*|lost|win|won|broke|heart\w*|trembl\w*|tears|laugh\w*|fool\w*|great\w*",
    "حیران|حیرت|ناقابل یقین|محبت|پیار|عشق|نفرت|ڈر|خوف|خوفناک|غصہ|رو پڑا|رونا|آنسو|خوبصورت|خطرناک|طاقتور|ناممکن|اچانک|"
    "راز|سچ|جھوٹ|موت|مر گیا|مر گئے|زندہ|بدل دیا|بدل گئی|بدل دے|غلط|زبردست|شاندار|برباد|تباہ|کمال|دل|درد|دکھ|خوشی|جیت|ہار|ظلم",
    "hairan|hairat|naqabil e yaqeen|mohabbat|pyar|ishq|nafrat|dar|khauf|khaufnak|ghussa|ro para|rona|aansu|"
    "khoobsurat|khatarnak|taqatwar|namumkin|achanak|raaz|sach|jhoot|maut|mar gaya|zinda|badal diya|badal gayi|badal de|"
    "ghalat|zabardast|shandar|barbad|tabah|kamal|dil|dard|dukh|khushi|jeet|haar|zulm",
)
WEAK_START = Terms(
    r"and|but|so|or|because|which|that|then|also|um+|uh+|like|yeah|okay|ok|well|therefore|however|to|of|than|nor",
    "اور|لیکن|تو|کیونکہ|مگر|یا|کہ|جس|جو|جسے|جن|جنہیں|پھر|بلکہ|اس لئے|اس لیے|چنانچہ|جبکہ|حالانکہ|اچھا|ہاں",
    "aur|lekin|to|toh|kyunke|magar|ya|ke|jis|jo|jise|jin|phir|balke|is liye|chunanche|jabke|halanke|acha|haan",
    start=True,
)
# The viewer cannot know who or what is meant.
UNCLEAR_START = Terms(
    r"he|she|they|him|her|his|their|them|it|those|these|this|he's|she's|they're|it's",
    "اس نے|اس کو|اس کا|اس کی|اس کے|انہوں نے|ان کا|ان کی|ان کے|وہ|انہیں|اسے",
    "us ne|us ko|us ka|us ki|us ke|unhon ne|un ka|un ki|un ke|woh|unhein|usay",
    start=True,
)
FILLER = Terms(r"um+|uh+|erm|you know|i mean|kind of|sort of", "مطلب یہ کہ|یعنی کہ", "matlab ye ke|yani ke")
# Urdu sentences end with the verb, which helps because recognised Urdu often has no full stops.
URDU_END = re.compile(
    "(?:^|\\s)(?:ہے|ہیں|ہوں|ہو|تھا|تھی|تھے|تھیں|گا|گی|گے|گیا|گئی|گئے|دیا|لیا|کیا|کریں|کرو|چاہیے|چاہئے|نہیں|رہا|رہی|رہے)[^\\w]*$"
)
ROMAN_END = re.compile(
    r"(?:^|\s)(?:hai|hain|hoon|hun|ho|tha|thi|thay|the|ga|gi|gay|ge|gaya|gayi|gaye|diya|liya|kiya|karein|karo|chahiye|nahi|raha|"
    r"rahi|rahe)\W*$",
    re.I,
)


def urdu_sentence_end(text: Text) -> bool:
    return bool((text.urdu and URDU_END.search(text.urdu)) or (text.is_roman and ROMAN_END.search(text.plain)))


# Words that follow another word and so never begin a sentence. ("main/میں" is missing: it also means "I".)
_NEVER_FIRST = {
    urdu.normalize(w)
    for w in """کے کا کی کو سے پر نے تک والا والی والے ہے ہیں ہو ہوں ہوا ہوئی ہوئے تھا تھی تھے گا گی گے گیا گئی گئے جا جائے جائیں جاتا جاتی جاتے
    سکتا سکتی سکتے سکے سکیں رہا رہی رہے چکا چکی چکے دیا دی دیے لیا کریں کرتا کرتی کرتے کرنا چاہیے چاہئے""".split()
} | {
    urdu.roman_key(w)
    for w in "ka ki ko se ne tak wala wali wale hai hain tha thi thay ga gi gay sakta sakti sakte jata jati jate raha rahi rahe".split()
} - {"me"}  # fmt: skip


def cannot_open(word: str, following: str = "") -> bool:
    if urdu.has_urdu(word):
        if urdu.normalize(word) in ("کیا", "کی", "کیے") and urdu.normalize(following)[:2] in ("جا", "گی", "گئ"):
            return True  # "... is done", not the question word
        return re.sub(r"\W", "", urdu.normalize(word)) in _NEVER_FIRST
    return urdu.roman_key(word) in _NEVER_FIRST
