import contextlib
from datetime import datetime, timedelta, timezone
import difflib
import gzip
import io
import json
import os
import re
import shutil
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

M3U_URL = os.environ.get("M3U_URL", "").strip()
EPG_PRIMARY_SOURCE = "https://epgshare01.online/epgshare01/epg_ripper_ALL_SOURCES1.xml.gz"
OUTPUT_FILE = "epg.xml.gz"
REPORT_FILE = "epg_report.txt"
CUSTOM_MAP_FILE = "custom_map.json"
MAX_OUTPUT_MB = 95.0
IO_BUFFER_BYTES = 1024 * 1024
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Täydentävät open-epg.com-lähteet (ladataan vain, jos kyseisestä maasta puuttuu taso 1–4 osumia)
OPEN_EPG_SOURCES = {
    "fi": "https://www.open-epg.com/files/finland.xml.gz",
    "se": "https://www.open-epg.com/files/sweden.xml.gz",
    "no": "https://www.open-epg.com/files/norway.xml.gz",
    "dk": "https://www.open-epg.com/files/denmark.xml.gz",
    "is": "https://www.open-epg.com/files/iceland.xml.gz",
    "uk": "https://www.open-epg.com/files/unitedkingdom.xml.gz",
    "us": "https://www.open-epg.com/files/unitedstates.xml.gz",
    "ca": "https://www.open-epg.com/files/canada.xml.gz",
    "de": "https://www.open-epg.com/files/germany.xml.gz",
    "fr": "https://www.open-epg.com/files/france.xml.gz",
    "it": "https://www.open-epg.com/files/italy.xml.gz",
    "nl": "https://www.open-epg.com/files/netherlands.xml.gz",
    "be": "https://www.open-epg.com/files/belgium.xml.gz",
    "at": "https://www.open-epg.com/files/austria.xml.gz",
    "ch": "https://www.open-epg.com/files/switzerland.xml.gz",
    "pl": "https://www.open-epg.com/files/poland.xml.gz",
    "ee": "https://www.open-epg.com/files/estonia.xml.gz",
    "lv": "https://www.open-epg.com/files/latvia.xml.gz",
    "lt": "https://www.open-epg.com/files/lithuania.xml.gz",
    "cz": "https://www.open-epg.com/files/czech.xml.gz",
    "sk": "https://www.open-epg.com/files/slovakia.xml.gz",
    "hu": "https://www.open-epg.com/files/hungary.xml.gz",
    "hr": "https://www.open-epg.com/files/croatia.xml.gz",
    "si": "https://www.open-epg.com/files/slovenia.xml.gz",
    "mk": "https://www.open-epg.com/files/macedonia.xml.gz",
    "cy": "https://www.open-epg.com/files/cyprus.xml.gz",
    "ru": "https://www.open-epg.com/files/russia.xml.gz",
    "ae": "https://www.open-epg.com/files/uae.xml.gz",
    "il": "https://www.open-epg.com/files/israel.xml.gz",
    "in": "https://www.open-epg.com/files/india.xml.gz",
    "nz": "https://www.open-epg.com/files/newzealand.xml.gz",
}

