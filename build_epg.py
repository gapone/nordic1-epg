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

# Täydentävät open-epg.com-lähteet (ladataan vain, jos kyseisestä maasta jää puuttuvia kanavia)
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

# Laajennettu maatunnusluettelo -> 2-kirjaiminen maakoodi
COUNTRY_ALIASES = {
    "fi": "fi", "fin": "fi", "finland": "fi", "suomi": "fi",
    "se": "se", "sv": "se", "swe": "se", "sweden": "se", "sverige": "se",
    "no": "no", "nor": "no", "norway": "no", "norge": "no",
    "dk": "dk", "den": "dk", "dnk": "dk", "denmark": "dk", "danmark": "dk",
    "is": "is", "isl": "is", "iceland": "is",
    "uk": "uk", "gb": "uk", "gbr": "uk", "united kingdom": "uk", "england": "uk",
    "ie": "ie", "irl": "ie", "ireland": "ie",
    "us": "us", "usa": "us", "united states": "us",
    "ca": "ca", "can": "ca", "canada": "ca",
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
    "rs": "rs", "srb": "rs", "serbia": "rs",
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
    "co": "co", "col": "co", "colombia": "co",
    "cl": "cl", "chl": "cl", "chile": "cl",
    "pe": "pe", "per": "pe", "peru": "pe",
    "ec": "ec", "ecu": "ec", "ecuador": "ec",
    "uy": "uy", "ury": "uy", "uruguay": "uy",
    "ve": "ve", "ven": "ve", "venezuela": "ve",
    "cr": "cr", "cri": "cr", "costa rica": "cr",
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
    "ge": "ge", "geo": "ge", "georgia": "ge",
    "am": "am", "arm": "am", "armenia": "am",
}
KNOWN_EPG_COUNTRIES = set(COUNTRY_ALIASES.values())
SHORT_COUNTRY_CODES = "|".join(sorted((k for k in COUNTRY_ALIASES if len(k) <= 3), key=len, reverse=True))
LONG_COUNTRY_NAMES = "|".join(sorted((re.escape(k) for k in COUNTRY_ALIASES if len(k) > 3), key=len, reverse=True))
ALL_PREFIX_CODES = "|".join(sorted((re.escape(k) for k in COUNTRY_ALIASES), key=len, reverse=True))

# Sanat, joita ei poisteta kanavanimestä pelkän välilyönnin perusteella
AMBIGUOUS_UPPER_WORDS = {"at", "be", "do", "in", "is", "it", "me", "my", "no", "id", "pa", "ma", "am", "us"}

# Ensisijaisuusjärjestys maattomille M3U-kanaville ja open-epg-latausjärjestykselle
COUNTRY_PRIORITY = {"fi": 0, "se": 1, "no": 1, "dk": 1, "uk": 2, "us": 2, "de": 3, "nl": 3, "fr": 3}

# Kapiteelikirjaimet, joita NFKD ei muunna
SMALL_CAPS_MAP = {
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e", "ꜰ": "f", "ɢ": "g",
    "ʜ": "h", "ɪ": "i", "ᴊ": "j", "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n",
    "ᴏ": "o", "ᴘ": "p", "ʀ": "r", "ꜱ": "s", "ᴛ": "t", "ᴜ": "u", "ᴠ": "v",
    "ᴡ": "w", "ʏ": "y", "ᴢ": "z",
}

EXTRA_FOLD_MAP = str.maketrans({
    "ø": "o", "æ": "ae", "ß": "ss", "ł": "l", "đ": "d", "ı": "i", "ð": "d", "þ": "th",
})

# Pohjoismaiset ja keskeiset eurooppalaiset brändimuutokset (M3U -> EPG)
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
    ("fi", "viasatgolf"): ["vsportgolf"],
    ("fi", "viasatmotor"): ["vsportmotor"],
    ("fi", "viasatpremium"): ["vsportpremium"],
    ("fi", "viasatfilmaction"): ["vfilmaction"],
    ("fi", "viasatfilmpremiere"): ["vfilmpremiere"],
    ("fi", "viasatfilmfamily"): ["vfilmfamily"],
    ("fi", "viasatfilmhits"): ["vfilmhits"],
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

# Sanat, jotka voidaan jättää pois sumeassa ydinnimivertailussa (vain saman maan sisällä)
REGIONAL_AND_FILLER_WORDS = {
    "channel", "tv", "television", "network", "international", "intl", "int",
    "europe", "eu", "nordic", "scandinavia", "national", "regional", "central",
    "east", "west", "north", "south", "london", "anglia", "granada", "meridian",
    "yorkshire", "midlands", "wales", "scotland", "ulster", "border", "tyne", "tees",
    "stockholm", "oslo", "helsinki", "uusimaa", "suomi", "finland", "sverige", "sweden",
    "norge", "norway", "danmark", "denmark", "uk", "us", "usa", "fi", "se", "no", "dk",
    "de", "fr", "nl", "es", "it", "pl", "the", "and",
}

