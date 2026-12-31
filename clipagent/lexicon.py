"""The words that make a moment interesting, in English, Urdu script and Roman Urdu.

Mixed speech ("Success ka secret kya hai?") is matched against all three lists at once. The Roman Urdu list is
used only for text recognised as Roman Urdu, because some of its words ("to", "is", "me") are English too.
"""

from __future__ import annotations

import re
from functools import cache

from . import urdu

_FIGURES = re.compile("[0-9\u06f0-\u06f9\u0660-\u0669][0-9\u06f0-\u06f9\u0660-\u0669,.]*[%\u066a]?")


class Terms:
    """One concept in three writings. `en` is a regular expression, the others are word lists split by '|'."""

    def __init__(
        self,
        en: str = "",
        ur: str = "",
        roman: str = "",
        *,
        start: bool = False,
        any_case: bool = True,
        figures: bool = False,
    ):
        lead = "^" if start else ""

        def build(options: list[str]) -> re.Pattern | None:
            options = [o for o in dict.fromkeys(options) if o]
            options.sort(key=len, reverse=True)
            return re.compile(rf"{lead}\b(?:{'|'.join(options)})(?!\w)") if options else None

        self.en = re.compile(rf"{lead}\b(?:{en})\b", re.I if any_case else 0) if en else None
        self.ur = build([re.escape(urdu.normalize(t.strip())) for t in ur.split("|")])
        self.roman = build([urdu.roman_keys(t) for t in roman.split("|")])
        self.figures = figures  # digits mean the same in every script

    def count(self, text: Text) -> int:
        total = len(self.en.findall(text.plain)) if self.en and text.latin else 0
        if text.urdu and self.ur:
            total += len(self.ur.findall(text.urdu))
        if text.roman and self.roman:
            total += len(self.roman.findall(text.roman))
        if self.figures:
            total += len(_FIGURES.findall(text.plain))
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
        "کامیابی|کامیاب|ناکامی|ناکام|محنت|خواب|خوابوں|ہمت|حوصلہ|ہار نہ|ہار نہیں|یقین|عادت|عادتیں|موٹیویشن|سکسیس|منزل|جذبہ|کامیابیاں|کامیاب ہونا|کوشش|لگن|ڈسپلن|مقصد|خود اعتمادی|فیل|فیلئیر",
        "kamyabi|kamyab|nakami|nakam|mehnat|khwab|khwabon|himmat|hosla|haar nahi|haar mat|yaqeen|adat|manzil|jazba|koshish|lagan|maqsad|khud aitmadi|fail",
    ),
    "comedy": (
        r"funny|hilarious|jokes?|laugh\w*|awkward|ridiculous|prank\w*|embarrass\w*|comedy|comedian",
        "مزاحیہ|لطیفہ|لطیفے|ہنسی|ہنس|ہنسنا|مذاق|مزاق|کامیڈی|قہقہہ",
        "mazahiya|lateefa|lateefay|hansi|hans|hansna|mazak|mazaq|comedy|qehqaha",
    ),
    "education": (
        r"learn\w*|explain\w*|science|scientists?|research\w*|stud(?:y|ies|ied)|experiments?|brain|teach\w*|"
        r"students?|universit\w*|colleges?|professors?|education\w*",
        "تعلیم|علم|سیکھنا|سیکھیں|سیکھو|سیکھ|پڑھائی|استاد|طالب علم|سائنس|سائنسدان|تحقیق|یونیورسٹی|سکول|اسکول|کتاب|کتابیں|کالج|پروفیسر|طلبہ|طلباء|ماہرین|سائنسدانوں|سائنس دان|مطالعہ|تجربہ|دماغ|سیکھا|سیکھنے|سکھایا|پڑھنا|تعلیمی",
        "taleem|ilm|seekhna|seekhein|seekho|seekh|parhai|ustad|science|tehqeeq|university|kitab|college|professor|taleemi|mutalia|tajurba|dimagh|seekha|seekhne|sikhaya|parhna",
    ),
    "technology": (
        r"artificial intelligence|software|computers?|coding|robots?|algorithms?|internet|programm(?:er|ers|ing)|"
        r"technolog\w*|smartphones?|chatgpt|gadgets?",
        "ٹیکنالوجی|کمپیوٹر|سافٹ ویئر|انٹرنیٹ|موبائل|روبوٹ|مصنوعی ذہانت|کوڈنگ|ایپ|ویب سائٹ|سمارٹ فون|اسمارٹ فون|موبائل فون|چیٹ جی پی ٹی|پروگرامنگ|ڈیجیٹل|آن لائن|اے آئی",
        "technology|computer|software|internet|mobile|robot|coding|app|website",
    ),
    "business": (
        r"money|business\w*|invest\w*|customers?|marketing|sales|profits?|income|millionaires?|billionaires?|"
        r"entrepreneur\w*|salary|wealth\w*|rich|tax(?:es|ation|payers?)?|loans?|budgets?|accountants?|audits?",
        "کاروبار|بزنس|پیسہ|پیسے|پیسا|سرمایہ|سرمایہ کاری|منافع|گاہک|کمائی|آمدنی|تجارت|نوکری|تنخواہ|روپے|مارکیٹنگ|تجارتی|معیشت|معاشی|دولت|امیر|فروخت|انکم|ٹیکس|قرض|قرضہ|بجٹ|آڈٹ|بزنس مین|سیلز|پرافٹ|انویسٹ|انویسٹمنٹ|کسٹمر",
        "karobar|business|paisa|paise|paisay|sarmaya|munafa|gahak|kamai|amdani|tijarat|naukri|tankhwah|rupay|marketing|maeeshat|daulat|ameer|farokht|income|tax|qarz|qarza|budget|audit|sales|profit|invest|investment|customer",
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
        "صحت|نیند|ورزش|خوراک|ڈاکٹر|بیماری|علاج|دوا|دوائی|ڈپریشن|وزن|طبی|مریض|بیماریاں|ادویات|ہسپتال|وائرس|ذہنی دباؤ|ٹینشن|انزائٹی|جسمانی",
        "sehat|neend|warzish|khoraak|doctor|beemari|ilaaj|dawa|dawai|depression|wazan",
    ),
    "sports": (
        r"goals? scored|championship|football\w*|cricket\w*|basketball|tennis|olympic\w*|athletes?|world cup|"
        r"tournaments?|stadium|wickets?",
        "کرکٹ|فٹبال|فٹ بال|کھلاڑی|کھلاڑیوں|میچ|ورلڈ کپ|ٹورنامنٹ|وکٹ|ہاکی|چھکا|کھیل|کھیلوں|ٹیم|چیمپئن|چیمپئن شپ|اولمپک|اولمپکس|سٹیڈیم|اسٹیڈیم|گول|ریس|کوچ",
        "cricket|football|khilari|khilariyon|match|world cup|tournament|wicket|hockey|chakka",
    ),
    "entertainment": (
        r"movies?|films?|music|songs?|actors?|actress\w*|celebrit\w*|concerts?|album|netflix|hollywood|bollywood|"
        r"singers?",
        "فلم|فلمیں|گانا|گانے|موسیقی|اداکار|اداکارہ|گلوکار|ڈرامہ|ڈرامے|فلموں|گانوں|موسیقار|کنسرٹ|البم|مشہور|سٹیج|شو",
        "film|filmein|gana|gane|mausiqi|adakar|adakara|gulukar|drama|dramay",
    ),
}
_HINTS: dict[str, Terms] = {
    "motivation": Terms(r"goals?|believe|win|strong|try", "مضبوط|جیت", "mazboot|jeet"),
    "education": Terms(r"history|facts?|school|books?|knowledge|lessons?", "سبق|سوال", "sabaq|sawal"),
    "technology": Terms(
        r"apps?|phones?|data|code|online|digital|machines?|startups?",
        "فون|ڈیٹا|مشین|مشینیں|کوڈ|سٹارٹ اپ",
        "phone|data|machine|code",
    ),
    "business": Terms(
        r"company|companies|sell\w*|sold|price\w*|market|dollars?|millions?|billions?|store|bank",
        "کمپنی|کمپنیاں|کمپنیوں|بیچنا|بیچ|خرید|خریدنا|قیمت|قیمتیں|مارکیٹ|بازار|ڈالر|ڈالرز|لاکھ|کروڑ|ملین|بلین|دکان|بینک",
        "company|bechna|bech|khareed|khareedna|qeemat|market|bazar|dollar|lakh|crore|dukan|bank",
    ),
    "story": Terms(r"suddenly|happened|the moment|remember", "اچانک", "achanak"),
    "health": Terms(
        r"food|stress|body|weight|pain|sick", "کھانا|جسم|درد|بیمار|غذا", "khana|jism|dard|bimar|ghiza"
    ),
    "sports": Terms(
        r"games?|teams?|match|players?|coach\w*|training|race", "گیم|ٹریننگ|مقابلہ", "game|team|muqabla"
    ),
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
            "راز|سچ|حقیقت|غلطی|غلطیاں|غلطیوں|سب سے بڑا|سب سے بڑی|سب سے بڑے|سب سے اہم|سب سے اچھا|سب سے اچھی|سب سے برا|سب سے بری|سب سے بدترین|اہم ترین|عظیم ترین|بدترین|اصل وجہ|اصل مسئلہ|بہترین|سیکرٹ|مسٹیک|مسٹیکس|بیسٹ",
            "raaz|sach|haqeeqat|ghalti|ghaltiyan|ghaltiyon|sab se bara|sab se bari|sab se baray|sab se ahem|sab se acha|sab se achi|sab se bura|sab se buri|ahem tareen|azeem tareen|badtareen|asal wajah|asal masla|behtareen",
        ),
        0.5,
        "strong claim",
    ),
    (
        Terms(
            r"what if|imagine|did you know|have you ever|guess what|listen|let me tell you",
            "کیا آپ جانتے ہیں|کیا آپ کو پتا ہے|کیا آپ کو معلوم ہے|کیا آپ نے کبھی|سوچیں|سوچیے|ذرا سوچیں|سنیں|تصور کریں|"
            "کیا ہوگا اگر|میں آپ کو بتاتا ہوں|میں آپ کو بتاتی ہوں|یاد رکھیں|یاد رکھو|یاد رکھیے|ذرا سوچو|سنو|دیکھیں|دیکھو|پتا ہے|کیا تم جانتے ہو|کیا تمہیں پتا ہے",
            "kya aap jante hain|kya aap ko pata hai|kya aap ko maloom hai|kya aap ne kabhi|sochein|sochiye|zara socho|"
            "sunein|suno|tasawwur karein|kya hoga agar|main aap ko batata hoon|main aap ko batati hoon|yaad rakhein|yaad rakho|dekhein|dekho|pata hai|kya tum jante ho",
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
    (Terms(r"you|your|you're", "آپ|تم|تمہیں|تمہارا|تمہاری|تمہارے", "aap|tum|tumhein|tumhara|tumhari"), 0.2,
     "speaks to the viewer"),
    (
        Terms(
            r"two|three|four|five|ten|hundreds?|thousands?|millions?|billions?|percent",
            "دو|دونوں|تین|تینوں|چار|چاروں|پانچ|دس|سو|سینکڑوں|ہزار|ہزاروں|لاکھ|لاکھوں|کروڑ|کروڑوں|ارب|اربوں|ملین|بلین|فیصد|پرسنٹ",
            "do|dono|teen|teeno|char|charo|paanch|das|senkron|hazar|hazaron|lakh|lakhon|crore|croron|arab|feesad|percent",
            figures=True,
        ),
        0.25,
        "uses a number",
    ),
    (
        Terms(
            r"stop|don't|never|always|everyone|everything",
            "کبھی|ہمیشہ|مت|ہر کوئی|ہر شخص|ہر ایک|سب کچھ|سب لوگ|بند کرو|بند کریں|چھوڑ دو|چھوڑ دیں",
            "kabhi|hamesha|mat karein|mat karo|mat kijiye|har koi|har shakhs|har aik|sab kuch|sab log|band karo|band karein|chor do|chor dein",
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
    "راز|سچ|جھوٹ|موت|مر گیا|مر گئے|زندہ|بدل دیا|بدل گئی|بدل دے|غلط|زبردست|شاندار|برباد|تباہ|تباہی|کمال|دل|درد|دکھ|خوشی|خوشیاں|جیت|ہار|ظلم|"
    "عظیم|بدترین|پریشان|پریشانی|مرنا|قتل|کھو دیا|کھو دی|جیتا|جیتی|جیتنے|ہارا|دھوکہ|دھوکا|شرم|افسوس|پاگل|حیران کن|"
    "چیخ|رو رہا|رو رہی|مسکراہٹ|مایوس|امیزنگ|پرفیکٹ|شاکنگ|پاورفل|واؤ",
    "hairan|hairat|naqabil e yaqeen|mohabbat|pyar|ishq|nafrat|dar|khauf|khaufnak|ghussa|ro para|rona|aansu|"
    "khoobsurat|khatarnak|taqatwar|namumkin|achanak|raaz|sach|jhoot|maut|mar gaya|zinda|badal diya|badal gayi|badal de|"
    "ghalat|zabardast|shandar|barbad|tabah|kamal|dil|dard|dukh|khushi|jeet|haar|zulm|"
    "azeem|badtareen|pareshan|pareshani|qatal|kho diya|dhoka|sharam|afsos|pagal|mayoos|tabahi",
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
# `_VERBS` nearly always end a sentence, also without a pause. `_LIGHT_VERBS` do so when the speaker pauses there.
_VERBS = (
    "ہے|ہیں|ہوں|تھا|تھی|تھے|تھیں|گا|گی|گے|ہوگا|ہوگی|ہوگئے|ہونگے|گیا|گئی|گئے|چاہیے|چاہئے|چاہیئے|کیجیے|کیجئے|کیجیئے|دیجیے|دیجئے|لیجیے|لیجئے",
    "hai|hain|hoon|hun|tha|thi|thay|the|ga|gi|gay|ge|hoga|hogi|honge|gaya|gayi|gaye|chahiye|chahiyay|kijiye|dijiye|lijiye",
)
_LIGHT_VERBS = (
    "ہو|ہوا|ہوئی|ہوئے|دیا|دی|دیے|دئیے|لیا|لی|کیا|کریں|کرو|کرے|کرنا|نہیں|رہا|رہی|رہے|رہیں|جائے|جائیں|جاؤ|جاتا|جاتی|جاتے|دے|دیں|دو|لے|لیں|لو|"
    "آیا|آئی|آئے|آئیں|سکے|سکیں|سکتا|سکتی|سکتے|چکا|چکی|چکے|رکھے|رکھیں|رکھو|رکھا|رکھی|کہا|بتایا|پڑا|پڑی|پڑے|بنا|بنی|بنے|ملا|ملی|ملے|"
    "دیکھیں|دیکھو|سوچیں|سوچو|بنائیں|چلیں|چلو",
    "ho|hua|hui|huay|hue|diya|di|diye|liya|li|kiya|karein|karo|kare|karna|nahi|nahin|raha|rahi|rahe|jaye|jayein|jao|jata|jati|jate|dein|"
    "lein|lo|aya|ayi|aye|sake|sakein|sakta|sakti|sakte|chuka|chuki|chuke|rakhein|rakho|rakha|kaha|bataya|para|bana|mila|dekhein|dekho|"
    "sochein|socho|banayein|chalein|chalo",
)


def _ending(urdu_words: str, roman_words: str) -> tuple[re.Pattern, re.Pattern]:
    return (
        re.compile(rf"(?:^|\s)(?:{urdu_words})[^\w]*$"),
        re.compile(rf"(?:^|\s)(?:{roman_words})\W*$", re.I),
    )


_FIRM_END = _ending(*_VERBS)
_ANY_END = _ending(*("|".join(pair) for pair in zip(_VERBS, _LIGHT_VERBS, strict=True)))


def urdu_sentence_end(text: Text, firm: bool = False) -> bool:
    """Does it end with a closing verb? `firm`: with one that closes a sentence even when no pause follows."""
    in_urdu, in_roman = _FIRM_END if firm else _ANY_END
    return bool((text.urdu and in_urdu.search(text.urdu)) or (text.is_roman and in_roman.search(text.plain)))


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


# After these the same sentence goes on: "... hai ke", "agar ... hai to", "the man who".
_CARRY_ON = {urdu.normalize(w) for w in "کہ تو تاکہ جو جس جن جسے جنہیں یا".split()} | {
    urdu.roman_key(w) for w in "ke to taake jo jis jin jise ya".split()
}


def carries_on(word: str) -> bool:
    if urdu.has_urdu(word):
        return re.sub(r"\W", "", urdu.normalize(word)) in _CARRY_ON
    return urdu.roman_key(word) in _CARRY_ON


# English written without full stops: words that never end a sentence, and words that often begin one.
_UNFINISHED = re.compile(
    r"(?i)^(?:a|an|the|of|to|and|or|but|in|on|at|for|with|from|by|as|if|that|than|because|so|my|your|his|her|its|our|"
    r"their|is|are|was|were|be|been|am|i|i'm|you're|we're|they're|he's|she's|it's|have|has|had|will|would|can|could|"
    r"should|do|does|did|don't|didn't|very|not|into|about|which|who|when|while|where|what|how|like|just)\W*$"
)
_OPENERS = re.compile(
    r"(?i)^(?:so|and|but|now|then|well|i|i'm|i've|we|we're|you|you're|he|she|they|it's|there|there's|this|that's|these|what|"
    r"how|why|if|when|because|let|let's|don't|never|always|imagine|today|look|listen|remember|everyone|nobody|people|my)$"
)


def unfinished(word: str) -> bool:
    return bool(_UNFINISHED.search(word))


def often_opens(word: str) -> bool:
    return bool(_OPENERS.search(word))