# Maatunnukset -> 2-kirjaiminen maakoodi (HUOM: 'sv' on El Salvador, EI Ruotsi)
COUNTRY_ALIASES = {
    "fi": "fi", "fin": "fi", "finland": "fi", "suomi": "fi",
    "se": "se", "swe": "se", "sweden": "se", "sverige": "se",
    "no": "no", "nor": "no", "norway": "no", "norge": "no",
    "dk": "dk", "den": "dk", "dnk": "dk", "denmark": "dk", "danmark": "dk",
    "is": "is", "isl": "is", "iceland": "is",
    "uk": "uk", "gb": "uk", "gbr": "uk", "united kingdom": "uk", "england": "uk",
    "ie": "ie", "irl": "ie", "ireland": "ie",
    "us": "us", "usa": "us", "united states": "us",
    "ca": "ca", "can": "ca", "canada": "ca", "qc": "ca",
    "au": "au", "aus": "au", "australia": "au",
    "nz": "nz", "nzl": "nz", "new zealand": "nz",
    "de": "de", "ger": "de", "deu": "de", "germany": "de", "deutschland": "de",
    "fr": "fr", "fra": "fr", "fre": "fr", "france": "fr",
    "es": "es", "esp": "es", "spa": "es", "spain": "es", "espana": "es",
    "it": "it", "ita": "it", "italy": "it", "italia": "it",
    "nl": "nl", "nld": "nl", "ned": "nl", "netherlands": "nl", "holland": "nl",
    "be": "be", "bel": "be", "belgium": "be", "belgie": "be",
    "pl": "pl", "pol": "pl", "poland": "pl", "polska": "pl",
    "pt": "pt", "prt": "pt", "por": "pt", "portugal": "pt",
    "at": "at", "aut": "at", "austria": "at",
    "ch": "ch", "che": "ch", "sui": "ch", "switzerland": "ch",
    "ee": "ee", "est": "ee", "estonia": "ee",
    "lv": "lv", "lva": "lv", "latvia": "lv",
    "lt": "lt", "ltu": "lt", "lithuania": "lt",
    "tr": "tr", "tur": "tr", "turkey": "tr", "turkiye": "tr",
    "gr": "gr", "grc": "gr", "gre": "gr", "greece": "gr",
    "cy": "cy", "cyp": "cy", "cyprus": "cy",
    "ru": "ru", "rus": "ru", "russia": "ru",
    "ua": "ua", "ukr": "ua", "ukraine": "ua",
    "by": "by", "blr": "by", "belarus": "by",
    "cz": "cz", "cze": "cz", "czech": "cz",
    "sk": "sk", "svk": "sk", "slovakia": "sk",
    "hu": "hu", "hun": "hu", "hungary": "hu",
    "ro": "ro", "rou": "ro", "rom": "ro", "romania": "ro",
    "bg": "bg", "bgr": "bg", "bul": "bg", "bulgaria": "bg",
    "hr": "hr", "hrv": "hr", "cro": "hr", "croatia": "hr",
    "rs": "rs", "srb": "rs", "sr": "rs", "serbia": "rs",
    "ba": "ba", "bih": "ba", "bosnia": "ba",
    "si": "si", "svn": "si", "slo": "si", "slovenia": "si",
    "al": "al", "alb": "al", "albania": "al",
    "mk": "mk", "mkd": "mk", "macedonia": "mk",
    "me": "me", "mne": "me", "montenegro": "me",
    "lu": "lu", "lux": "lu", "luxembourg": "lu",
    "mt": "mt", "mlt": "mt", "malta": "mt",
    "br": "br", "bra": "br", "brazil": "br", "brasil": "br",
    "mx": "mx", "mex": "mx", "mexico": "mx",
    "ar": "ar", "arg": "ar", "argentina": "ar",
    "cl": "cl", "chl": "cl", "chile": "cl",
    "co": "co", "col": "co", "colombia": "co",
    "pe": "pe", "per": "pe", "peru": "pe",
    "ec": "ec", "ecu": "ec", "ecuador": "ec",
    "uy": "uy", "ury": "uy", "uruguay": "uy",
    "ve": "ve", "ven": "ve", "venezuela": "ve",
    "cr": "cr", "cri": "cr", "costa rica": "cr",
    "sv": "sv", "slv": "sv", "el salvador": "sv",
    "pa": "pa", "pan": "pa", "panama": "pa",
    "do": "do", "dom": "do",
    "za": "za", "zaf": "za", "south africa": "za",
    "ng": "ng", "nga": "ng", "nigeria": "ng",
    "gh": "gh", "gha": "gh", "ghana": "gh",
    "in": "in", "ind": "in", "india": "in",
    "pk": "pk", "pak": "pk", "pakistan": "pk",
    "id": "id", "idn": "id", "indonesia": "id",
    "my": "my", "mys": "my", "malaysia": "my",
    "sg": "sg", "sgp": "sg", "singapore": "sg",
    "ph": "ph", "phl": "ph", "philippines": "ph",
    "th": "th", "tha": "th", "thailand": "th",
    "vn": "vn", "vnm": "vn", "vietnam": "vn",
    "jp": "jp", "jpn": "jp", "japan": "jp",
    "kr": "kr", "kor": "kr", "korea": "kr",
    "cn": "cn", "chn": "cn", "china": "cn",
    "hk": "hk", "hkg": "hk", "hong kong": "hk",
    "tw": "tw", "twn": "tw", "taiwan": "tw",
    "il": "il", "isr": "il", "israel": "il",
    "ae": "ae", "uae": "ae",
    "sa": "sa", "ksa": "sa", "saudi": "sa",
    "eg": "eg", "egy": "eg", "egypt": "eg",
    "ma": "ma", "mar": "ma", "morocco": "ma",
    "qa": "qa", "qat": "qa", "qatar": "qa",
    "iq": "iq", "irq": "iq", "iraq": "iq",
    "jo": "jo", "jor": "jo", "jordan": "jo",
    "lb": "lb", "lbn": "lb", "lebanon": "lb",
    "ge": "ge", "geo": "ge", "georgia": "ge",
    "am": "am", "arm": "am", "armenia": "am",
}
KNOWN_EPG_COUNTRIES = set(COUNTRY_ALIASES.values())
SHORT_COUNTRY_CODES = "|".join(sorted((k for k in COUNTRY_ALIASES if len(k) <= 3), key=len, reverse=True))
LONG_COUNTRY_NAMES = "|".join(sorted((re.escape(k) for k in COUNTRY_ALIASES if len(k) > 3), key=len, reverse=True))
ALL_PREFIX_CODES = "|".join(sorted((re.escape(k) for k in COUNTRY_ALIASES), key=len, reverse=True))