# M3U-parsinnan regex-lausekkeet
EXTINF_NAME_RE = re.compile(r'#EXTINF:[^,"]*(?:"[^"]*"[^,"]*)*,(.*)')
TVG_ID_RE = re.compile(r'tvg-id="([^"]*)"', re.IGNORECASE)
TVG_NAME_RE = re.compile(r'tvg-name="([^"]*)"', re.IGNORECASE)
GROUP_TITLE_RE = re.compile(r'group-title="([^"]*)"', re.IGNORECASE)
VOD_URL_RE = re.compile(r"(/movie/|/series/|\.(mp4|mkv|avi|mov|m4v)(\?|$))", re.IGNORECASE)
URL_SANITIZE_RE = re.compile(r"https?://\S+", re.IGNORECASE)
DUMMY_IDS = {"", "0", "none", "null", "n/a", "na", "-", "dummy", "unknown", "undefined"}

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
TRAILING_COUNTRY_WORD_RE = re.compile(rf"\s+({SHORT_COUNTRY_CODES})\s*$", re.IGNORECASE)
GROUP_COUNTRY_NAME_RE = re.compile(rf"\b({LONG_COUNTRY_NAMES})\b", re.IGNORECASE)
EPG_ID_COUNTRY_RE = re.compile(r"\.([a-z]{2})\d*(?:@[^.]+)?$")

QUALITY_TAG_RE = re.compile(
    r"(?<![^\W_])"
    r"(?:fhd\+?|uhd\+?|4k\+?|8k|hd|sd|hevc|h\.?265|h\.?264|x265|x264|265|264|"
    r"raw|vip|backup|bkp|bk|alt|direct|orig|original|multi|sub|dub|hdr10|hdr|dv|"
    r"dolby|atmos|50fps|60fps|30fps|25fps|1080p|720p|1080|720|hq|lq|low|new|no\s*epg)"
    r"(?![^\W_])",
    re.IGNORECASE,
)
SINGLE_TAG_BRACKET_RE = re.compile(r"[\[\(]\s*(?:[a-z0-9]|hd|sd|fhd|uhd|4k|bk|raw|hevc|vip)\s*[\]\)]", re.IGNORECASE)
EMPTY_BRACKETS_RE = re.compile(r"[\[\(]\s*[\]\)]")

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
    """Poistaa URL-osoitteet virheviesteistä, etteivät salaiset tunnukset vuoda julkiseen lokiin."""
    if isinstance(err, urllib.error.HTTPError):
        return f"HTTP {err.code} {err.reason}"
    msg = URL_SANITIZE_RE.sub("[URL PIILOTETTU]", str(err))
    return f"{type(err).__name__}: {msg}"


def extract_and_strip_flags(text: str):
    """Poimii emojilipuista (esim. 🇫🇮) maakoodin ja poistaa liput tekstistä."""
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
    """Muuntaa yläindeksit (ᴴᴰ, ᶠᴴᴰ, ᴿᴬᵂ, ⁵⁰ᶠᵖˢ) ja kapiteelit tavallisiksi kirjaimiksi välein."""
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
            if is_small_cap:
                out.append(SMALL_CAPS_MAP[ch])
            else:
                out.append(unicodedata.normalize("NFKD", ch))
        else:
            if in_stylized:
                out.append(" ")
                in_stylized = False
            out.append(ch)
    return "".join(out)


def fold_text(text: str) -> str:
    """Taittaa aksentit ja erikoiskirjaimet ASCII-vertailua varten."""
    text = text.lower().translate(EXTRA_FOLD_MAP)
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def strip_quality_tags(text: str) -> str:
    """Poistaa laatutagit, sulkumerkinnät ja koristemerkit."""
    cleaned = expand_stylized_tags(text)
    cleaned = SINGLE_TAG_BRACKET_RE.sub(" ", cleaned)
    cleaned = QUALITY_TAG_RE.sub(" ", cleaned)
    cleaned = EMPTY_BRACKETS_RE.sub(" ", cleaned)
    cleaned = LEADING_DECOR_RE.sub("", cleaned)
    cleaned = TRAILING_DECOR_RE.sub("", cleaned)
    return cleaned.strip()


def extract_epg_country(channel_id: str) -> str:
    """Poimii 2-kirjaimisen maatunnuksen EPG/tvg-id:n lopusta."""
    m = EPG_ID_COUNTRY_RE.search(channel_id.strip().lower())
    if m:
        code = COUNTRY_ALIASES.get(m.group(1), "")
        if code in KNOWN_EPG_COUNTRIES:
            return code
    return ""


def strip_country_prefix(raw_name: str):
    """Poistaa koristemerkit, liput ja välimerkillä/suluilla erotetun maatunnuksen."""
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
    """Poistaa välilyöntierotetun isoilla kirjoitetun maatunnuksen (esim. 'FI Yle TV1')."""
    m = UPPER_SPACE_PREFIX_RE.match(text)
    if not m:
        return "", text
    prefix_lower = m.group(1).lower()
    rest = m.group(2).strip()
    if not rest or re.match(r"^\d+(?:\s|$)", rest):
        return "", text
    if prefix_lower in AMBIGUOUS_UPPER_WORDS and text.isupper():
        return "", text
    code = COUNTRY_ALIASES.get(prefix_lower, "")
    return code, rest


def extract_m3u_country(tvg_id: str, ch_name: str, group_title: str) -> str:
    """Päättelee M3U-kanavan maan luotettavuusjärjestyksessä."""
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
            if not t_low:
                continue
            if t_low in COUNTRY_ALIASES and (len(t_low) >= 3 or t_low not in AMBIGUOUS_UPPER_WORDS):
                return COUNTRY_ALIASES[t_low]

    no_quality = strip_quality_tags(ch_name)
    m_trail = TRAILING_COUNTRY_BRACKET_RE.search(no_quality)
    if m_trail:
        return COUNTRY_ALIASES.get(m_trail.group(1).lower(), "")

    _, ch_no_decor = extract_and_strip_flags(ch_name)
    c, _ = strip_upper_space_prefix(LEADING_DECOR_RE.sub("", ch_no_decor).strip())
    if c:
        return c

    return ""


