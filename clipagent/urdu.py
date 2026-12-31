"""Urdu, Roman Urdu and mixed Urdu-English text.

Three problems are solved here:
  * Urdu letters have several look-alike codes, so words are brought to one form before they are compared.
  * Roman Urdu has no fixed spelling (bahut, bohat, bohot). `roman_key` maps common variants to one key.
  * Romanising Urdu script. Urdu does not write short vowels, so this needs a dictionary. Words outside it are
    spelled by rules and can look odd.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from functools import lru_cache

ARABIC = "\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufeff"
_LETTER = re.compile(rf"[{ARABIC}]")
_MARKS = re.compile("[\u064b-\u065f\u0670\u0640\u200b-\u200f\u06d6-\u06ed]")
_SAME = str.maketrans(
    {"ي": "ی", "ى": "ی", "ك": "ک", "ه": "ہ", "ة": "ہ", "ۃ": "ہ", "أ": "ا", "إ": "ا", "ۓ": "ئے", "ۂ": "ہ"}
)


@lru_cache(maxsize=50_000)
def normalize(text: str) -> str:
    """One spelling for each Urdu word: no vowel marks, no Arabic look-alike letters."""
    return _MARKS.sub("", text).translate(_SAME).replace("ا\u0653", "آ")


def has_urdu(text: str) -> bool:
    return bool(_LETTER.search(text))


_ALIASES = {
    alias: key
    for key, aliases in {
        "bohot": "bahut bohat bahot buhat buhut boht bht bohut",
        "nahi": "nahin nai nhi nahee nahien",
        "kyu": "kyun kiun kyon kiu kyoon kiyun kun",
        "kya": "kia kiya",
        "hai": "hay hei he hain hein",
        "me": "mein main mei may men",
        "ye": "yeh yah",
        "vo": "voh vuh",
        "ek": "aik eik",
        "zyada": "ziada ziyada zyda",
        "zindagi": "zindgi zindigi",
        "aj": "aaj",
        "tha": "tah",
        "pehle": "pahle pehlay pahlay",
        "pehli": "pahli pahle",
        "kamyabi": "kamiyabi kamyaabi",
        "keh": "kah",
    }.items()
    for alias in aliases.split()
}


@lru_cache(maxsize=50_000)
def roman_key(word: str) -> str:
    """The same key for the usual ways of spelling one Roman Urdu word."""
    word = re.sub(r"[^a-z]", "", word.lower())
    if word in _ALIASES:
        return _ALIASES[word]
    word = word.replace("ee", "i").replace("oo", "u").replace("ph", "f").replace("w", "v").replace("q", "k")
    word = word.replace("ay", "e") if word.endswith("ay") and len(word) > 3 else word
    word = re.sub(r"(.)\1+", r"\1", word)  # aa, tt, ...
    if len(word) > 4 and re.search(r"[aeiou]n$", word):
        word = word[:-1]  # nasal endings: batain, batein, logon
    return _ALIASES.get(word, word)


def roman_keys(text: str) -> str:
    return " ".join(filter(None, (roman_key(w) for w in re.findall(r"[A-Za-z']+", text))))


# Words that are frequent in Roman Urdu and hardly ever appear in English.
_MARKERS = (
    {
        roman_key(w)
        for w in """hai nahi kya aur yeh woh ka ki ke ko mein se bhi kyun kaise tha thi hum aap apna apne apni raha rahe
    rahi karna karo karte karta karti kar kuch bohat lekin agar jab tab phir sab log logon wala wale wali hota hoti
    hote gaya gaye gayi diya liye liya mujhe tumhe usne isne unhon koi zindagi baat ek sirf magar kyunke matlab""".split()
    }
    - {"me", "se", "log", "ka", "ki"}
)


def is_roman_urdu(text: str) -> bool:
    """True when Latin text is mostly Roman Urdu, also when English words are mixed in."""
    keys = roman_keys(text).split()
    if len(keys) < 4:
        return False
    hits = sum(k in _MARKERS for k in keys)
    return hits >= 2 and hits / len(keys) >= 0.15


# ---------------------------------------------------------------------------------------------------------------
# Urdu script to Roman Urdu

_WORDS = """
کے ke کی ki ہے hai میں mein سے se اور aur ہیں hain کو ko کا ka پر par اس is ایک aik کہ ke نے ne یہ yeh کیا kya یا ya
کرنے karne وہ woh بھی bhi جو jo نہیں nahi ان un طور tor ہو ho زیادہ zyada تھا tha کر kar آپ aap لئے liye لیے liye گیا gaya
بہت bohat کرتے karte بعد baad تک tak جس jis والے wale ساتھ sath کسی kisi تھے the اپنے apne کیلئے keliye تو to جاتا jata
تھی thi لیکن lekin اپنی apni کرنا karna ہوئے hue کم kam کچھ kuch ہوتا hota ہی hi ہوتی hoti استعمال istemal جب jab
وقت waqt ہونے hone کہا kaha اگر agar گئے gaye طرح tarah سب sab لوگوں logon والی wali وجہ wajah سکتے sakte دیا diya
پاس paas مختلف mukhtalif عام aam سفر safar کوئی koi ہوتے hote اسے ise حاصل hasil سکتا sakta پہلے pehle رہے rahe
کریں karein جا ja گئی gayi جانے jane کرتا karta ملک mulk کام kaam بات baat دوسرے doosre جہاں jahan جائے jaye دیگر deegar
غیر ghair تقریبا taqreeban دو do صرف sirf انہوں unhon ہوا hua نہ na شامل shamil جن jin تمام tamam کرتی karti اکثر aksar
لوگ log سال saal جیسے jaise پیش pesh جاتی jati گا ga ضرورت zaroorat ہر har موجود maujood ذریعہ zariya دی di گے ge
طرف taraf پانی pani دونوں dono اب ab کیے kiye قابل qabil دوران dauran ہوئی hui جگہ jagah ہوں hoon سی si کوشش koshish
رہا raha موسم mausam ہم hum حصہ hissa گی gi دنیا duniya ایسی aisi شروع shuru بغیر baghair دوسری doosri اہم ahem شہر shehar
جنگ jang ایسے aise دور daur والا wala ہوگا hoga چاہئے chahiye چاہیے chahiye اسی isi آج aaj واپس wapas انہیں unhein
زمین zameen لیا liya یہاں yahan جاتے jate کبھی kabhi خود khud دن din سکتی sakti خاص khas نام naam رفتار raftar عمل amal
پیدا paida بڑے bare قائم qaim خلاف khilaf تم tum پہلی pehli نظام nizam رات raat چند chand جسے jise مدد madad جاری jari
کافی kafi حد had زبان zuban لے le چھوٹے chote آنے aane بنیادی bunyadi مزید mazeed شخص shakhs آئی aayi بند band
رکھنے rakhne بڑی bari گھر ghar بن ban کئی kai کیوں kyun ہونا hona پھر phir چھوٹی choti بارے bare قسم qisam بے be
درمیان darmiyan بعض baaz کرے kare رہی rahi بار baar مشکل mushkil بنا bana بڑا bara بہترین behtareen بچوں bachon
باہر bahar مطلب matlab الگ alag نئے naye حالانکہ halanke وہاں wahan دوبارہ dobara شاید shayad تعداد tadad تیار tayyar
اوپر upar جدید jadeed بہتر behtar چاہتے chahte قریب qareeb دینے dene شکل shakal آسان aasan ممکن mumkin روز roz ہاتھ hath
آیا aaya حالت halat لینے lene اندر andar دے de مگر magar طریقہ tareeqa مکمل mukammal کیونکہ kyunke جائیں jayein
نقصان nuqsan قانون qanoon نظر nazar تاریخ tareekh تین teen بتایا bataya روشنی roshni بچے bache خیال khayal معلوم maloom
مقصد maqsad ہوگی hogi اصل asal محض mehez کہتے kehte چیز cheez چیزیں cheezein آخر akhir اجازت ijazat گرم garam
میرا mera میری meri میرے mere مجھے mujhe ہمارا hamara ہماری hamari ہمارے hamare ہمیں humein آپکا aapka آپکی aapki آپکے aapke
تمہارا tumhara تمہیں tumhein تمہاری tumhari کون kaun کب kab کہاں kahan کیسے kaise کتنا kitna کتنے kitne کتنی kitni اتنا itna
راز raaz سچ sach حقیقت haqeeqat غلطی ghalti غلطیاں ghaltiyan کامیابی kamyabi کامیاب kamyab ناکامی nakami ناکام nakam
زندگی zindagi موت maut محنت mehnat خواب khwab خوابوں khwabon ہمت himmat یقین yaqeen ہار haar جیت jeet مانیں manein
ماننا manna مانو mano سوچ soch سوچیں sochein سوچیے sochiye جانتے jante جانتا janta بتاتا batata بتائیں batayein بتاؤں bataun
سنیں sunein دیکھیں dekhein دیکھو dekho یاد yaad محبت mohabbat پیار pyar ڈر dar خوف khauf دل dil درد dard خوشی khushi
خوش khush غصہ ghussa آنسو aansu پیسہ paisa پیسے paise کاروبار karobar نوکری naukri پڑھائی parhai استاد ustaad علم ilm
تعلیم taleem سیکھیں seekhein سیکھنا seekhna کھیل khel کھلاڑی khilari صحت sehat نیند neend کھانا khana ڈاکٹر doctor
ماں maa باپ baap والد walid والدہ walida بھائی bhai بہن behan دوست dost اللہ Allah شکریہ shukriya اچھا acha اچھی achi
اچھے ache برا bura نیا naya نئی nayi پرانا purana ہمیشہ hamesha اچانک achanak ہزار hazar لاکھ lakh کروڑ crore سو so
چار char پانچ paanch چھ chay سات saat آٹھ aath نو nau دس das مرتبہ martaba دفعہ dafa لوگو logo انسان insan انسانی insani
حقوق huqooq آزادی azadi حق haq عزت izzat بدل badal بدلنا badalna سکتی sakti رکھیں rakhein چھوڑ chor گیں gein ہوگیا hogaya
ٹیکنالوجی technology بزنس business کمپیوٹر computer موبائل mobile فون phone انٹرنیٹ internet ویڈیو video ویڈیوز videos
چینل channel یوٹیوب YouTube سبسکرائب subscribe لائک like شیئر share کمنٹ comment آن on لائن line آف off ایپ app
سافٹ soft ویئر ware کوڈ code کوڈنگ coding ڈیٹا data روبوٹ robot پلان plan گول goal سکسیس success موٹیویشن motivation
مائنڈ mind سیٹ set لائف life ٹائم time آفس office کمپنی company مارکیٹ market مارکیٹنگ marketing کسٹمر customer
پراڈکٹ product سیل sale ٹیم team میچ match کرکٹ cricket فٹ foot بال ball فلم film میوزک music سٹوری story کہانی kahani
نمبر number فرصت fursat علاوہ ilawa مقررہ muqarrara تنخواہ tankhwah گھنٹوں ghanton گھنٹے ghante ملکوں mulkon حکومت hukumat
ممالک mumalik افراد afrad کار car جانب janib میل meel فی fi کردہ karda تعمیر tameer سطح satah متعدد mutaddid جہاز jahaz صدی sadi
لینڈ land علاقوں ilaqon علاقے ilaqe علاقہ ilaqa قبل qabl مقامات maqamat رکھتے rakhte قدیم qadeem امریکی Amriki شمالی shumali
جنوبی junoobi مشرقی mashriqi مغربی maghribi مطابق mutabiq میٹر meter طویل taweel برف baraf اگرچہ agarche متعلق mutaliq
واقع waqe مقامی maqami بین bain ہوائی hawai فراہم faraham ذریعے zariye نقل naqal جانوروں janwaron متاثر mutasir ترین tareen
طوفان toofan ویب web ویں wein حالانکہ halanke قیام qiyam قانونی qanooni ظاہر zahir مخصوص makhsoos تہذیب tehzeeb سمندر samandar
پولیس police سائٹ site ملین million بین‌الاقوامی bainulaqwami سبب sabab ثقافت saqafat حصے hisse دریافت daryaft نسبت nisbat عموما umooman
مسافر musafir اسلام Islam جزیرہ jazeera جزیرے jazeere سماعت samaat رائے raaye پوچھا poocha پوچھی poochi واقعی waqai سن sun
سکون sukoon ساحل sahil افریقہ Africa بھارت Bharat ہندوستان Hindustan امریکہ Amrika لاہور Lahore کراچی Karachi اسلام‌آباد Islamabad
قسمت qismat صبر sabar شکر shukar دعا dua نماز namaz قرآن Quran نبی nabi رسول rasool دین deen ایمان iman گناہ gunah معاف maaf معافی maafi
حوصلہ hosla جذبہ jazba منزل manzil راستہ rasta راستے raaste قدم qadam فیصلہ faisla فیصلے faisle موقع mauqa تجربہ tajurba عادت aadat
عادتیں aadatein نفرت nafrat عشق ishq جھوٹ jhoot ظلم zulm دکھ dukh سکھ sukh پریشان pareshan پریشانی pareshani مسئلہ masla مسئلے masle
حل hal سوال sawal جواب jawab وعدہ wada دھوکہ dhoka بھروسہ bharosa اعتماد etemad طاقت taqat کمزور kamzor مضبوط mazboot امیر ameer غریب ghareeb
غربت ghurbat دولت daulat قیمت qeemat سستا sasta مہنگا mehnga خرید khareed بیچ bech منافع munafa سرمایہ sarmaya کمائی kamai کمانا kamana
لڑکا larka لڑکی larki عورت aurat مرد mard بیٹا beta بیٹی beti بیوی biwi شوہر shohar خاندان khandan شادی shaadi پیدائش paidaish
جسم jism دماغ dimagh آنکھ aankh آنکھیں aankhein ورزش warzish بیماری beemari بیمار beemar علاج ilaaj دوا dawa وزن wazan خوراک khoraak
صبح subah شام sham کل kal پرسوں parson ہفتہ hafta ہفتے hafte مہینہ mahina مہینے mahine گھنٹہ ghanta منٹ minute لمحہ lamha
کریں karein کرو karo کروں karun گیں gein ہوتیں hoteen تھیں theen رہتے rehte رہتا rehta رہنا rehna رہنے rehne چلا chala چلو chalo چلتے chalte
چلیں chalein آؤ aao آتا aata آتی aati آتے aate آنا aana جانا jana ملتا milta ملتی milti ملتے milte ملا mila ملے mile ملنا milna ملنے milne
کھو kho کھونا khona بنتا banta بننا banna بنانا banana بنائیں banayein بنایا banaya سمجھ samajh سمجھنا samajhna سمجھتے samajhte پوچھو poocho
بولو bolo بولا bola بولنا bolna کہو kaho کہنا kehna کہتا kehta سنا suna سنو suno لکھا likha پڑھ parh پڑھنا parhna لگتا lagta لگا laga لگے lage
چاہتا chahta چاہتی chahti چاہے chahe مانا mana مانتا manta مانتے mante بتا bata بتاؤ batao اٹھ uth بیٹھ baith کھڑا khara سو so
اسکول school سکول school کالج college یونیورسٹی university کلاس class ٹیسٹ test انگلش English اردو Urdu پاکستان Pakistan
"""
_tokens = _WORDS.split()
DICTIONARY = {normalize(a): b for a, b in zip(_tokens[::2], _tokens[1::2], strict=True)}

_CONSONANTS = {
    "ب": "b", "پ": "p", "ت": "t", "ٹ": "t", "ث": "s", "ج": "j", "چ": "ch", "ح": "h", "خ": "kh", "د": "d", "ڈ": "d",
    "ذ": "z", "ر": "r", "ڑ": "r", "ز": "z", "ژ": "zh", "س": "s", "ش": "sh", "ص": "s", "ض": "z", "ط": "t", "ظ": "z",
    "غ": "gh", "ف": "f", "ق": "q", "ک": "k", "گ": "g", "ل": "l", "م": "m", "ن": "n", "ہ": "h",
}  # fmt: skip
_PUNCTUATION = str.maketrans(
    {"۔": ".", "؟": "?", "،": ",", "؛": ";", "٪": "%"} | {chr(0x6F0 + i): str(i) for i in range(10)}
)


def _by_rules(word: str) -> str:
    out: list[str] = []
    after_consonant = False
    for i, letter in enumerate(word):
        last, first = i == len(word) - 1, i == 0
        if letter == "ھ":  # aspiration belongs to the consonant before it
            out.append("h")
            continue
        if letter == "ں":
            out.append("n")
            after_consonant = False
        elif letter == "ہ" and last and after_consonant:
            out.append("a")  # silent h, as in hissa
        elif letter in _CONSONANTS:
            if after_consonant:
                out.append("a")  # the unwritten short vowel; often right, sometimes i or u
            out.append(_CONSONANTS[letter])
            after_consonant = True
        else:
            if letter == "ا":
                out.append("a")
            elif letter == "آ":
                out.append("aa")
            elif letter in "وؤ":
                out.append("w" if first else "o")
                after_consonant = first
                continue
            elif letter == "ی":
                out.append("y" if first else "i" if last or after_consonant else "y")
            elif letter == "ے":
                out.append("e")
            elif letter == "ع":
                out.append("a" if first else "")
            after_consonant = False
    return "".join(out)


def romanize_word(word: str) -> str:
    """Romanise one word and keep the punctuation around it. Latin words are returned unchanged."""
    if not has_urdu(word):
        return word
    word = normalize(word).translate(_PUNCTUATION)
    return re.sub(rf"[{ARABIC}]+", lambda m: DICTIONARY.get(m[0]) or _by_rules(m[0]), word)


def known_share(words: Iterable[str]) -> float:
    """How much of a text the dictionary covers: the rest is guessed by rules."""
    urdu = [normalize(m) for w in words for m in re.findall(rf"[{ARABIC}]+", w.translate(_PUNCTUATION))]
    return sum(w in DICTIONARY for w in urdu) / len(urdu) if urdu else 1.0