AMBIGUOUS_UPPER_WORDS = {"at", "be", "do", "in", "is", "it", "me", "my", "no", "id", "pa", "ma", "am", "us"}
COUNTRY_PRIORITY = {"fi": 0, "se": 1, "no": 1, "dk": 1, "uk": 2, "us": 2, "de": 3, "nl": 3, "fr": 3}

SMALL_CAPS_MAP = {
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e", "ꜰ": "f", "ɢ": "g",
    "ʜ": "h", "ɪ": "i", "ᴊ": "j", "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n",
    "ᴏ": "o", "ᴘ": "p", "ʀ": "r", "ꜱ": "s", "ᴛ": "t", "ᴜ": "u", "ᴠ": "v",
    "ᴡ": "w", "ʏ": "y", "ᴢ": "z",
}

EXTRA_FOLD_MAP = str.maketrans({
    "ø": "o", "æ": "ae", "ß": "ss", "ł": "l", "đ": "d", "ı": "i", "ð": "d", "þ": "th",
})

# Brändimuutokset (M3U -> EPG)
EXACT_BRAND_ALIASES = {
    ("fi", "cmoremax"): ["mtvmax"],
    ("fi", "cmorefirst"): ["mtvaitio"],
    ("fi", "cmorehits"): ["mtvviihde"],
    ("fi", "cmorestars"): ["mtvaitio", "mtvviihde"],
    ("fi", "cmorejuniori"): ["mtvjuniori"],
    ("fi", "cmoresport1"): ["mtvurheilu1"],
    ("fi", "cmoresport2"): ["mtvurheilu2"],
    ("fi", "cmoresport3"): ["mtvurheilu3"],
    ("fi", "cmorelive"): ["mtvurheilu1"],
    ("fi", "sub"): ["mtvsub"],
    ("fi", "ava"): ["mtvava"],
    ("fi", "fox"): ["starchannel"],
    ("fi", "viasaturheilu"): ["vsport1suomi", "vsportplussuomi"],
    ("fi", "viasatjaakiekko"): ["vsport2suomi", "vsportvinter"],
    ("fi", "viasatjalkapallo"): ["vsportjalkapallo", "vsportfootball"],
    ("fi", "viasatfotboll"): ["vsportfootball", "vsportjalkapallo"],
    ("fi", "viasatgolf"): ["vsportgolf"],
    ("fi", "viasatmotor"): ["vsportmotor"],
    ("fi", "viasatpremium"): ["vsportpremium"],
    ("fi", "viasatfilmaction"): ["vfilmaction"],
    ("fi", "viasatfilmpremiere"): ["vfilmpremiere"],
    ("fi", "viasatfilmfamily"): ["vfilmfamily"],
    ("fi", "viasatfilmhits"): ["vfilmhits"],
    ("fi", "viasatnaturecrime"): ["viasatnature"],
    ("fi", "yleteema"): ["yleteemafem"],
    ("fi", "ylefem"): ["yleteemafem"],
    ("fi", "yleteemaylefem"): ["yleteemafem"],
    ("se", "cmorefotboll"): ["tv4fotboll"],
    ("se", "cmorehockey"): ["tv4hockey"],
    ("se", "cmoretennis"): ["tv4tennis"],
    ("se", "cmorelive"): ["tv4sportlive1"],
    ("se", "cmorelive1"): ["tv4sportlive1"],
    ("se", "cmorelive2"): ["tv4sportlive2"],
    ("se", "cmorelive3"): ["tv4sportlive3"],
    ("se", "cmorelive4"): ["tv4sportlive4"],
    ("se", "cmorefirst"): ["tv4film", "tv4hits"],
    ("se", "cmorehits"): ["tv4hits"],
    ("se", "cmorestars"): ["tv4stars"],
    ("se", "fox"): ["starchannel"],
    ("no", "fox"): ["starchannel"],
    ("dk", "fox"): ["starchannel"],
    ("uk", "bbc1"): ["bbcone"],
    ("uk", "bbc2"): ["bbctwo"],
    ("uk", "bbc3"): ["bbcthree"],
    ("uk", "bbc4"): ["bbcfour"],
    ("uk", "btsport1"): ["tntsports1"],
    ("uk", "btsport2"): ["tntsports2"],
    ("uk", "btsport3"): ["tntsports3"],
    ("uk", "btsport4"): ["tntsports4"],
    ("uk", "btsportultimate"): ["tntsportsultimate"],
    ("uk", "skysportspl"): ["skysportspremierleague"],
    ("uk", "skysportsme"): ["skysportsmainevent"],
    ("uk", "ch4"): ["channel4"],
    ("uk", "ch5"): ["channel5"],
    ("uk", "itv"): ["itv1"],
}