def make_name_signature(raw_name: str, expected_country: str = "", allow_space_prefix: bool = False):
    """Palauttaa (norm, core_norm, core_tokens, digit_sig, has_plus) tarkkaa ja sumeaa hakua varten."""
    _, text = strip_country_prefix(raw_name)
    cleaned = strip_quality_tags(text)
    cleaned = TRAILING_COUNTRY_BRACKET_RE.sub("", cleaned).strip()

    # Poistetaan loppupään maatunnus (esim. "Sky Sports UK" / "Yle TV1 FI") jos se vastaa maata
    m_tw = TRAILING_COUNTRY_WORD_RE.search(cleaned)
    if m_tw:
        tw_code = COUNTRY_ALIASES.get(m_tw.group(1).lower(), "")
        if tw_code and (tw_code == expected_country or (not expected_country and len(cleaned[:m_tw.start()].strip()) >= 3)):
            if m_tw.group(1).lower() not in AMBIGUOUS_UPPER_WORDS:
                cleaned = cleaned[:m_tw.start()].strip()

    if allow_space_prefix:
        prefix_country, rest = strip_upper_space_prefix(cleaned)
        if prefix_country and (not expected_country or prefix_country == expected_country):
            cleaned = rest

    folded = fold_text(cleaned)
    folded = LEAD_NUM_RE.sub("", folded)
    # Yhdistetään '+' -> ' plus ' ja '&' -> ' ' (laatu-plussat kuten FHD+ on jo poistettu)
    folded = folded.replace("+", " plus ").replace("&", " ")
    words = [w for w in re.split(r"[^a-z0-9]+", folded) if w]
    if not words:
        return "", "", frozenset(), (), False

    norm = "".join(words)
    digit_sig = tuple(re.findall(r"\d+", norm))
    has_plus = "plus" in words or norm.endswith("plus")

    core_words = [w for w in words if w not in REGIONAL_AND_FILLER_WORDS]
    core_joined = "".join(core_words)
    # Suojataan pelkkä numero (esim. "TV 2" ei saa typistyä muotoon "2")
    if len(core_joined) < 3 or core_joined.isdigit():
        core_words = words
        core_joined = norm

    core_tokens = frozenset(w for w in core_words if len(w) >= 2 or w.isdigit())
    return norm, core_joined, core_tokens, digit_sig, has_plus


def expand_brand_aliases(country: str, norm: str) -> list:
    """Laajentaa vanhat brändinimet vastaamaan nykyisiä EPG-nimiä."""
    aliases = []
    if (country, norm) in EXACT_BRAND_ALIASES:
        aliases.extend(EXACT_BRAND_ALIASES[(country, norm)])
    if norm.startswith("viasatsport"):
        aliases.append("vsport" + norm[len("viasatsport"):])
    elif norm.startswith("viasatfilm"):
        aliases.append("vfilm" + norm[len("viasatfilm"):])
    elif norm.startswith("natgeo"):
        aliases.append("nationalgeographic" + norm[len("natgeo"):])
    elif norm.startswith("btsport"):
        aliases.append("tntsports" + norm[len("btsport"):])
    return aliases


def is_programme_expired(stop_attr: str, cutoff_date: str) -> bool:
    return len(stop_attr) >= 8 and stop_attr[:8].isdigit() and stop_attr[:8] < cutoff_date


def urlopen_with_retry(url: str, timeout: int = 60, retries: int = 3, sensitive: bool = False):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(1, retries + 1):
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except Exception as e:
            err_text = sanitize_error(e) if sensitive else str(e)
            if attempt == retries:
                if sensitive:
                    raise RuntimeError(f"Lataus epäonnistui {retries} yrityksen jälkeen ({err_text}).") from None
                raise
            print(f"Latausyritys {attempt}/{retries} epäonnistui ({err_text}). Yritetään uudelleen 8s kuluttua...")
            time.sleep(8)


def derive_xtream_epg_url(m3u_url: str) -> str:
    """Päättelee Xtream-palveluntarjoajan oman xmltv.php-osoitteen M3U-linkistä, jos mahdollista."""
    parsed = urllib.parse.urlsplit(m3u_url)
    if parsed.path.lower().endswith("/get.php"):
        qs = urllib.parse.parse_qs(parsed.query)
        if "username" in qs and "password" in qs:
            new_query = urllib.parse.urlencode({
                "username": qs["username"][0],
                "password": qs["password"][0],
            })
            new_path = parsed.path[:-len("/get.php")] + "/xmltv.php"
            return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, new_path, new_query, ""))
    return ""