# Täytesanat ydinnimivertailua varten (vain saman maan sisällä)
REGIONAL_AND_FILLER_WORDS = {
    "channel", "tv", "television", "network", "international", "intl", "int",
    "europe", "eu", "nordic", "scandinavia", "national", "regional", "central",
    "east", "west", "north", "south", "london", "anglia", "granada", "meridian",
    "yorkshire", "midlands", "wales", "scotland", "ulster", "border", "tyne", "tees",
    "stockholm", "oslo", "helsinki", "uusimaa", "suomi", "finland", "sverige", "sweden",
    "norge", "norway", "danmark", "denmark", "uk", "us", "usa", "fi", "se", "no", "dk",
    "de", "fr", "nl", "es", "it", "pl", "the", "and",
}

# Erottelusanat, jotka ESTÄVÄT sumean osajoukko-osuman (esim. Nat Geo != Nat Geo Wild, Play 4 != Play Sports 4)
FORBIDDEN_EXTRA_TOKENS = {
    "wild", "sports", "sport", "news", "kids", "junior", "jr", "music", "cinema",
    "movie", "movies", "comedy", "action", "drama", "crime", "history", "science",
    "family", "hits", "classic", "classics", "extra", "xtra", "plus", "live",
    "premium", "ultimate", "box", "office", "gold", "max", "mix", "golf", "tennis",
    "football", "fotboll", "hockey", "f1", "racing", "motor", "deportes", "espanol",
    "latino", "africa", "asia", "world", "america", "urheilu", "sub", "ava", "film",
    "series", "seriale", "doku", "doc", "docs", "life", "style", "nature", "earth",
    "travel", "food", "home", "garden", "fight", "arena", "match", "play",
}

# M3U-parsinnan regex-lausekkeet
EXTINF_NAME_RE = re.compile(r'#EXTINF:[^,"]*(?:"[^"]*"[^,"]*)*,(.*)')
TVG_ID_RE = re.compile(r'tvg-id="([^"]*)"', re.IGNORECASE)
TVG_NAME_RE = re.compile(r'tvg-name="([^"]*)"', re.IGNORECASE)
GROUP_TITLE_RE = re.compile(r'group-title="([^"]*)"', re.IGNORECASE)
VOD_URL_RE = re.compile(r"(/movie/|/series/|\.(mp4|mkv|avi|mov|m4v)(\?|$))", re.IGNORECASE)
URL_SANITIZE_RE = re.compile(r"https?://\S+", re.IGNORECASE)
DUMMY_IDS = {"", "0", "none", "null", "n/a", "na", "-", "dummy", "unknown", "undefined"}
SEPARATOR_NAME_RE = re.compile(r"^(?:[-=]{2,}|[=*#_~]{3,}|-=).*(?:[-=]{2,}|[=*#_~]{3,}|=-)$")
NUMERIC_ID_PREFIX_RE = re.compile(r"^\d+:")
DUMMY_EPG_RE = re.compile(r"(?:^|[._\-\s])dummy(?:$|[._\-\s])", re.IGNORECASE)
EPG_NO_DK_LEAK_RE = re.compile(r"denmark\.\(dk", re.IGNORECASE)
EPG_LEADING_TAG_RE = re.compile(r"^(?:\[[a-z0-9_+\-]+\]\.?\s*|(?:en|ar|fr|nl|fi|no|de|es|it|sv|da):\s*\.?\s*)", re.IGNORECASE)
IS_247_RE = re.compile(r"\b24[/*x]7\b", re.IGNORECASE)

# Metatietosulkeet (esim. [Multi-Sub], [Multi-Audio&Sub], [Only On 4K Devices], [Live During Events Only], [ᴛᴜʙɪ])
META_BRACKET_RE = re.compile(
    r"[\[\(][^\]\)]*(?:multi[\s\-]*(?:sub|audio)|only\s+on|only\s+available|live\s+during|"
    r"backup|bkp|no\s*epg|tubi|multisub|multiaudio)[^\]\)]*[\]\)]",
    re.IGNORECASE,
)
SHORT_META_BRACKET_RE = re.compile(
    r"[\[\(]\s*(?:[a-d]|bk|bkp|hd|sd|fhd|uhd|4k|raw|hevc|vip|est|eng|thai|fr|en|es|de)\s*[\]\)]",
    re.IGNORECASE,
)
EMPTY_BRACKETS_RE = re.compile(r"[\[\(]\s*[\]\)]")

# Koristemerkkien, etuliitteiden, laatutagien ja maapäätteiden tunnistus
LEADING_DECOR_RE = re.compile(r"^[\s★☆✦●•▪►▸▶»«|┃│¦\-–—_.:/+*#⚡🔥]+")
TRAILING_DECOR_RE = re.compile(r"[\s★☆✦●•▪►▸▶»«|┃│¦\-–—_.*#⚡🔥]+$")
LEAD_NUM_RE = re.compile(r"^\d{1,4}[\s.\-:]+(?=[a-z])")