def load_custom_map():
    """Lataa manuaaliset korjaukset: {"M3U_tunniste": "EPG_lahteen_id"}."""
    epg_to_targets = {}
    reserved_targets = set()
    custom_entries = {}

    if os.path.exists(CUSTOM_MAP_FILE):
        try:
            with open(CUSTOM_MAP_FILE, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
        except json.JSONDecodeError as e:
            raise ValueError(f"Virheellinen JSON tiedostossa {CUSTOM_MAP_FILE}: {e}") from e

        if not isinstance(data, dict):
            raise ValueError(f"{CUSTOM_MAP_FILE} täytyy olla JSON-objekti {{...}}.")

        for m3u_target, epg_id in data.items():
            if not isinstance(m3u_target, str) or not isinstance(epg_id, str):
                continue
            m3u_target = m3u_target.strip()
            epg_id = epg_id.strip()
            if m3u_target and epg_id:
                epg_to_targets.setdefault(epg_id.lower(), set()).add(m3u_target)
                reserved_targets.add(m3u_target)
                custom_entries[m3u_target] = epg_id
        print(f"Ladattu {len(reserved_targets)} manuaalista korjausta ({CUSTOM_MAP_FILE}).")

    return epg_to_targets, reserved_targets, custom_entries


def parse_m3u(url: str):
    """Hakee M3U-listan, suodattaa VOD:it pois ja indeksoi TV-kanavat."""
    print("Haetaan M3U-soittolista...")
    with urlopen_with_retry(url, timeout=60, sensitive=True) as resp:
        raw = resp.read()
        if resp.headers.get("Content-Encoding", "").lower() == "gzip" or raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        lines = raw.decode("utf-8-sig", errors="ignore").splitlines()

    by_id = {}
    by_country_name = {}
    by_country_name_alt = {}
    by_name_nocountry = {}
    all_channels = {}       # target_id -> {"name", "group", "country", "aliases", "sigs"}
    vod_skipped = 0

    pending_extinf = None
    pending_extgrp = ""

    for line in lines:
        line = line.strip()
        if not line:
            continue
        if line.startswith("#EXTINF"):
            pending_extinf = line
            pending_extgrp = ""
            continue
        if line.startswith("#EXTGRP:"):
            pending_extgrp = line.split(":", 1)[1].strip()
            continue
        if line.startswith("#"):
            continue

        if pending_extinf is not None:
            if VOD_URL_RE.search(line):
                vod_skipped += 1
                pending_extinf = None
                pending_extgrp = ""
                continue

            id_match = TVG_ID_RE.search(pending_extinf)
            tvg_id = id_match.group(1).strip() if id_match else ""
            if tvg_id.lower() in DUMMY_IDS or URL_SANITIZE_RE.search(tvg_id):
                tvg_id = ""

            tvg_name_match = TVG_NAME_RE.search(pending_extinf)
            tvg_name = tvg_name_match.group(1).strip() if tvg_name_match else ""

            group_match = GROUP_TITLE_RE.search(pending_extinf)
            group_title = group_match.group(1).strip() if group_match else pending_extgrp

            name_match = EXTINF_NAME_RE.match(pending_extinf)
            if name_match:
                ch_name = name_match.group(1).strip()
            elif "," in pending_extinf:
                ch_name = pending_extinf.rsplit(",", 1)[-1].strip()
            else:
                ch_name = tvg_name

            if URL_SANITIZE_RE.search(ch_name):
                ch_name = tvg_name if not URL_SANITIZE_RE.search(tvg_name) else ""

            target_id = tvg_id if tvg_id else ch_name
            if target_id:
                country = extract_m3u_country(tvg_id, ch_name, group_title)
                entry = all_channels.setdefault(target_id, {
                    "name": ch_name or target_id,
                    "group": group_title or "(Ei ryhmää)",
                    "country": country,
                    "aliases": [],
                    "sigs": [],
                })
                if not entry["country"] and country:
                    entry["country"] = country

                for alias in (ch_name, tvg_name):
                    if alias and alias not in entry["aliases"]:
                        entry["aliases"].append(alias)

                if tvg_id:
                    by_id.setdefault(tvg_id.lower(), set()).add(target_id)
                    if "@" in tvg_id:
                        base_id = tvg_id.split("@", 1)[0].strip().lower()
                        if base_id:
                            by_id.setdefault(base_id, set()).add(target_id)

                eff_country = entry["country"]
                for candidate_name in (ch_name, tvg_name):
                    if not candidate_name:
                        continue
                    sig_exact = make_name_signature(candidate_name, expected_country=eff_country, allow_space_prefix=False)
                    sig_stripped = make_name_signature(candidate_name, expected_country=eff_country, allow_space_prefix=True)

                    for sig in (sig_exact, sig_stripped):
                        if sig[0] and sig not in entry["sigs"]:
                            entry["sigs"].append(sig)

                    norm_exact = sig_exact[0]
                    norm_stripped = sig_stripped[0]

                    if eff_country:
                        if norm_exact:
                            by_country_name.setdefault((eff_country, norm_exact), set()).add(target_id)
                            for b_alias in expand_brand_aliases(eff_country, norm_exact):
                                by_country_name_alt.setdefault((eff_country, b_alias), set()).add(target_id)
                        if norm_stripped and norm_stripped != norm_exact:
                            by_country_name_alt.setdefault((eff_country, norm_stripped), set()).add(target_id)
                            for b_alias in expand_brand_aliases(eff_country, norm_stripped):
                                by_country_name_alt.setdefault((eff_country, b_alias), set()).add(target_id)
                    else:
                        if norm_exact:
                            by_name_nocountry.setdefault(norm_exact, set()).add(target_id)
                            for b_alias in expand_brand_aliases("", norm_exact):
                                by_name_nocountry.setdefault(b_alias, set()).add(target_id)

            pending_extinf = None
            pending_extgrp = ""

    print(f"M3U luettu: {len(all_channels)} TV-kanavaa (ohitettiin {vod_skipped} VOD-nimikettä).")
    if not all_channels:
        raise RuntimeError("M3U-listasta ei löytynyt yhtään kanavaa! Keskeytetään, jotta vanha EPG ei tyhjene.")

    return by_id, by_country_name, by_country_name_alt, by_name_nocountry, all_channels


def download_file(url: str, dest_path: str, timeout: int = 180, sensitive: bool = False):
    with urlopen_with_retry(url, timeout=timeout, sensitive=sensitive) as resp, open(dest_path, "wb") as out_f:
        shutil.copyfileobj(resp, out_f, length=IO_BUFFER_BYTES)
    return os.path.getsize(dest_path) / (1024 * 1024)


def build_channel_xml(target_id: str, m3u_aliases: list, display_names: list, icons: list) -> bytes:
    ch = ET.Element("channel", {"id": target_id})
    seen = set()
    for name in m3u_aliases:
        key = name.lower()
        if key not in seen:
            dn = ET.SubElement(ch, "display-name")
            dn.text = name
            seen.add(key)
    for name in display_names:
        key = name.lower()
        if key not in seen:
            dn = ET.SubElement(ch, "display-name")
            dn.text = name
            seen.add(key)
    for src in icons:
        ET.SubElement(ch, "icon", {"src": src})
    return ET.tostring(ch, encoding="utf-8") + b"\n"


def epg_id_to_name(orig_id: str) -> str:
    """Muuntaa esim. 'Yle.TV1.fi' -> 'Yle TV1' varanimivertailua varten."""
    base = EPG_ID_COUNTRY_RE.sub("", orig_id.strip())
    return re.sub(r"[._\-]+", " ", base).strip()


def process_epg_source(
    source_name: str,
    source_path: str,
    default_country: str,
    cutoff_date: str,
    remaining_targets: set,
    all_channels: dict,
    custom_epg_to_targets: dict,
    reserved_targets: set,
    m3u_by_id: dict,
    m3u_by_country_name: dict,
    m3u_by_country_name_alt: dict,
    m3u_by_name_nocountry: dict,
    progs_out,
    allow_fuzzy: bool = True,
):
    """Käsittelee yhden EPG-lähteen: etsii osumat jäljellä oleville kanaville ja kirjoittaa ohjelmat."""
    candidates = {}           # target_id -> {orig_id: (tier, subrank)}
    channel_meta = {}         # orig_id -> (display_names, icons)
    epg_fuzzy_entries = {}    # orig_id -> (epg_country, [(core_norm, core_tokens, digit_sig, has_plus)])
    epg_token_index = {}      # (epg_country, token) -> set(orig_id)
    orig_has_progs = set()
    seen_custom_epg = set()

    def add_candidate(target_id: str, score: tuple, orig_id: str):
        if target_id not in remaining_targets:
            return
        by_orig = candidates.setdefault(target_id, {})
        prev = by_orig.get(orig_id)
        if prev is None or score < prev:
            by_orig[orig_id] = score

    # Kierros 1: Kerää kanavat ja varmista aktiiviset ohjelmat
    with open_xml_stream(source_path) as xml_in:
        context = ET.iterparse(xml_in, events=("start", "end"))
        _, root = next(context)
        depth = 0

        for event, elem in context:
            if event == "start":
                depth += 1
                continue

            if depth == 1:
                if elem.tag == "channel":
                    orig_id = elem.attrib.get("id", "").strip()
                    if orig_id:
                        orig_id_lower = orig_id.lower()
                        epg_country = extract_epg_country(orig_id_lower) or default_country
                        country_rank = COUNTRY_PRIORITY.get(epg_country, 3)

                        display_names = [
                            dn.text.strip() for dn in elem.findall("display-name")
                            if dn.text and dn.text.strip()
                        ]
                        icons = [
                            ic.attrib.get("src", "").strip()
                            for ic in elem.findall("icon")
                            if ic.attrib.get("src", "").strip()
                        ]
                        channel_meta[orig_id] = (display_names, icons)

                        # Taso 1: Manuaalinen custom_map.json
                        if orig_id_lower in custom_epg_to_targets:
                            seen_custom_epg.add(orig_id_lower)
                            for t_id in custom_epg_to_targets[orig_id_lower]:
                                add_candidate(t_id, (1, 0), orig_id)

                        # Taso 2: Tarkka tvg-id-osuma
                        if orig_id_lower in m3u_by_id:
                            for t_id in m3u_by_id[orig_id_lower]:
                                if t_id not in reserved_targets:
                                    add_candidate(t_id, (2, 0), orig_id)

                        # Nimiehdokkaat: display-name + siivottu orig_id
                        raw_names = list(display_names)
                        id_as_name = epg_id_to_name(orig_id)
                        if id_as_name and id_as_name not in raw_names:
                            raw_names.append(id_as_name)

                        fuzzy_sigs = []
                        for dn in raw_names:
                            norm, core_norm, core_tokens, digit_sig, has_plus = make_name_signature(
                                dn, expected_country=epg_country, allow_space_prefix=False
                            )
                            if not norm:
                                continue

                            # Tasot 3–5: Tarkka nimiosuma, brändialias/etuliite, maaton nimi
                            if epg_country:
                                if (epg_country, norm) in m3u_by_country_name:
                                    for t_id in m3u_by_country_name[(epg_country, norm)]:
                                        if t_id not in reserved_targets:
                                            add_candidate(t_id, (3, 0), orig_id)
                                if (epg_country, norm) in m3u_by_country_name_alt:
                                    for t_id in m3u_by_country_name_alt[(epg_country, norm)]:
                                        if t_id not in reserved_targets:
                                            add_candidate(t_id, (4, 0), orig_id)
                            if norm in m3u_by_name_nocountry:
                                for t_id in m3u_by_name_nocountry[norm]:
                                    if t_id not in reserved_targets:
                                        add_candidate(t_id, (5, country_rank), orig_id)

                            if allow_fuzzy and epg_country and core_norm:
                                sig_tuple = (core_norm, core_tokens, digit_sig, has_plus)
                                if sig_tuple not in fuzzy_sigs:
                                    fuzzy_sigs.append(sig_tuple)
                                    for tok in core_tokens:
                                        epg_token_index.setdefault((epg_country, tok), set()).add(orig_id)

                        if fuzzy_sigs:
                            epg_fuzzy_entries[orig_id] = (epg_country, fuzzy_sigs)

                elif elem.tag == "programme":
                    orig_ch = elem.attrib.get("channel", "").strip()
                    if orig_ch and orig_ch not in orig_has_progs:
                        if not is_programme_expired(elem.attrib.get("stop", ""), cutoff_date):
                            orig_has_progs.add(orig_ch)

                elem.clear()
                root.clear()

            depth -= 1

    # Valitaan parhaat aktiiviset täsmäosumat (tasot 1–5)
    matched_here = {}  # target_id -> (tier, orig_id)
    for t_id, by_orig in candidates.items():
        active = [(score, orig_id) for orig_id, score in by_orig.items() if orig_id in orig_has_progs]
        if active:
            best_score, best_orig = min(active, key=lambda x: x[0])
            matched_here[t_id] = (best_score[0], best_orig)

    # Tasot 6–7: Turvallinen ydinnimi- ja sumea haku jäljellä oleville saman maan kanaville
    if allow_fuzzy and epg_token_index:
        still_unmatched = [
            t_id for t_id in remaining_targets
            if t_id not in matched_here and t_id not in reserved_targets
        ]
        for t_id in still_unmatched:
            info = all_channels.get(t_id)
            if not info or not info["country"] or not info["sigs"]:
                continue
            country = info["country"]

            best_fuzzy = None  # (tier, -ratio, orig_id)
            for _, m3u_core, m3u_tokens, m3u_digits, m3u_plus in info["sigs"]:
                if len(m3u_core) < 3 or m3u_core.isdigit() or not m3u_tokens:
                    continue

                cand_origs = set()
                for tok in m3u_tokens:
                    cand_origs.update(epg_token_index.get((country, tok), ()))

                for orig_id in cand_origs:
                    if orig_id not in orig_has_progs:
                        continue
                    _, epg_sigs = epg_fuzzy_entries[orig_id]
                    for epg_core, epg_tokens, epg_digits, epg_plus in epg_sigs:
                        # Tiukka suoja: numeroiden ja '+'-merkin on täsmättävä täysin
                        if epg_digits != m3u_digits or epg_plus != m3u_plus:
                            continue

                        if m3u_core == epg_core:
                            score = (6, -1.0, orig_id)
                        elif len(m3u_core) >= 4 and len(epg_core) >= 4:
                            if len(m3u_tokens) >= 2 and m3u_tokens.issubset(epg_tokens) and len(epg_tokens) - len(m3u_tokens) <= 2:
                                ratio = len(m3u_tokens) / len(epg_tokens)
                                score = (7, -ratio, orig_id)
                            else:
                                ratio = difflib.SequenceMatcher(None, m3u_core, epg_core).ratio()
                                if ratio >= 0.87:
                                    score = (7, -ratio, orig_id)
                                else:
                                    continue
                        else:
                            continue

                        if best_fuzzy is None or score < best_fuzzy:
                            best_fuzzy = score

            if best_fuzzy is not None:
                matched_here[t_id] = (best_fuzzy[0], best_fuzzy[2])

    if not matched_here:
        print(f"  [{source_name}] 0 uutta kanavaosumaa.")
        return {}, {}, 0, seen_custom_epg

    epg_to_targets = {}
    matched_meta = {}
    for t_id, (_, orig_id) in matched_here.items():
        epg_to_targets.setdefault(orig_id, []).append(t_id)
        if orig_id in channel_meta:
            matched_meta[orig_id] = channel_meta[orig_id]

    # Kierros 2: Suoratoistetaan valittujen kanavien ohjelmat väliaikaistiedostoon
    prog_count = 0
    with open_xml_stream(source_path) as xml_in:
        context = ET.iterparse(xml_in, events=("start", "end"))
        _, root = next(context)
        depth = 0

        for event, elem in context:
            if event == "start":
                depth += 1
                continue

            if depth == 1:
                if elem.tag == "programme":
                    orig_ch = elem.attrib.get("channel", "").strip()
                    targets = epg_to_targets.get(orig_ch)
                    if targets and not is_programme_expired(elem.attrib.get("stop", ""), cutoff_date):
                        elem.tail = None
                        for t_id in targets:
                            elem.attrib["channel"] = t_id
                            progs_out.write(ET.tostring(elem, encoding="utf-8") + b"\n")
                            prog_count += 1

                elem.clear()
                root.clear()

            depth -= 1

    print(f"  [{source_name}] +{len(matched_here)} kanavaa, +{prog_count} ohjelmaa.")
    return matched_here, matched_meta, prog_count, seen_custom_epg


def write_final_epg(output_path: str, final_matches: dict, all_meta: dict, all_channels: dict, progs_gz_path: str):
    """Kokoaa lopullisen XMLTV-tiedoston: ensin <channel>-tagit, sitten <programme>-tagit."""
    tmp_output = output_path + ".tmp"
    for level in (6, 9):
        try:
            with (
                gzip.open(tmp_output, "wb", compresslevel=level) as raw_out,
                io.BufferedWriter(raw_out, buffer_size=IO_BUFFER_BYTES) as out,
            ):
                out.write(b'<?xml version="1.0" encoding="utf-8"?>\n<tv generator-info-name="Nordic1-EPG">\n')

                for t_id in sorted(final_matches.keys()):
                    _, orig_id, source_name = final_matches[t_id]
                    display_names, icons = all_meta.get((source_name, orig_id), ([], []))
                    aliases = all_channels.get(t_id, {}).get("aliases") or [t_id]
                    out.write(build_channel_xml(t_id, aliases, display_names, icons))

                with (
                    gzip.open(progs_gz_path, "rb") as raw_in,
                    io.BufferedReader(raw_in, buffer_size=IO_BUFFER_BYTES) as progs_in,
                ):
                    shutil.copyfileobj(progs_in, out, length=IO_BUFFER_BYTES)

                out.write(b"</tv>\n")

            out_size_mb = os.path.getsize(tmp_output) / (1024 * 1024)
            if out_size_mb <= MAX_OUTPUT_MB:
                os.replace(tmp_output, output_path)
                return out_size_mb
            if level == 6:
                print(f"Tiedosto {out_size_mb:.1f} Mt > {MAX_OUTPUT_MB} Mt, pakataan uudelleen tasolla 9...")
        except Exception:
            if os.path.exists(tmp_output):
                os.remove(tmp_output)
            raise

    if os.path.exists(tmp_output):
        os.remove(tmp_output)
    raise RuntimeError(f"Valmis {output_path} ylittää GitHubin 100 Mt rajan ({out_size_mb:.1f} Mt).")


def write_report(report_path: str, final_matches: dict, real_missing: list, all_channels: dict):
    """Kirjoittaa ladattavan tarkistusraportin kaikista osumista ja puuttuvista kanavista."""
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("=== YHDISTETYT KANAVAT ===\n")
        for t_id in sorted(final_matches.keys()):
            tier, orig_id, src = final_matches[t_id]
            ch = all_channels.get(t_id, {})
            f.write(f"[Taso {tier} | {src}] {t_id} ({ch.get('name', '')}) -> {orig_id}\n")

        f.write("\n=== PUUTTUVAT VARSINAISET KANAVAT ===\n")
        for t_id in real_missing:
            ch = all_channels[t_id]
            f.write(f"[{ch['group']} | maa={ch['country'] or '-'}] {t_id}  (M3U: {ch['name']})\n")


def build_filtered_epg():
    if not M3U_URL:
        raise ValueError("M3U_URL puuttuu! Lisää se GitHub Secrets -asetuksiin.")

    cutoff_date = (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%Y%m%d")
    custom_epg_to_targets, reserved_targets, custom_entries = load_custom_map()
    m3u_by_id, m3u_by_country_name, m3u_by_country_name_alt, m3u_by_name_nocountry, all_channels = parse_m3u(M3U_URL)

    remaining_targets = set(all_channels.keys()) | reserved_targets
    final_matches = {}  # target_id -> (tier, orig_id, source_name)
    all_meta = {}       # (source_name, orig_id) -> (display_names, icons)
    seen_custom_epg = set()
    total_progs = 0

    with tempfile.TemporaryDirectory() as tmpdir:
        progs_gz_path = os.path.join(tmpdir, "progs.xml.gz")
        with (
            gzip.open(progs_gz_path, "wb", compresslevel=1) as raw_progs,
            io.BufferedWriter(raw_progs, buffer_size=IO_BUFFER_BYTES) as progs_out,
        ):
            def run_source(source_name: str, url: str, default_country: str, sensitive: bool = False,
                           fatal: bool = False, allow_fuzzy: bool = True):
                nonlocal total_progs
                if not remaining_targets:
                    return
                src_path = os.path.join(tmpdir, f"src_{len(all_meta)}.xml")
                try:
                    label = "[Palveluntarjoajan EPG]" if sensitive else url
                    print(f"Ladataan lähde ({source_name}): {label}")
                    size_mb = download_file(url, src_path, timeout=180, sensitive=sensitive)
                    print(f"  Ladattu ({size_mb:.1f} Mt), suodatetaan...")

                    matched, meta, progs, seen_c = process_epg_source(
                        source_name=source_name,
                        source_path=src_path,
                        default_country=default_country,
                        cutoff_date=cutoff_date,
                        remaining_targets=remaining_targets,
                        all_channels=all_channels,
                        custom_epg_to_targets=custom_epg_to_targets,
                        reserved_targets=reserved_targets,
                        m3u_by_id=m3u_by_id,
                        m3u_by_country_name=m3u_by_country_name,
                        m3u_by_country_name_alt=m3u_by_country_name_alt,
                        m3u_by_name_nocountry=m3u_by_name_nocountry,
                        progs_out=progs_out,
                        allow_fuzzy=allow_fuzzy,
                    )
                    seen_custom_epg.update(seen_c)
                    total_progs += progs
                    for t_id, (tier, orig_id) in matched.items():
                        final_matches[t_id] = (tier, orig_id, source_name)
                        remaining_targets.discard(t_id)
                    for orig_id, m_val in meta.items():
                        all_meta[(source_name, orig_id)] = m_val
                except Exception as e:
                    err_text = sanitize_error(e) if sensitive else str(e)
                    if fatal:
                        raise
                    print(f"  Ohitetaan täydentävä lähde {source_name}: {err_text}")
                finally:
                    if os.path.exists(src_path):
                        os.remove(src_path)

            # 1. Päälähde: epgshare01
            run_source("epgshare01", EPG_PRIMARY_SOURCE, default_country="", fatal=True)

            # 2. Täydentävät open-epg.com-lähteet vain maille, joista jäi puuttuvia kanavia
            missing_by_country = {}
            for t_id in remaining_targets:
                ch = all_channels.get(t_id)
                if not ch or not ch["country"]:
                    continue
                if IGNORE_MISSING_PATTERN.search(t_id) or IGNORE_MISSING_PATTERN.search(ch["name"]):
                    continue
                missing_by_country[ch["country"]] = missing_by_country.get(ch["country"], 0) + 1

            needed_countries = sorted(
                (c for c in missing_by_country if c in OPEN_EPG_SOURCES),
                key=lambda c: (COUNTRY_PRIORITY.get(c, 9), -missing_by_country[c]),
            )
            if needed_countries:
                print(f"\nTäydennetään open-epg.com-lähteistä ({len(needed_countries)} maata): {', '.join(needed_countries)}")
                for c in needed_countries:
                    run_source(f"open-epg:{c}", OPEN_EPG_SOURCES[c], default_country=c, fatal=False)

            # 3. Varalähde: Xtream-palveluntarjoajan oma xmltv.php jäljelle jääneille kanaville
            provider_epg = derive_xtream_epg_url(M3U_URL)
            if provider_epg and remaining_targets:
                print("\nKokeillaan palveluntarjoajan omaa EPG-lähdettä jäljelle jääneille kanaville...")
                run_source("provider", provider_epg, default_country="", sensitive=True, fatal=False, allow_fuzzy=False)

        if not final_matches or total_progs == 0:
            raise RuntimeError("Yhtään aktiivista EPG-osumaa ei löytynyt! Vanha EPG säilytetään.")

        out_size_mb = write_final_epg(OUTPUT_FILE, final_matches, all_meta, all_channels, progs_gz_path)

    # Varoitukset custom_map.json-tiedostosta
    for m3u_target, epg_id in custom_entries.items():
        if m3u_target not in final_matches:
            if epg_id.lower() in seen_custom_epg:
                print(f"VAROITUS ({CUSTOM_MAP_FILE}): '{epg_id}' löytyi, mutta sillä ei ollut aktiivisia ohjelmia.")
            else:
                print(f"VAROITUS ({CUSTOM_MAP_FILE}): '{epg_id}' (kanavalle '{m3u_target}') ei löytynyt lähteistä.")

    # Puuttuvien analyysi ja tilastot
    all_missing = sorted(set(all_channels.keys()) - set(final_matches.keys()))
    real_missing = []
    ignored_count = 0
    missing_groups = {}

    for t_id in all_missing:
        ch = all_channels[t_id]
        if IGNORE_MISSING_PATTERN.search(t_id) or IGNORE_MISSING_PATTERN.search(ch["name"]):
            ignored_count += 1
        else:
            real_missing.append(t_id)
            missing_groups[ch["group"]] = missing_groups.get(ch["group"], 0) + 1

    tier_counts = {}
    for tier, _, _ in final_matches.values():
        tier_counts[tier] = tier_counts.get(tier, 0) + 1

    write_report(REPORT_FILE, final_matches, real_missing, all_channels)

    total_real = len(all_channels) - ignored_count
    matched_real = len(set(final_matches.keys()) & set(all_channels.keys()))
    pct = (matched_real / total_real * 100.0) if total_real > 0 else 0.0

    print(f"\nValmis! Tiedoston koko: {out_size_mb:.2f} Mt")
    print(f"Tallennettu {len(final_matches)} kanavaa ja {total_progs} ohjelmaa (kattavuus varsinaisista: {pct:.1f} %).")
    print("Osumat tasoittain (1=custom, 2=tvg-id, 3=maa+nimi, 4=alias, 5=maaton, 6=ydinnimi, 7=sumea):")
    for t in sorted(tier_counts):
        print(f"  Taso {t}: {tier_counts[t]} kanavaa")

    print(f"\nOhitettiin {ignored_count} kpl 24/7-, PPV- ja aikuisviihdekanavaa.")
    print(f"Ilman EPG-osumaa jäi {len(real_missing)} varsinaista kanavaa.")

    if missing_groups:
        print("\nEniten puuttuvia kanavia sisältävät ryhmät (Top 15):")
        for grp, cnt in sorted(missing_groups.items(), key=lambda x: -x[1])[:15]:
            print(f"  - {grp}: {cnt} kpl")

    print("\nEsimerkkejä puuttuvista kanavista (ensimmäiset 60, koko lista epg_report.txt-artifaktissa):")
    for t_id in real_missing[:60]:
        ch = all_channels[t_id]
        print(f"  - [{ch['group']} | maa={ch['country'] or '-'}] {t_id}  (M3U: {ch['name']})")


if __name__ == "__main__":
    build_filtered_epg()