PUNCT_PREFIX_RE = re.compile(
    rf"^[\[\(\|┃│]?\s*({ALL_PREFIX_CODES})(?:/(?:{SHORT_COUNTRY_CODES}))?\s*[\]\)\|┃│]?\s*[:|\-–—•┃│/]+\s*",
    re.IGNORECASE,
)
BRACKET_PREFIX_RE = re.compile(
    rf"^[\[\(\|┃│]\s*({ALL_PREFIX_CODES})\s*[\]\)\|┃│]\s+",
    re.IGNORECASE,
)
UPPER_SPACE_PREFIX_RE = re.compile(rf"^({SHORT_COUNTRY_CODES.upper()})\s+(.+)$")
TRAILING_COUNTRY_BRACKET_RE = re.compile(rf"\s*[\[\(]({SHORT_COUNTRY_CODES})[\]\)]\s*$", re.IGNORECASE)
TRAILING_COUNTRY_UPPER_RE = re.compile(rf"\s+({SHORT_COUNTRY_CODES.upper()})\+?\s*$")
TRAILING_COUNTRY_WORD_RE = re.compile(rf"\s+({SHORT_COUNTRY_CODES})\s*$", re.IGNORECASE)
GROUP_COUNTRY_NAME_RE = re.compile(rf"\b({LONG_COUNTRY_NAMES})\b", re.IGNORECASE)
EPG_ID_COUNTRY_RE = re.compile(r"\.([a-z]{2})\d*(?:@[^.]+)?$")

# HUOM: 'sub' ja 'dub' poistettu laatutageista, jotta esim. MTV Sub ei rikkoudu
QUALITY_TAG_RE = re.compile(
    r"(?<![^\W_])"
    r"(?:fhd\+?|uhd\+?|4k\+?|8k|hd|sd|hevc|h\.?265|h\.?264|x265|x264|265|264|"
    r"raw|vip|backup|bkp|bk|alt|direct|orig|original|hdr10|hdr|dv|"
    r"dolby|atmos|50fps|60fps|30fps|25fps|1080p|720p|1080|720|hq|lq|low|no\s*epg)"
    r"(?![^\W_])",
    re.IGNORECASE,
)

IGNORE_MISSING_PATTERN = re.compile(
    r"(\b24/7\b|\b24x7\b|\bppv\b|\bevent\b|\blive\s*event\b|\bmatch\s*\d+\b|\bxxx\b|\badult\b)",
    re.IGNORECASE,
)


@contextlib.contextmanager
def open_xml_stream(path: str):
    """Avaa sekä gzip-pakatun että pakkaamattoman XML-tiedoston puskuroituna."""
    with open(path, "rb") as probe:
        magic = probe.read(2)
    raw = gzip.open(path, "rb") if magic == b"\x1f\x8b" else open(path, "rb")
    try:
        with io.BufferedReader(raw, buffer_size=IO_BUFFER_BYTES) as reader:
            yield reader
    finally:
        raw.close()


def sanitize_error(err: Exception) -> str:
    if isinstance(err, urllib.error.HTTPError):
        return f"HTTP {err.code} {err.reason}"
    msg = URL_SANITIZE_RE.sub("[URL PIILOTETTU]", str(err))
    return f"{type(err).__name__}: {msg}"


def extract_and_strip_flags(text: str):
    found_country = ""
    out = []
    i = 0
    n = len(text)
    while i < n:
        cp = ord(text[i])
        if 0x1F1E6 <= cp <= 0x1F1FF and i + 1 < n and 0x1F1E6 <= ord(text[i + 1]) <= 0x1F1FF:
            code = chr(cp - 0x1F1E6 + ord("a")) + chr(ord(text[i + 1]) - 0x1F1E6 + ord("a"))
            if not found_country and code in COUNTRY_ALIASES:
                found_country = COUNTRY_ALIASES[code]
            out.append(" ")
            i += 2
        else:
            out.append(text[i])
            i += 1
    return found_country, "".join(out)


def expand_stylized_tags(text: str) -> str:
    """Muuntaa yläindeksit (ᴴᴰ, ᶠᴴᴰ, ᴿᴬᵂ, ᴾᵀ) ja kapiteelit tavallisiksi kirjaimiksi."""
    out = []
    in_stylized = False
    for ch in text:
        decomp = unicodedata.decomposition(ch)
        is_super = decomp.startswith("<super>")
        is_small_cap = ch in SMALL_CAPS_MAP
        if is_super or is_small_cap:
            if not in_stylized:
                out.append(" ")
                in_stylized = True
            out.append(SMALL_CAPS_MAP[ch] if is_small_cap else unicodedata.normalize("NFKD", ch))
        else:
            if in_stylized:
                out.append(" ")
                in_stylized = False
            out.append(ch)
    return "".join(out)


def fold_text(text: str) -> str:
    """Taittaa aksentit säilyttäen myös ei-latinalaiset aakkoset (kyrilliset, arabia, kreikka)."""
    text = text.lower().translate(EXTRA_FOLD_MAP)
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def strip_meta_and_quality(text: str) -> str:
    """Poistaa ensin metatietosulkeet ([Multi-Sub], [Only On 4K Devices]), sitten laatutagit."""
    cleaned = expand_stylized_tags(text)
    cleaned = META_BRACKET_RE.sub(" ", cleaned)
    cleaned = SHORT_META_BRACKET_RE.sub(" ", cleaned)
    cleaned = QUALITY_TAG_RE.sub(" ", cleaned)
    cleaned = EMPTY_BRACKETS_RE.sub(" ", cleaned)
    cleaned = LEADING_DECOR_RE.sub("", cleaned)
    cleaned = TRAILING_DECOR_RE.sub("", cleaned)
    return cleaned.strip()


def extract_epg_country(channel_id: str) -> str:
    cid = channel_id.strip().lower()
    if EPG_NO_DK_LEAK_RE.search(cid):
        return "dk"
    m = EPG_ID_COUNTRY_RE.search(cid)
    if m:
        code = COUNTRY_ALIASES.get(m.group(1), "")
        if code in KNOWN_EPG_COUNTRIES:
            return code
    return ""


def normalize_id_slug(raw_id: str) -> str:
    """Normalisoi kanavatunnisteen ydinosan (esim. '121:yletv1.fi' / 'YLE.TV1.fi' -> 'yletv1')."""
    s = NUMERIC_ID_PREFIX_RE.sub("", raw_id.strip())
    s = EPG_LEADING_TAG_RE.sub("", s)
    s = EPG_ID_COUNTRY_RE.sub("", s)
    s = strip_meta_and_quality(s)
    folded = fold_text(s)
    folded = folded.replace("+", " plus ").replace("&", " ")
    words = re.findall(r"[^\W_]+", folded)
    slug = "".join(words)
    if len(slug) < 2 or slug.isdigit():
        return ""
    return slug


def strip_country_prefix(raw_name: str):
    flag_country, text = extract_and_strip_flags(raw_name)
    text = LEADING_DECOR_RE.sub("", text).strip()

    m = BRACKET_PREFIX_RE.match(text)
    if m:
        code = COUNTRY_ALIASES.get(m.group(1).lower(), "")
        return code or flag_country, text[m.end():].strip()

    m = PUNCT_PREFIX_RE.match(text)
    if m:
        code = COUNTRY_ALIASES.get(m.group(1).lower(), "")
        return code or flag_country, text[m.end():].strip()

    return flag_country, text


def strip_upper_space_prefix(text: str):
    m = UPPER_SPACE_PREFIX_RE.match(text)
    if not m:
        return "", text
    prefix_lower = m.group(1).lower()
    rest = m.group(2).strip()
    if not rest or re.match(r"^\d+(?:\s|$)", rest):
        return "", text
    if prefix_lower in AMBIGUOUS_UPPER_WORDS and text.isupper():
        return "", text
    return COUNTRY_ALIASES.get(prefix_lower, ""), rest


def extract_m3u_country(tvg_id: str, ch_name: str, group_title: str) -> str:
    """Päättelee M3U-kanavan maan järjestyksessä: tvg-id -> etuliite -> ryhmä -> loppupääte."""
    # 24/7-kanavat jätetään maattomiksi, jotta open-epg:us löytää ne
    if IS_247_RE.search(ch_name):
        return ""

    if tvg_id:
        c = extract_epg_country(tvg_id)
        if c:
            return c

    c, _ = strip_country_prefix(ch_name)
    if c:
        return c

    if group_title:
        c, cleaned_group = strip_country_prefix(group_title)
        if c:
            return c
        m_long = GROUP_COUNTRY_NAME_RE.search(cleaned_group)
        if m_long:
            return COUNTRY_ALIASES.get(m_long.group(1).lower(), "")
        for token in re.split(r"[\s:|\-–—•┃│/\[\]\(\)]+", cleaned_group):
            t_low = token.lower()
            if t_low in COUNTRY_ALIASES and (len(t_low) >= 3 or t_low not in AMBIGUOUS_UPPER_WORDS):
                return COUNTRY_ALIASES[t_low]

    no_quality = strip_meta_and_quality(ch_name)
    m_trail_br = TRAILING_COUNTRY_BRACKET_RE.search(no_quality)
    if m_trail_br:
        return COUNTRY_ALIASES.get(m_trail_br.group(1).lower(), "")

    # Nordic1:n tyypillinen isoilla kirjoitettu loppupääte (esim. "Arena Sport 1 HR", "Yle TV1 FI")
    m_trail_up = TRAILING_COUNTRY_UPPER_RE.search(no_quality)
    if m_trail_up:
        before = no_quality[:m_trail_up.start()].strip()
        code_low = m_trail_up.group(1).lower()
        # Suojataan "Discovery ID" (Investigation Discovery) ja yksisanaiset nimet
        if before and not (code_low == "id" and before.lower().endswith("discovery")):
            if not (code_low in AMBIGUOUS_UPPER_WORDS and no_quality.isupper() and len(before.split()) < 2):
                return COUNTRY_ALIASES.get(code_low, "")

    _, ch_no_decor = extract_and_strip_flags(ch_name)
    c, _ = strip_upper_space_prefix(LEADING_DECOR_RE.sub("", ch_no_decor).strip())
    if c:
        return c

    return ""


def make_name_signature(raw_name: str, expected_country: str = "", allow_space_prefix: bool = False):
    """Palauttaa (norm, core_norm, core_tokens, digit_sig, has_plus) Unicode-turvallisesti."""
    text = EPG_LEADING_TAG_RE.sub("", raw_name.strip())
    _, text = strip_country_prefix(text)
    cleaned = strip_meta_and_quality(text)
    cleaned = TRAILING_COUNTRY_BRACKET_RE.sub("", cleaned).strip()

    # Poistetaan loppupään maakoodi (esim. "Yle TV1 FI", "FB TV TR+", "Sky Sports UK")
    m_tu = TRAILING_COUNTRY_UPPER_RE.search(cleaned)
    if m_tu:
        tw_code = COUNTRY_ALIASES.get(m_tu.group(1).lower(), "")
        before = cleaned[:m_tu.start()].strip()
        if tw_code and before and (tw_code == expected_country or (not expected_country and len(before) >= 3)):
            if not (m_tu.group(1).lower() == "id" and before.lower().endswith("discovery")):
                cleaned = before
    else:
        m_tw = TRA
