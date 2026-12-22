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
OPEN_EPG_INDEX_URL = "https://www.open-epg.com/app/guides.php"
IPTVX_CIS_SOURCE = "https://iptvx.one/epg/epg.xml.gz"
OUTPUT_FILE = "epg.xml.gz"
REPORT_FILE = "epg_report.txt"
CUSTOM_MAP_FILE = "custom_map.json"
MAX_OUTPUT_MB = 95.0
IO_BUFFER_BYTES = 1024 * 1024
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Matt Huisman (i.mjh.nz) FAST- ja AU/NZ-lähteet
MJH_SOURCES = [
    ("mjh:plex_us", "https://i.mjh.nz/Plex/us.xml.gz", ["us"]),
    ("mjh:pluto_all", "https://i.mjh.nz/PlutoTV/all.xml.gz", []),
    ("mjh:samsung_all", "https://i.mjh.nz/SamsungTVPlus/all.xml.gz", []),
    ("mjh:au", "https://i.mjh.nz/au/Sydney/epg.xml.gz", ["au"]),
    ("mjh:nz", "https://i.mjh.nz/nz/epg.xml.gz", ["nz"]),
]

# epg.pw maakohtaiset XMLTV-lähteet (käytetään vain maille, joista puuttuu vielä >= 3 lineaarista kanavaa)
EPG_PW_COUNTRY_MAP = {
    "uk": "GB",
    "fi": "FI", "se": "SE", "no": "NO", "dk": "DK", "is": "IS",
    "ie": "IE", "us": "US", "ca": "CA", "de": "DE", "fr": "FR",
    "es": "ES", "pt": "PT", "it": "IT", "nl": "NL", "be": "BE",
    "at": "AT", "ch": "CH", "pl": "PL", "ee": "EE", "lv": "LV",
    "lt": "LT", "cz": "CZ", "sk": "SK", "hu": "HU", "ro": "RO",
    "bg": "BG", "gr": "GR", "tr": "TR", "hr": "HR", "rs": "RS",
    "ba": "BA", "si": "SI", "mk": "MK", "al": "AL", "cy": "CY",
    "ru": "RU", "ua": "UA", "by": "BY", "ge": "GE", "am": "AM",
    "az": "AZ", "kz": "KZ", "uz": "UZ", "au": "AU", "nz": "NZ",
    "za": "ZA", "ng": "NG", "gh": "GH", "ke": "KE", "br": "BR",
    "ar": "AR", "cl": "CL", "co": "CO", "mx": "MX", "pe": "PE",
    "ec": "EC", "bo": "BO", "uy": "UY", "py": "PY", "ve": "VE",
    "do": "DO", "pa": "PA", "sv": "SV", "cr": "CR", "pr": "PR",
    "ae": "AE", "sa": "SA", "qa": "QA", "eg": "EG", "ma": "MA",
    "dz": "DZ", "tn": "TN", "lb": "LB", "jo": "JO", "iq": "IQ",
    "kw": "KW", "bh": "BH", "om": "OM", "il": "IL", "pk": "PK",
    "in": "IN", "bd": "BD", "lk": "LK", "my": "MY", "sg": "SG",
    "ph": "PH", "th": "TH", "id": "ID", "vn": "VN", "kr": "KR",
    "jp": "JP", "hk": "HK", "tw": "TW", "cn": "CN",
}

# Varalista siltä varalta, jos guides.php-hakemiston haku epäonnistuu tilapäisesti
FALLBACK_OPEN_EPG_SOURCES = {
    "fi": ["https://www.open-epg.com/files/finland.xml.gz"],
    "se": ["https://www.open-epg.com/files/sweden.xml.gz"],
    "no": ["https://www.open-epg.com/files/norway.xml.gz"],
    "dk": ["https://www.open-epg.com/files/denmark.xml.gz"],
    "is": ["https://www.open-epg.com/files/iceland.xml.gz"],
    "uk": ["https://www.open-epg.com/files/unitedkingdom.xml.gz"],
    "ie": ["https://www.open-epg.com/files/ireland.xml.gz"],
    "us": ["https://www.open-epg.com/files/unitedstates.xml.gz"],
    "ca": ["https://www.open-epg.com/files/canada.xml.gz"],
    "de": ["https://www.open-epg.com/files/germany.xml.gz"],
    "fr": ["https://www.open-epg.com/files/france.xml.gz"],
    "es": ["https://www.open-epg.com/files/spain.xml.gz"],
    "pt": ["https://www.open-epg.com/files/portugal.xml.gz"],
    "it": ["https://www.open-epg.com/files/italy.xml.gz"],
    "nl": ["https://www.open-epg.com/files/netherlands.xml.gz"],
    "be": ["https://www.open-epg.com/files/belgium.xml.gz"],
    "at": ["https://www.open-epg.com/files/austria.xml.gz"],
    "ch": ["https://www.open-epg.com/files/switzerland.xml.gz"],
    "pl": ["https://www.open-epg.com/files/poland.xml.gz"],
    "ee": ["https://www.open-epg.com/files/estonia.xml.gz"],
    "lv": ["https://www.open-epg.com/files/latvia.xml.gz"],
    "lt": ["https://www.open-epg.com/files/lithuania.xml.gz"],
    "cz": ["https://www.open-epg.com/files/czech.xml.gz"],
    "sk": ["https://www.open-epg.com/files/slovakia.xml.gz"],
    "hu": ["https://www.open-epg.com/files/hungary.xml.gz"],
    "ro": ["https://www.open-epg.com/files/romania.xml.gz"],
    "bg": ["https://www.open-epg.com/files/bulgaria.xml.gz"],
    "gr": ["https://www.open-epg.com/files/greece.xml.gz"],
    "tr": ["https://www.open-epg.com/files/turkey.xml.gz"],
    "hr": ["https://www.open-epg.com/files/croatia.xml.gz"],
    "rs": ["https://www.open-epg.com/files/serbia.xml.gz"],
    "ba": ["https://www.open-epg.com/files/bosnia.xml.gz"],
    "si": ["https://www.open-epg.com/files/slovenia.xml.gz"],
    "mk": ["https://www.open-epg.com/files/macedonia.xml.gz"],
    "al": ["https://www.open-epg.com/files/albania.xml.gz"],
    "cy": ["https://www.open-epg.com/files/cyprus.xml.gz"],
    "ru": ["https://www.open-epg.com/files/russia.xml.gz"],
    "ua": ["https://www.open-epg.com/files/ukraine.xml.gz"],
    "by": ["https://www.open-epg.com/files/belarus.xml.gz"],
    "ge": ["https://www.open-epg.com/files/georgia.xml.gz"],
    "au": ["https://www.open-epg.com/files/australia.xml.gz"],
    "nz": ["https://www.open-epg.com/files/newzealand.xml.gz"],
    "za": ["https://www.open-epg.com/files/southafrica.xml.gz"],
    "ng": ["https://www.open-epg.com/files/nigeria.xml.gz"],
    "gh": ["https://www.open-epg.com/files/ghana.xml.gz"],
    "br": ["https://www.open-epg.com/files/brazil.xml.gz"],
    "ar": ["https://www.open-epg.com/files/argentina.xml.gz"],
    "cl": ["https://www.open-epg.com/files/chile.xml.gz"],
    "co": ["https://www.open-epg.com/files/colombia.xml.gz"],
    "mx": ["https://www.open-epg.com/files/mexico.xml.gz"],
    "pe": ["https://www.open-epg.com/files/peru.xml.gz"],
    "ec": ["https://www.open-epg.com/files/ecuador.xml.gz"],
    "bo": ["https://www.open-epg.com/files/bolivia.xml.gz"],
    "uy": ["https://www.open-epg.com/files/uruguay.xml.gz"],
    "py": ["https://www.open-epg.com/files/paraguay.xml.gz"],
    "ve": ["https://www.open-epg.com/files/venezuela.xml.gz"],
    "do": ["https://www.open-epg.com/files/dominican.xml.gz"],
    "pa": ["https://www.open-epg.com/files/panama.xml.gz"],
    "sv": ["https://www.open-epg.com/files/elsalvador.xml.gz"],
    "cr": ["https://www.open-epg.com/files/costarica.xml.gz"],
    "ae": ["https://www.open-epg.com/files/uae.xml.gz"],
    "sa": ["https://www.open-epg.com/files/saudiarabia.xml.gz"],
    "qa": ["https://www.open-epg.com/files/qatar.xml.gz"],
    "eg": ["https://www.open-epg.com/files/egypt.xml.gz"],
    "ma": ["https://www.open-epg.com/files/morocco.xml.gz"],
    "ps": ["https://www.open-epg.com/files/palestine.xml.gz"],
    "il": ["https://www.open-epg.com/files/israel.xml.gz"],
    "pk": ["https://www.open-epg.com/files/pakistan.xml.gz"],
    "in": ["https://www.open-epg.com/files/india.xml.gz"],
    "my": ["https://www.open-epg.com/files/malaysia.xml.gz"],
    "sg": ["https://www.open-epg.com/files/singapore.xml.gz"],
    "ph": ["https://www.open-epg.com/files/philippines.xml.gz"],
    "th": ["https://www.open-epg.com/files/thailand.xml.gz"],
    "id": ["https://www.open-epg.com/files/indonesia.xml.gz"],
    "vn": ["https://www.open-epg.com/files/vietnam.xml.gz"],
    "kr": ["https://www.open-epg.com/files/southkorea.xml.gz"],
    "jp": ["https://www.open-epg.com/files/japan.xml.gz"],
}

# Maatunnukset -> 2-kirjaiminen maakoodi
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
    "cz": "cz", "cze": "cz", "czech": "cz", "czechia": "cz",
    "sk": "sk", "svk": "sk", "slovakia": "sk",
    "hu": "hu", "hun": "hu", "hungary": "hu",
    "ro": "ro", "rou": "ro", "rom": "ro", "romania": "ro",
    "bg": "bg", "bgr": "bg", "bul": "bg", "bulgaria": "bg",
    "hr": "hr", "hrv": "hr", "cro": "hr", "croatia": "hr", "hrvatska": "hr",
    "rs": "rs", "srb": "rs", "sr": "rs", "serbia": "rs", "srbija": "rs",
    "ba": "ba", "bih": "ba", "bosnia": "ba",
    "si": "si", "svn": "si", "slo": "si", "slovenia": "si",
    "al": "al", "alb": "al", "albania": "al",
    "mk": "mk", "mkd": "mk", "macedonia": "mk",
    "me": "me", "mne": "me", "montenegro": "me",
    "md": "md", "mda": "md", "moldova": "md",
    "xk": "xk", "kosovo": "xk",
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
    "py": "py", "pry": "py", "paraguay": "py",
    "ve": "ve", "ven": "ve", "venezuela": "ve",
    "bo": "bo", "bol": "bo", "bolivia": "bo",
    "cr": "cr", "cri": "cr", "costa rica": "cr",
    "sv": "sv", "slv": "sv", "el salvador": "sv",
    "pa": "pa", "pan": "pa", "panama": "pa",
    "do": "do", "dom": "do", "dominican": "do", "dominican republic": "do",
    "gt": "gt", "gtm": "gt", "guatemala": "gt",
    "hn": "hn", "hnd": "hn", "honduras": "hn",
    "ni": "ni", "nic": "ni", "nicaragua": "ni",
    "pr": "pr", "puerto rico": "pr",
    "cu": "cu", "cub": "cu", "cuba": "cu",
    "ht": "ht", "hti": "ht", "haiti": "ht",
    "jm": "jm", "jamaica": "jm",
    "tt": "tt", "trinidad": "tt",
    "bs": "bs", "bahamas": "bs",
    "bb": "bb", "barbados": "bb",
    "gy": "gy", "guyana": "gy",
    "aw": "aw", "aruba": "aw",
    "curacao": "cw",
    "za": "za", "zaf": "za", "south africa": "za", "dstv": "za",
    "ng": "ng", "nga": "ng", "nigeria": "ng",
    "gh": "gh", "gha": "gh", "ghana": "gh",
    "ke": "ke", "ken": "ke", "kenya": "ke",
    "ug": "ug", "uga": "ug", "uganda": "ug",
    "tz": "tz", "tza": "tz", "tanzania": "tz",
    "sn": "sn", "sen": "sn", "senegal": "sn",
    "cm": "cm", "cmr": "cm", "cameroon": "cm",
    "ci": "ci", "civ": "ci", "ivory coast": "ci",
    "et": "et", "eth": "et", "ethiopia": "et",
    "ao": "ao", "ago": "ao", "angola": "ao",
    "mz": "mz", "moz": "mz", "mozambique": "mz",
    "zw": "zw", "zwe": "zw", "zimbabwe": "zw",
    "rw": "rw", "rwa": "rw", "rwanda": "rw",
    "so": "so", "som": "so", "somalia": "so",
    "sudan": "sd",
    "congo": "cd",
    "in": "in", "ind": "in", "india": "in",
    "pk": "pk", "pak": "pk", "pakistan": "pk",
    "bd": "bd", "bgd": "bd", "bangladesh": "bd",
    "lk": "lk", "lka": "lk", "sri lanka": "lk",
    "id": "id", "idn": "id", "indonesia": "id",
    "my": "my", "mys": "my", "malaysia": "my",
    "sg": "sg", "sgp": "sg", "singapore": "sg",
    "ph": "ph", "phl": "ph", "philippines": "ph",
    "th": "th", "tha": "th", "thailand": "th",
    "vn": "vn", "vnm": "vn", "vietnam": "vn",
    "kh": "kh", "khm": "kh", "cambodia": "kh",
    "laos": "la",
    "jp": "jp", "jpn": "jp", "japan": "jp",
    "kr": "kr", "kor": "kr", "korea": "kr", "south korea": "kr",
    "cn": "cn", "chn": "cn", "china": "cn",
    "hk": "hk", "hkg": "hk", "hong kong": "hk",
    "tw": "tw", "twn": "tw", "taiwan": "tw",
    "il": "il", "isr": "il", "israel": "il",
    "ps": "ps", "pse": "ps", "palestine": "ps",
    "ae": "ae", "uae": "ae", "emirates": "ae",
    "sa": "sa", "ksa": "sa", "saudi": "sa", "saudi arabia": "sa",
    "eg": "eg", "egy": "eg", "egypt": "eg",
    "ma": "ma", "mar": "ma", "morocco": "ma",
    "dz": "dz", "dza": "dz", "algeria": "dz",
    "tn": "tn", "tun": "tn", "tunisia": "tn",
    "ly": "ly", "lby": "ly", "libya": "ly",
    "qa": "qa", "qat": "qa", "qatar": "qa",
    "kw": "kw", "kwt": "kw", "kuwait": "kw",
    "om": "om", "omn": "om", "oman": "om",
    "bh": "bh", "bhr": "bh", "bahrain": "bh",
    "ye": "ye", "yem": "ye", "yemen": "ye",
    "iq": "iq", "irq": "iq", "iraq": "iq",
    "jo": "jo", "jor": "jo", "jordan": "jo",
    "lb": "lb", "lbn": "lb", "lebanon": "lb",
    "sy": "sy", "syr": "sy", "syria": "sy",
    "ir": "ir", "irn": "ir", "iran": "ir",
    "afg": "af", "afghanistan": "af",
    "ge": "ge", "georgia": "ge",
    "az": "az", "aze": "az", "azerbaijan": "az",
    "am": "am", "arm": "am", "armenia": "am",
    "kz": "kz", "kaz": "kz", "kazakhstan": "kz",
    "kg": "kg", "kgz": "kg", "kyrgyzstan": "kg",
    "uz": "uz", "uzb": "uz", "uzbekistan": "uz",
    "tj": "tj", "tjk": "tj", "tajikistan": "tj",
}
KNOWN_EPG_COUNTRIES = set(COUNTRY_ALIASES.values())
SHORT_COUNTRY_CODES = "|".join(sorted((k for k in COUNTRY_ALIASES if len(k) <= 3), key=len, reverse=True))
LONG_COUNTRY_NAMES = "|".join(sorted((re.escape(k) for k in COUNTRY_ALIASES if len(k) > 3), key=len, reverse=True))

OPEN_EPG_SLUG_TO_COUNTRY = {
    re.sub(r"[^a-z]", "", k.lower()): v for k, v in COUNTRY_ALIASES.items()
}
OPEN_EPG_SLUG_TO_COUNTRY.update({
    "unitedarabemirates": "ae",
    "greatbritain": "uk",
    "britain": "uk",
    "czechrepublic": "cz",
    "bosniaandherzegovina": "ba",
    "bosniaherzegovina": "ba",
    "northmacedonia": "mk",
    "cotedivoire": "ci",
    "trinidadandtobago": "tt",
    "democraticrepublicofthecongo": "cd",
    "drcongo": "cd",
    "dominicanrep": "do",
    "dominicana": "do",
    "republicadominicana": "do",
    "hongkong": "hk",
    "southkorea": "kr",
    "northkorea": "kp",
    "newzealand": "nz",
    "southafrica": "za",
    "saudiarabia": "sa",
    "srilanka": "lk",
    "costarica": "cr",
    "elsalvador": "sv",
    "puertorico": "pr",
    "unitedstates": "us",
    "unitedkingdom": "uk",
    "plex": "us",
    "pluto": "us",
    "plutotv": "us",
    "tubi": "us",
    "tubitv": "us",
    "roku": "us",
    "xumo": "us",
    "samsung": "us",
    "samsungtvplus": "us",
    "distrotv": "us",
    "arab": "_ar",
    "arabia": "_ar",
    "arabic": "_ar",
    "middleeast": "_ar",
    "mena": "_ar",
    "osn": "_ar",
    "bein": "_ar",
    "latam": "_lam",
    "latin": "_lam",
    "latinamerica": "_lam",
    "africa": "_af",
    "caribbean": "_car",
    "exyu": "_exyu",
    "balkans": "_exyu",
    "sports": "_global",
    "sport": "_global",
    "world": "_global",
    "international": "_global",
    "rakuten": "_global",
})

REGIONAL_GROUP_COUNTRIES = [
    (re.compile(r"\b(?:gulf|osn|mbc|arabic|bein|thamanya|al-majd)\b", re.IGNORECASE),
     ["ae", "sa", "qa", "eg", "kw", "om", "bh", "lb", "jo", "ps", "iq", "ma", "dz", "tn", "sy", "ly", "ye"]),
    (re.compile(r"\bjordan\b.*\bpalestine\b|\bpalestine\b", re.IGNORECASE), ["jo", "ps", "eg", "ae", "sa"]),
    (re.compile(r"\bcaribbean\b", re.IGNORECASE), ["jm", "do", "pr", "tt", "cu", "ht", "bs", "bb", "gy", "aw", "cw", "us"]),
    (re.compile(r"\b(?:latino|peliculas|culturales|noticias)\b", re.IGNORECASE),
     ["mx", "co", "ar", "cl", "pe", "ve", "ec", "bo", "py", "uy", "cr", "sv", "pa", "do", "gt", "hn", "ni", "pr", "us"]),
    (re.compile(r"\bafrica\b", re.IGNORECASE),
     ["za", "ng", "gh", "ke", "ug", "tz", "sn", "cm", "ci", "et", "ao", "mz", "zw", "rw", "so", "sd", "cd", "fr"]),
    (re.compile(r"\bex-yu\b", re.IGNORECASE), ["rs", "hr", "ba", "si", "me", "mk"]),
    (re.compile(r"\bkurdistan\b", re.IGNORECASE), ["iq", "tr", "ir", "sy"]),
    (re.compile(r"\binternational\s+us\b", re.IGNORECASE), ["in", "pk", "uk", "us", "ca"]),
    (re.compile(r"\b(?:music\s+package|sport\s+package)\b", re.IGNORECASE), ["uk", "us", "za", "hk", "my", "cy", "ca"]),
]

MULTI_COUNTRY_GROUP_RE = re.compile(
    r"(?:australia\s*&\s*new\s+zealand|srbija/crna\s+gora|jordan\s*&\s*palestine|"
    r"hub\s+premier|international|sport\s+package|music\s+package|"
    r"arabic|africa|caribbean|latino|gulf|ex-yu)",
    re.IGNORECASE,
)

EXTRA_TRAILING_CODES = {"lam", "doc", "af", "car", "krd"}
ALL_TRAILING_CODES = sorted(set(k for k in COUNTRY_ALIASES if len(k) <= 3) | EXTRA_TRAILING_CODES, key=len, reverse=True)
ALL_TRAILING_UPPER_RE = re.compile(rf"\s+({'|'.join(c.upper() for c in ALL_TRAILING_CODES)})\+?\s*$")

AMBIGUOUS_UPPER_WORDS = {
    "at", "be", "do", "in", "is", "it", "me", "my", "no", "id", "pa", "ma", "am",
    "us", "al", "ar", "bo", "so", "et", "tn", "om", "ci", "bs", "bb", "tt",
}
COUNTRY_PRIORITY = {"fi": 0, "se": 1, "no": 1, "dk": 1, "uk": 2, "us": 2, "de": 3, "nl": 3, "fr": 3, "ca": 4, "ie": 4}
PRIORITY_KEEP_FULL = {"fi", "se", "no", "dk", "uk", "ie", "us", "ca", "de", "nl", "fr"}
LATAM_COUNTRIES = {"ar", "cl", "co", "pe", "mx", "uy", "bo", "ec", "ve", "cr", "sv", "pa", "do", "py", "gt", "hn", "ni", "pr"}
EURO_STAR_COUNTRIES = {"fi", "se", "no", "dk", "be", "pt", "si", "al", "tr", "bg", "gr", "hr", "rs", "ba", "mk", "nl", "pl", "it", "es", "de"}
CIS_COUNTRIES = ["ru", "ua", "by", "kz", "kg", "uz", "tj", "am", "ge", "az", "ee", "lv", "lt"]
CIS_PHONETIC_COUNTRIES = {"ru", "ua", "by", "kz", "kg", "uz", "tj"}
CYRILLIC_COUNTRIES = {"ru", "ua", "by", "bg", "rs", "mk", "kz", "kg", "tj"}
ARAB_COUNTRIES = ["ae", "sa", "qa", "eg", "lb", "jo", "kw", "bh", "om", "iq", "ma", "dz", "tn", "sy", "ps"]

US_STATE_CODES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL",
    "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT",
    "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI",
    "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY", "DC", "PR",
}
US_STATE_PREFIX_RE = re.compile(r"^([A-Z]{2})(?:-[A-Z]{2})?\s*\|\s*")
US_GROUP_END_RE = re.compile(r"\bUS$", re.IGNORECASE)

ARABIC_GROUP_RE = re.compile(
    r"\b(?:arabic|ar\s+north|al-majd|bein|osn|shahid|rotana|mbc|egypt|saudi|qatar|iraq|jordan|palestine|lebanon|morocco|algeria|tunisia|syria|kuwait|oman|bahrain|gulf|thamanya|sudan)\b",
    re.IGNORECASE,
)
US_LOCAL_GROUP_RE = re.compile(
    r"\b(?:abc|cbs|nbc|fox|pbs|cw|my\s+local|univision|telemundo|tubi|united\s+states|us\s+local|news\s+us|entertainment\s+us|sports\s+us)\b",
    re.IGNORECASE,
)

SMALL_CAPS_MAP = {
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e", "ꜰ": "f", "ɢ": "g",
    "ʜ": "h", "ɪ": "i", "ᴊ": "j", "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n",
    "ᴏ": "o", "ᴘ": "p", "ʀ": "r", "ꜱ": "s", "ᴛ": "t", "ᴜ": "u", "ᴠ": "v",
    "ᴡ": "w", "ʏ": "y", "ᴢ": "z",
}

EXTRA_FOLD_MAP = str.maketrans({
    "ø": "o", "æ": "ae", "ß": "ss", "ł": "l", "đ": "d", "ı": "i", "ð": "d", "þ": "th",
})

CYRILLIC_TRANSLIT = str.maketrans({
    "а": "a", "б": "b", "в": "v", "г": "g", "ґ": "g", "д": "d", "е": "e", "є": "ye",
    "ё": "e", "ж": "zh", "з": "z", "и": "i", "і": "i", "ї": "yi", "й": "y", "к": "k",
    "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t",
    "у": "u", "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
})
HAS_CYRILLIC_RE = re.compile(r"[\u0400-\u04FF]")

US_KNOWN_STATION_CALLSIGNS = {
    "fox5newyork": ("WNYW", "", "fox"),
    "fox11losangeles": ("KTTV", "", "fox"),
    "fox13seattle": ("KCPQ", "", "fox"),
    "fox5washingtondc": ("WTTG", "", "fox"),
    "tmj4newsmilwaukee": ("WTMJ", "", "nbc"),
    "q2newsbillings": ("KTVQ", "", "cbs"),
    "pbsgpb": ("WGTV", "", "pbs"),
    "atlantapbsgpb": ("WGTV", "", "pbs"),
    "pbsgbh": ("WGBH", "", "pbs"),
    "bostonpbsgbh": ("WGBH", "", "pbs"),
    "pbskidsgbh": ("WGBH", "2", "pbs"),
    "bostonpbskidsgbh": ("WGBH", "2", "pbs"),
    "pbsnorthcarolina": ("WUNC", "", "pbs"),
    "rockymountainpbskids": ("KRMA", "2", "pbs"),
    "pbs15kbbssandiego": ("KPBS", "", "pbs"),
    "cbsnewsphilly": ("KYW", "", "cbs"),
    "cbsnminnesota": ("WCCO", "", "cbs"),
}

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
    ("fi", "viasatsport"): ["vsport1suomi", "vsportplussuomi"],
    ("fi", "vsport1"): ["vsport1suomi", "vsportplussuomi"],
    ("fi", "viaplaysport"): ["vsport1suomi", "viaplaysport"],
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
    ("se", "dagensindustritv"): ["ditv"],
    ("dk", "plutotvworldpokertour"): ["worldpokertour"],
    ("ee", "etv1"): ["etv"],
    ("is", "synex1"): ["siminnsport"],
    ("is", "synex2"): ["siminnsport2"],
    ("is", "synsport1"): ["stod2sport", "stod2sport1"],
    ("is", "synsport2"): ["stod2sport2"],
    ("is", "synsport3"): ["stod2sport3"],
    ("is", "synsport4"): ["stod2sport4"],
    ("is", "synsport5"): ["stod2sport5"],
    ("is", "synsport6"): ["stod2sport6"],
    ("is", "stod2golf"): ["golfstodin"],
    ("uk", "bbc1"): ["bbcone"],
    ("uk", "bbc2"): ["bbctwo"],
    ("uk", "bbc3"): ["bbcthree"],
    ("uk", "bbc4"): ["bbcfour"],
    ("uk", "bbcworldnews"): ["bbcnews"],
    ("uk", "btsport1"): ["tntsports1"],
    ("uk", "btsport2"): ["tntsports2"],
    ("uk", "btsport3"): ["tntsports3"],
    ("uk", "btsport4"): ["tntsports4"],
    ("uk", "btsportultimate"): ["tntsportsultimate"],
    ("uk", "viaplaysports1"): ["premiersports1"],
    ("uk", "viaplaysports2"): ["premiersports2"],
    ("uk", "viaplay1"): ["premiersports1"],
    ("uk", "viaplay2"): ["premiersports2"],
    ("uk", "skysportsarena"): ["skysportsplus"],
    ("uk", "skysportspl"): ["skysportspremierleague"],
    ("uk", "skysportsme"): ["skysportsmainevent"],
    ("uk", "skycinemadisney"): ["skycinemafamily"],
    ("uk", "watch"): ["uw", "uandw"],
    ("uk", "watchplus1"): ["uwplus1", "uandwplus1"],
    ("uk", "talk"): ["talktv", "talkradio"],
    ("uk", "smithsonian"): ["smithsonianchannel"],
    ("uk", "cbsdrama"): ["legendxtra", "truecrime"],
    ("uk", "itvborderscotland"): ["itv1border", "itvborder"],
    ("uk", "itvmeridianeast"): ["itv1meridian", "itvmeridian"],
    ("uk", "mtvbase"): ["mtv90s"],
    ("uk", "ch4"): ["channel4"],
    ("uk", "ch5"): ["channel5"],
    ("uk", "itv"): ["itv1"],
    ("us", "abc7newyork"): ["wabc", "wabctv"],
    ("us", "ideast"): ["investigationdiscovery"],
    ("us", "idwest"): ["investigationdiscoverywest", "investigationdiscovery"],
    ("us", "gsn"): ["gameshownetwork", "gameshow"],
    ("us", "gameshowgsn"): ["gameshownetwork", "gameshow"],
    ("us", "gsnwest"): ["gameshownetwork", "gameshow"],
    ("us", "aewest"): ["aande", "ae", "aandewest"],
    ("us", "aandewest"): ["aande", "ae"],
    ("us", "eeast"): ["eentertainment", "e"],
    ("us", "natgeowildeast"): ["nationalgeographicwild", "natgeowild"],
    ("us", "hbo2west"): ["hbo2"],
    ("us", "nbcgolfchannel"): ["golfchannel"],
    ("us", "sportsbayareanbcsbah"): ["nbcsportsbayarea"],
    ("us", "lifetimemovieeastlmn"): ["lmn"],
    ("us", "espnsecnetwork"): ["secnetwork"],
    ("us", "secespn"): ["secnetwork"],
    ("us", "betw"): ["betwest", "bet"],
    ("us", "mtvw"): ["mtvwest", "mtv"],
    ("us", "cinemax5starmax"): ["5starmax"],
    ("us", "cinemaxactionmax"): ["actionmax", "cinemaxaction"],
    ("us", "cinemaxmoremax"): ["moremax"],
    ("us", "cinemaxmoremaxwest"): ["moremaxwest", "moremax"],
    ("us", "cinemaxmoviemax"): ["moviemax"],
    ("us", "cinemaxthrillermax"): ["thrillermax"],
    ("us", "nbcsportswashington"): ["monumentalsportsnetwork"],
    ("us", "mnmtnbcsportswashington"): ["monumentalsportsnetwork"],
    ("us", "mnmt2nbcsportswashingtonplus"): ["monumentalsportsnetwork2", "monumentalsportsnetwork"],
    ("us", "snysports"): ["snysportsnetnewyork", "sny"],
    ("us", "chicagosportsnetworkchsn"): ["chicagosportsnetwork"],
    ("us", "chicagosportsnetworkchsnplus"): ["chicagosportsnetworkplus", "chicagosportsnetwork"],
    ("us", "nbcsportschicagoplus"): ["chicagosportsnetworkplus", "chicagosportsnetwork"],
    ("us", "foxsportsohio"): ["fanduelsportsnetworkohio", "ballysportsohio"],
    ("us", "ballysportsarizona"): ["arizonasfamilysports", "fanduelsportsnetworkarizona"],
    ("us", "ballysportsarizonaplus"): ["arizonasfamilysports", "fanduelsportsnetworkarizonaextra"],
    ("us", "ballysportssandiegoplus"): ["fanduelsportsnetworksocal", "ballysportssocal"],
    ("us", "nextlevelsportsnlse"): ["nextlevelsports"],
    ("us", "cbsnewsphilly"): ["cbsnewsphiladelphia"],
    ("us", "cbsnminnesota"): ["cbsnewsminnesota"],
    ("us", "cheddarnews"): ["cheddar"],
    ("us", "newsyscrippsnews"): ["scrippsnews"],
    ("us", "univison"): ["univision"],
    ("us", "willowcricketextra"): ["willowxtra", "willow2"],
    ("us", "willow2"): ["willowxtra", "willowextra"],
    ("us", "msgalt1"): ["msgplus", "msg", "msgsn"],
    ("us", "msgalt2"): ["msg2", "msgsn2"],
    ("us", "msgalt3"): ["msg3", "msg2"],
    ("us", "msgsportsnet"): ["msgsn", "msgplus"],
    ("us", "masn2"): ["midatlanticsportsnetwork2", "masn2"],
    ("us", "t2"): ["tennischannel2", "t2"],
    ("us", "tvg2network"): ["fanduelracing", "tvg2"],
    ("us", "vsin"): ["vegasstatsinformationnetwork", "vsin"],
    ("us", "roartbd"): ["tbd", "roar"],
    ("us", "impactwrestlingchannel"): ["tnawrestling", "impactwrestling"],
    ("us", "beinsportslaliga"): ["beinsportsxtra", "beinsportsespanol"],
    ("us", "spectrumnew1madison"): ["spectrumnews1wisconsin", "spectrumnews1madison"],
    ("us", "spectrumnew1milwaukee"): ["spectrumnews1milwaukee", "spectrumnews1wisconsin"],
    ("us", "spectrumnews1albanycapitalregion"): ["spectrumnews1capitalregion", "spectrumnewsalbany"],
    ("us", "spectrumnewsalbany"): ["spectrumnews1capitalregion"],
    ("us", "spectrumnoticiasny1"): ["ny1noticias", "spectrumnoticias"],
    ("us", "ebonytv"): ["ebonytvbylionsgate"],
    ("us", "afroland"): ["afrolandtv"],
    ("us", "galxytv"): ["galaxytv"],
    ("in", "andtv"): ["&tv", "andtv"],
    ("in", "andpictures"): ["&pictures", "andpictures"],
    ("in", "andprive"): ["&prive", "andprive"],
    ("in", "andexplorer"): ["&xplor", "andxplor"],
    ("in", "colors"): ["colorstv"],
    ("in", "cnplus"): ["cartoonnetworkplus", "cartoonnetwork"],
    ("in", "ddnational"): ["dd1", "ddnational"],
    ("in", "ddbharti"): ["ddbharati"],
    ("in", "sonybbc"): ["sonybbcearth"],
    ("in", "sony"): ["set", "sonyentertainmenttelevision", "sonytv"],
    ("in", "starjhalsamovies"): ["jalshamovies", "starjalshamovies"],
    ("in", "starjalshamovies"): ["jalshamovies"],
    ("in", "starparvah"): ["starpravah"],
    ("in", "aajtaktez"): ["goodnewstoday", "tez"],
    ("in", "dilliaajtakk"): ["dilliaajtak"],
    ("in", "cnbctv18news"): ["cnbctv18"],
    ("in", "timesnownews"): ["timesnow"],
    ("in", "wionnews"): ["wion"],
    ("in", "pogokids"): ["pogo"],
    ("in", "adhtiyatv"): ["adithyatv"],
    ("in", "chardikalahtimestv"): ["chardiklatimetv"],
    ("in", "amrithatv"): ["amritatv"],
    ("pk", "humsitary"): ["humsitaray"],
    ("pk", "filamx"): ["filmax"],
    ("my", "ch5"): ["channel5"],
    ("my", "ch8"): ["channel8"],
    ("my", "chu"): ["channelu"],
    ("my", "sportsspotv"): ["spotv"],
    ("my", "sportsspotv2"): ["spotv2"],
    ("ru", "1kanal"): ["pervyykanal", "pervyjkanal", "pervykanal", "1tv", "pervyj"],
    ("ru", "5kanal"): ["pyatyykanal", "pyatyjkanal", "5tv", "pyatyj"],
    ("ru", "8kanal"): ["8kanal", "vosmoykanal"],
    ("ru", "russia1"): ["rossiya1"],
    ("ru", "tvcenter"): ["tvts", "tvc", "tvtsentr"],
    ("ru", "pyatnica"): ["pyatnitsa"],
    ("ru", "kxl"): ["khl", "khltv"],
    ("ru", "chetv"): ["che"],
    ("ru", "perets"): ["che", "perets"],
    ("ru", "autoplus"): ["avtoplyus", "avtoplus"],
    ("ru", "boets"): ["matchboets", "boets"],
    ("ru", "domashniytv"): ["domashniy"],
    ("ru", "kinoxit"): ["kinohit"],
    ("ru", "kinomix"): ["kinomiks"],
    ("ru", "mulyt"): ["mult"],
    ("ru", "mustv"): ["muztv"],
    ("ru", "rbc"): ["rbk"],
    ("ru", "tvxxi"): ["tv21", "tvxxi"],
    ("ru", "oxota"): ["ohotairybalka", "ohotairibalka", "ohota"],
    ("ru", "dikayaribalka"): ["dikayarybalka"],
    ("ru", "matchfootball1"): ["matchfutbol1"],
    ("ru", "matchfootball2"): ["matchfutbol2"],
    ("ru", "matchfootball3"): ["matchfutbol3"],
    ("ru", "vijutvrussian"): ["vijutv1000russkoyekino", "tv1000russkoekino"],
    ("ru", "vijupremier"): ["vijupremiere", "vippremiere"],
    ("ru", "vijumegahit"): ["vijumegahit", "vipmegahit"],
    ("ru", "vijuserial"): ["vijuserial", "vipserial"],
    ("ru", "kultura"): ["rossiyak", "rossiyakultura"],
    ("ua", "hth"): ["ntn"],
    ("ua", "ctb"): ["stb"],
    ("ua", "pryamoy"): ["pryamiy", "pryamyy"],
    ("ua", "m1"): ["m1"],
    ("ua", "m2"): ["m2"],
    ("it", "raidue"): ["rai2"],
    ("it", "cartonito"): ["cartoonito"],
    ("it", "laziochannel"): ["laziostylechannel"],
    ("es", "tdp"): ["teledeporte"],
    ("es", "mbaloncesto"): ["movistarbaloncesto", "movistarplusbaloncesto"],
    ("es", "mbaloncesto2"): ["movistarbaloncesto2"],
    ("es", "mbaloncesto3"): ["movistarbaloncesto3"],
    ("pt", "mtv00"): ["mtv00s"],
    ("pt", "tvi24"): ["cnnportugal"],
    ("pl", "mtv00"): ["mtv00s"],
    ("hu", "m1magyartv"): ["m1"],
    ("hu", "m2magyartv"): ["m2"],
    ("hu", "duna1"): ["duna"],
    ("hu", "sonymovie"): ["viasatfilm"],
    ("hu", "humor"): ["humorplus"],
    ("hu", "sorozat"): ["sorozatplus"],
    ("hu", "spikehungary"): ["teenick", "paramountnetwork"],
    ("ro", "pro2"): ["acasa"],
    ("ro", "realitateatv"): ["realitateaplus"],
    ("ro", "divauniversal"): ["diva"],
    ("fr", "cineclassic"): ["cineplusclassic"],
    ("fr", "cineclassics"): ["cineplusclassic"],
    ("fr", "cineemotion"): ["cineplusemotion"],
    ("fr", "cinefamily"): ["cineplusfamily"],
    ("fr", "cinefestival"): ["cineplusfestival", "cineplusclub"],
    ("fr", "cinefrisson"): ["cineplusfrisson"],
    ("fr", "cineplusocs"): ["ocs", "cineplusocs"],
    ("fr", "lequipe21"): ["lequipe"],
    ("fr", "planete"): ["planeteplus"],
    ("fr", "planeteaventure"): ["planeteplusaventure"],
    ("fr", "planeteci"): ["planetepluscrime"],
    ("fr", "piwi"): ["piwiplus"],
    ("fr", "infosport"): ["infosportplus"],
    ("fr", "teletoon1"): ["teletoonplus1"],
    ("fr", "ligue1plus1"): ["ligue1plus"],
    ("fr", "m6musichits"): ["m6music"],
    ("fr", "abmoteurs"): ["automotolachaine", "automoto"],
    ("fr", "equidialive"): ["equidia"],
    ("fr", "paramountchanneldecale"): ["paramountnetworkdecale", "paramountchannel"],
    ("fr", "paramountdecale"): ["paramountnetworkdecale", "paramountchannel"],
    ("fr", "tmc1"): ["tmc"],
    ("fr", "ellegirls"): ["ellegirl"],
    ("fr", "manga"): ["mangas"],
    ("fr", "telemelody"): ["melody"],
    ("fr", "vh1classic"): ["mtv80s"],
    ("fr", "nickelodeon4teen"): ["nickelodeonteen"],
    ("fr", "france3noa"): ["noa", "france3noa"],
    ("fr", "bfmlyonmetropole"): ["bfmlyon"],
    ("fr", "publicsenat"): ["lcppublicsenat", "lcp"],
    ("fr", "lcpan24"): ["lcppublicsenat", "lcp"],
    ("fr", "rmclife25"): ["rmclife", "cherie25"],
    ("fr", "rmcsport3"): ["rmcsportlive3"],
    ("fr", "rmcsport4"): ["rmcsportlive4"],
    ("fr", "f3bnormandie"): ["france3bassenormandie", "france3normandie"],
    ("fr", "f3champardenne"): ["france3champagneardenne"],
    ("fr", "f3corseviastella"): ["france3corseviastella", "france3corse"],
    ("fr", "f3nordpdc"): ["france3nordpasdecalais"],
    ("fr", "f3parisidf"): ["france3parisiledefrance"],
    ("fr", "f3poitouchar"): ["france3poitoucharentes"],
    ("fr", "f3languedocroussillon"): ["france3languedocroussillon"],
    ("de", "hessischerrundfunk"): ["hrfernsehen"],
    ("de", "ndrfernsehenmecklenburgvorpommern"): ["ndrmv", "ndrfernsehenmv", "ndr"],
    ("de", "rtlhamburgandschleswigholstein"): ["rtlnord", "rtl"],
    ("de", "rtlhamburgschleswigholstein"): ["rtlnord", "rtl"],
    ("de", "skycinema1"): ["skycinemapremieren"],
    ("de", "skycinemaplus24"): ["skycinemapremierenplus24", "skycinemapremieren"],
    ("de", "skycinema24"): ["skycinemapremierenplus24", "skycinemapremieren"],
    ("de", "skycinemabestof"): ["skycinemahighlights"],
    ("de", "sonyaxntv"): ["axnblack", "axn"],
    ("at", "orf2b"): ["orf2burgenland", "orf2"],
    ("at", "orf2k"): ["orf2karnten", "orf2"],
    ("at", "orf2o"): ["orf2oberosterreich", "orf2"],
    ("at", "orf2s"): ["orf2salzburg", "orf2"],
    ("at", "orf2st"): ["orf2steiermark", "orf2"],
    ("at", "orf2t"): ["orf2tirol", "orf2"],
    ("be", "q2"): ["vtm2"],
    ("be", "caz"): ["vtm4"],
    ("be", "l1mburg"): ["l1tv"],
    ("nl", "dasersteard"): ["daserste"],
    ("nl", "noordholland"): ["nhnieuws"],
    ("ca", "cablepulse24"): ["cp24"],
    ("ca", "youthtelevision"): ["ytv"],
    ("ca", "tvontario"): ["tvo"],
    ("ca", "bnn"): ["bnnbloomberg"],
    ("ca", "smithonianchannel"): ["smithsonianchannel"],
    ("ca", "ztele"): ["z"],
    ("ca", "much"): ["muchmusic"],
    ("ca", "id"): ["investigationdiscovery"],
    ("ca", "own"): ["oprahwinfreynetwork", "owncanada"],
    ("ca", "diy"): ["magnolianetwork", "diynetwork"],
    ("ca", "tplusetravelescape"): ["tande", "travelandescape"],
    ("ca", "discoveryvelocity"): ["ctvspeed", "discoveryvelocity"],
    ("ca", "oln"): ["bravo", "oln"],
    ("ca", "tsn4blackout"): ["tsn4"],
    ("ca", "tsn5blackout"): ["tsn5"],
    ("ca", "familyeast"): ["familychannel", "family"],
    ("ca", "familywest"): ["familychannel", "family"],
    ("ca", "familypacific"): ["familychannel", "family"],
    ("ca", "cbccharlottetown"): ["cbct", "cbc"],
    ("ca", "ctv2london"): ["cfpl", "ctv2"],
    ("ca", "ctv2victoria"): ["civi", "ctv2"],
    ("ca", "tvamontrealcftm"): ["cftm", "tvamontreal", "tva"],
    ("ca", "tvahullchot"): ["chot", "tvahull", "tvagatineau"],
    ("ca", "iciteleacadie"): ["iciradiocanadaacadie", "cbaf"],
    ("ca", "iciteleottawagatineau"): ["iciradiocanadaottawagatineau", "cboft"],
    ("ca", "moietcie"): ["moicie"],
    ("ca", "ctvnaturediscoveryscience"): ["ctvnaturechannel", "ctvnature", "discoveryscience"],
    ("ca", "diynetworkmagnolia"): ["magnolianetwork", "diynetwork"],
    ("ca", "turnerclassicmoviestcm"): ["tcm", "turnerclassicmovies"],
    ("ca", "theshoppingchannel"): ["tsc", "todaysshoppingchoice"],
    ("au", "espn1"): ["espn"],
    ("au", "7"): ["seven", "7sydney"],
    ("au", "channel9"): ["9sydney", "9brisbane"],
    ("au", "7mate"): ["7matesydney"],
    ("au", "7two"): ["7twosydney"],
    ("au", "9life"): ["9lifesydney"],
    ("au", "sbs"): ["sbssydney"],
    ("au", "abcnews24"): ["abcnews", "abcnewssydney"],
    ("au", "abcone"): ["abcsydney", "abc"],
    ("au", "abctvplus"): ["abcfamilies", "abcentertains"],
    ("au", "tensydney"): ["10sydney"],
    ("au", "tenpeach"): ["10peachsydney", "10peach"],
    ("au", "ninemelbourne"): ["9melbourne"],
    ("au", "sevensydney"): ["7sydney"],
    ("au", "sevenmelbourne"): ["7melbourne"],
    ("ar", "america24"): ["a24"],
    ("ar", "tnnoticias"): ["tn", "todonoticias"],
    ("ar", "todonoticiastn"): ["tn", "todonoticias"],
    ("ar", "televisionpublica"): ["tvpublica"],
    ("ar", "directvsports"): ["dsports"],
    ("ar", "directvsports1"): ["dsports"],
    ("ar", "directvsports2"): ["dsports2"],
    ("ar", "directvsportsplus"): ["dsportsplus"],
    ("ar", "ondirectv"): ["dshow"],
    ("cl", "chv"): ["chilevision"],
    ("cl", "t13teletrece"): ["t13", "canal13"],
    ("cl", "directvsports"): ["dsports"],
    ("cl", "directvsports1"): ["dsports"],
    ("cl", "directvsports2"): ["dsports2"],
    ("cl", "directvsportsplus"): ["dsportsplus"],
    ("co", "directvsports"): ["dsports"],
    ("co", "directvsports1"): ["dsports"],
    ("co", "directvsports2"): ["dsports2"],
    ("co", "directvsportsplus"): ["dsportsplus"],
    ("pe", "directvsports"): ["dsports"],
    ("ec", "directvsports2"): ["dsports2"],
    ("uy", "directvsports"): ["dsports"],
    ("si", "discoveryidx"): ["investigationdiscovery", "id"],
    ("si", "vhistory"): ["viasathistory"],
    ("si", "telem"): ["telemaribor"],
}

REGIONAL_AND_FILLER_WORDS = {
    "channel", "tv", "television", "network", "international", "intl", "int",
    "europe", "eu", "nordic", "scandinavia", "national", "regional", "central",
    "east", "west", "north", "south", "london", "anglia", "granada", "meridian",
    "yorkshire", "midlands", "wales", "scotland", "ulster", "border", "tyne", "tees",
    "stockholm", "oslo", "helsinki", "uusimaa", "suomi", "finland", "sverige", "sweden",
    "norge", "norway", "danmark", "denmark", "eesti", "latvija", "lietuva", "island",
    "uk", "us", "usa", "fi", "se", "no", "dk", "de", "fr", "nl", "es", "it", "pl",
    "ca", "canada", "au", "australia", "br", "brazil", "brasil", "ar", "argentina",
    "cl", "chile", "co", "colombia", "mx", "mexico", "latino", "latinoamerica",
    "sur", "norte", "andes", "portuguese", "french", "english", "espanol", "spanish",
    "belgique", "belgium", "be", "austria", "at", "switzerland", "ch", "ireland", "ie",
    "india", "hindi", "tamil", "telugu", "bangla", "bengali", "punjabi", "thai",
    "thailand", "polska", "magyar", "hrvatska", "srbija", "slovenija", "bulgaria",
    "romania", "turkiye", "italia", "espana", "portugal", "the", "and", "en",
}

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

GENERIC_CROSS_COUNTRY_BLOCKLIST = {
    "action", "alpha", "amc", "antena", "arena", "axn", "boomerang", "bravo", "canal",
    "cartoonnetwork", "cartoonito", "cinema", "cinemax", "city", "classic", "comedy",
    "comedycentral", "crime", "discovery", "discoverychannel", "disney", "disneychannel",
    "dmax", "drama", "eentertainment", "entertainment", "espn", "eurosport", "eurosport1",
    "eurosport2", "family", "film", "filmbox", "fox", "global", "gold", "hbo", "hgtv",
    "history", "historychannel", "hits", "horror", "id", "investigationdiscovery", "kanal",
    "kids", "lifetime", "max", "mega", "metro", "movie", "movies", "mtv", "music",
    "nationalgeographic", "news", "nickelodeon", "nickjr", "nicktoons", "nova", "one",
    "paramount", "paramountnetwork", "play", "pop", "premiere", "prima", "prime", "puls",
    "quest", "reality", "relax", "romance", "rtl", "sat1", "science", "scifi", "series",
    "show", "sky", "skyshowcase", "sony", "sport", "sports", "star", "starchannel",
    "starz", "syfy", "tlc", "tnt", "travel", "travelchannel", "universal", "vh1", "vice",
    "warner", "warnertv", "world",
}

BRAND_CONFLICT_PAIRS = [
    ("sky", "sony"),
    ("bbc", "itv"),
    ("espn", "foxsports"),
]

# Regex-lausekkeet
EXTINF_NAME_RE = re.compile(r'#EXTINF:[^,"]*(?:"[^"]*"[^,"]*)*,(.*)')
TVG_ID_RE = re.compile(r'tvg-id="([^"]*)"', re.IGNORECASE)
TVG_NAME_RE = re.compile(r'tvg-name="([^"]*)"', re.IGNORECASE)
GROUP_TITLE_RE = re.compile(r'group-title="([^"]*)"', re.IGNORECASE)
VOD_URL_RE = re.compile(r"(/movie/|/series/|\.(mp4|mkv|avi|mov|m4v)(\?|$))", re.IGNORECASE)
URL_SANITIZE_RE = re.compile(r"https?://\S+", re.IGNORECASE)
OPEN_EPG_LINK_RE = re.compile(
    r"(?:https?://(?:www\.)?open-epg\.com)?(?:/|\.\./)?files/([a-z0-9_.\-]+\.xml\.gz)",
    re.IGNORECASE,
)
MJH_PREFIX_COUNTRY_RE = re.compile(r"^([a-z]{2})[_\-]", re.IGNORECASE)
DOTLESS_OSN_AE_RE = re.compile(r"^(?:\d+:)?osn[a-z0-9]+ae$", re.IGNORECASE)
OSN_PREFIX_RE = re.compile(r"^OSN(?:\s+TV)?\s+", re.IGNORECASE)
SUPERSCRIPT_HD_RE = re.compile(r"(?<![^\W_])(?:FHD|UHD|HD|SD)[¹²³⁴⁵⁶⁷⁸⁹⁰]+", re.IGNORECASE)
DUMMY_IDS = {"", "0", "none", "null", "n/a", "na", "-", "dummy", "unknown", "undefined"}
SEPARATOR_NAME_RE = re.compile(
    r"^(?:[-=]{2,}|[=*#_~]{3,}|-=|[▁▂▃▄▅▆▇█\s]{2,}).*(?:[-=]{2,}|[=*#_~]{3,}|=-|[▁▂▃▄▅▆▇█\s]{2,})$"
)
NUMERIC_ID_PREFIX_RE = re.compile(r"^\d+:")
DUMMY_EPG_RE = re.compile(r"(?:^|[._\-\s])dummy(?:$|[._\-\s])", re.IGNORECASE)
EPG_NO_DK_LEAK_RE = re.compile(r"denmark\.\(dk", re.IGNORECASE)
EPG_LEADING_TAG_RE = re.compile(
    r"^(?:(?:plex|pluto|tubi|roku)\.tv\.|\[[a-z0-9_+\-]+\]\.?\s*|(?:en|ar|fr|nl|fi|no|de|es|it|sv|da):\s*\.?\s*)",
    re.IGNORECASE,
)
IS_247_RE = re.compile(r"\b(?:24[/*x\-]7|7/24)\b", re.IGNORECASE)

PIPE_CATEGORY_PREFIX_RE = re.compile(r"^(?:\|[A-Za-z0-9\s/&\-]{1,20})+\|\s*")
WORD_PIPE_PREFIX_RE = re.compile(r"^(?:Music|LIGA\s+MX|STIRR)\s*\|\s*", re.IGNORECASE)
NOW_HK_PREFIX_RE = re.compile(r"^\(Now-HK\)\s*", re.IGNORECASE)

KNOWN_3LETTER_CALLSIGNS = {
    "KGO", "KGW", "KHQ", "KOB", "KSL", "KYW", "WGN", "WHA", "WHO", "WIS", "WJZ", "WLS", "WMC", "WOR", "WRC", "WSB",
}
US_CALLSIGN_PAREN_STOPWORDS = {"KIDS", "WEST", "WILD", "WITH", "WORK", "WORD", "EAST", "LIVE", "NEWS"}
US_CALLSIGN_BARE_STOPWORDS = US_CALLSIGN_PAREN_STOPWORDS | {
    "WIFE", "WINE", "WIRE", "KISS", "KNOW", "KEEP", "KILL", "KIND", "WENT", "WHAT", "WHEN",
    "WINS", "WISE", "WRLD", "WAVE", "WOLF", "WINK", "WISH", "WALL", "WALK", "WARM",
}
US_CALLSIGN_PAREN_RE = re.compile(
    r"\(([KW][A-Z]{2,3})(?:-(?:TV|CD|LD|LP|CA))?(?:[-.\s]?(?:DT|CD|LD|D|L)(\d)|(\d))?\)"
)
US_CALLSIGN_BARE_RE = re.compile(
    r"\b([KW][A-Z]{2,3})(?:-(?:TV|CD|LD|LP|CA))?(?:(?:-|\s+)(?:DT|CD|LD|D|L)(\d))?\b"
)
US_CALLSIGN_EPG_RE = re.compile(
    r"(?:^|[.\-_\s(])([KW][A-Z]{2,3})(?:[-.]?(?:TV|CD|LD|LP|CA))?(?:[-.\s]?(?:DT|CD|LD|D|L)(\d)|\.(\d))?(?=$|[.\-_\s)])"
)
OPEN_EPG_US_GLUED_RE = re.compile(
    r"^(ABC|CBS|NBC|FOX|CW|MY|PBS|Univision|Telemundo)\d*([KW][A-Z]{3})(?:(?:DT|CD|LD|D|L)(\d))?(?=[A-Z][a-z]|\d|\.|$)"
)
US_NET_TAG_RE = re.compile(r"\b(ABC|CBS|NBC|FOX|CW|PBS|MY|UNIVISION|TELEMUNDO)\b", re.IGNORECASE)
US_RADIO_EPG_RE = re.compile(
    r"(?:^|[.\-_\s])(?:fm|am|radio|newsradio)(?:$|[.\-_\s])|\d+(?:\.\d+)?(?:fm|am)\b|^\d{3,4}\.",
    re.IGNORECASE,
)

FAST_PREFIX_RE = re.compile(r"^(?:FILMRISE|AMC|Pluto\s*TV|Tubi|STIRR)\s*[:\-]?\s+", re.IGNORECASE)
FAST_BY_SUFFIX_RE = re.compile(r"\s+(?:(?:presented|powered)\s+)?by\s+.+$", re.IGNORECASE)

META_BRACKET_RE = re.compile(
    r"[\[\(][^\]\)]*(?:mul(?:ti|it)[\s\-]*(?:sub|audio)|only\s+on|only\s+available|live\s+during|"
    r"live\s+matches|backup|bkp|no\s*epg|tubi|multisub|multiaudio|kayo|truevision|aisplay|"
    r"thai[\-\s]eng|th[\-\s]eng|movil|yedek|sling|old\s+name)[^\]\)]*[\]\)\}]",
    re.IGNORECASE,
)
SHORT_META_BRACKET_RE = re.compile(
    r"[\[\(]\s*(?:[a-d]|bk|bkp|hd|sd|fhd|uhd|4k|raw|hevc|vip|est|eng|thai|true|fr|en|es|de|p|pc|sdt)\s*[\]\)]",
    re.IGNORECASE,
)
EMPTY_BRACKETS_RE = re.compile(r"[\[\(]\s*[\]\)]")
PLEX_STAR_TAG_RE = re.compile(r"\s+\*[KU]\b", re.IGNORECASE)
LATAM_OPC_RE = re.compile(r"\b(?:opc\.?\s*\d+|#\d+)\b", re.IGNORECASE)

STUCK_QUALITY_RE = re.compile(r"(?<=[a-zа-яіїєґ0-9])(?:FHD|UHD|HD|SD)\b")
SLOVENIA_TYPO_RE = re.compile(r"\s+Sl\s*$")

LEADING_DECOR_RE = re.compile(r"^[\s★☆✦●•▪►▸▶»«|┃│¦\-–—_.:/+*#⚡🔥]+")
TRAILING_DECOR_RE = re.compile(r"[\s★☆✦●•▪►▸▶»«|┃│¦\-–—_.*#⚡🔥]+$")
# Poistaa vain välimerkillä erotetut järjestysnumerot (esim. "101. Yle TV1"), säilyttää nimet kuten "1 Kanal"
LEAD_NUM_RE = re.compile(r"^\d{1,4}\s*[.\-:)]+\s*(?=[a-z])")

PUNCT_PREFIX_RE = re.compile(
    rf"^[\[\(\|┃│]?\s*({SHORT_COUNTRY_CODES})(?:/(?:{SHORT_COUNTRY_CODES}))?\s*[\]\)\|┃│]?\s*[:|\-–—•┃│/]+\s*",
    re.IGNORECASE,
)
BRACKET_PREFIX_RE = re.compile(
    rf"^[\[\(\|┃│]\s*({SHORT_COUNTRY_CODES})\s*[\]\)\|┃│]\s+",
    re.IGNORECASE,
)
UPPER_SPACE_PREFIX_RE = re.compile(rf"^({SHORT_COUNTRY_CODES.upper()})\s+(.+)$")
TRAILING_COUNTRY_BRACKET_RE = re.compile(rf"\s*[\[\(]({SHORT_COUNTRY_CODES})[\]\)]\s*$", re.IGNORECASE)
TRAILING_COUNTRY_UPPER_RE = re.compile(rf"\s+({SHORT_COUNTRY_CODES.upper()})\+?\s*$")
TRAILING_COUNTRY_WORD_RE = re.compile(rf"\s+({SHORT_COUNTRY_CODES})\s*$", re.IGNORECASE)
GROUP_COUNTRY_NAME_RE = re.compile(rf"\b({LONG_COUNTRY_NAMES})\b", re.IGNORECASE)
EPG_ID_COUNTRY_RE = re.compile(r"\.([a-z]{2})(?:\d+|_locals\d*)?(?:@[^.]+)?$")
EPG_TRAILING_SUFFIX_RE = re.compile(r"\.(?:plex|pluto|tubi|roku|[a-z]{2}(?:\d+|_locals\d*)?(?:@[^.]+)?)$", re.IGNORECASE)

QUALITY_TAG_RE = re.compile(
    r"(?<![^\W_])"
    r"(?:ultra\s*hd|full\s*hd|fhd\+?|uhd\+?|4k\+?|8k|hd|sd|sdt|hevc|h\.?265|h\.?264|x265|x264|265|264|"
    r"raw|vip|backup|bkp|bk|alt|direct|orig|original|hdr10|hdr|dv|"
    r"dolby|atmos|50fps|60fps|30fps|25fps|1080p|720p|1080|720|hq|lq|low|no\s*epg)"
    r"(?![^\W_])",
    re.IGNORECASE,
)
SAT_TAG_RE = re.compile(r"(?<![^\W_])sat(?![^\W_])", re.IGNORECASE)

NON_LINEAR_NAME_RE = re.compile(
    r"(?:\b24[/*x\-]7\b|\b7/24\b|\bppv\b|\bevents?\s*only\b|\blive\s+during\s+events|\blive\s+matches\s+only|"
    r"\bsolo\s+eventos\b|\bno\s+(?:scheduled\s+)?event\b|\bxxx\b|\badult\b|\(18\+\)|"
    r"^\d{1,2}:\d{2}\s|^(?:End|Next)\s*\||^:(?:Viaplay|MAX|TOD|Peacock|WNBA|Golf|Milb|Nbc\s+Sports|Victory\+)|"
    r"^US\s*\(P\+\)|^(?:US|AU)\s*\((?:BTN\+|STAN)\s*\d|^\((?:NBA|TC\+|AU|US)\s|\b(?:EFL|MLS)\s*\d*ⓧ|ⓧ|"
    r"\bFlo(?:Hockey|Racing|Baseball|Bikes|Bowling|College|Cricket|Sports)\s*\d|"
    r"\b(?:TC\+|CHL|CEBL|2?RFEF|DIRTVISION|College\s+Baseball|Softball|March\s+Madness|MLB|Super\s+Sports)\s*\d{1,3}\b|"
    r"\b(?:SKWEEK|Disney\+|Ziggo\s+Live|DAZN|Flowsports\s+RUSH|RugbyPass)\s+Event(?:o)?\s*\d|\bEC-DAZN\s*\d|\bIE\s+(?:Gaago|LoiTV)\s*\d|"
    r"\b(?:Disney\+|Netflix|HBOMax|hulu|PrimeVideo|Apple\s+TV\+)\s+(?:Series?|Premiere|Originals?)\b|"
    r"\bN1\s+(?:Play|Paramount|Music|Info|Box\s+Office|Premiere|Total\s+Cinema|ANAL|ASIAN|BBC|Blacked|Ebony|Erotic|Hijab|Latina|Lesbian|MILF|Mom|POV|Teen|Threesom)\b|"
    r"\bSpotify\b|\bAnghami\b|\bbeIN\s+ON\s+DEMAND\b|\bCanal\s+Play\s+\d|\bOrange\s+Ciné\b|\bFite\s+TV\s+\d|\bCBC\s+\d+:|"
    r"\bUSA\s+PPV\d|\b\(RADIO\)|^ᶠᵐ\s|^(?:NO|SE)\s*\|\s*|Disney\s+Barn\s|\bOlsen[\-\s]?banden\b|\bFar\s+Til\s+Fire\b|"
    r"\b(?:Allsvenskan|Superettan|Leagues\s+Cup)\s+(?!TV)|\b\(AHL\)\s|@\s*(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d|"
    r"\bNBA\s+Replay\b|\bBTN\+\s*\d|\bMusic\s+Choice\s+(?:Video|-)|\bVOD\s+\d+)",
    re.IGNORECASE,
)
NON_LINEAR_GROUP_RE = re.compile(
    r"(?:^24/7|\bEvents?\b|\bEventos\b|\bPPV\b|\bFor\s+Adults\b|\bVideoclub\b|\bSinema\s+TR\b|\bAlwan\s+Network\b|"
    r"\bDisney\s+Plus\b|\bDisney\+\s+US\b|\bHBO\s+Max\b|\bHulu\s+Originals\b|\bNetflix\s+US\b|\bPrimeVideo\b|"
    r"\bParamount\+\s+Original\b|\bViaplay\s+Sport\b|\bPrime\s+Sports\b|\bAmazon\s+Prime\b|"
    r"\bDAZN\s+(?:SE|UK|DE|FR|EC|ES|IT)\b|\bEFL\s+UK\b|\bEPL\s+Games\b|\bSPFL\b|\bFite\s+TV\b|\bBTN\+\b|"
    r"\bAHL\b|\bCHL\b|\bApple\+\b|\bAllsvenskan\b|\bArnold\s+Clark\b|\bThe\s+Masters\b|\bPDC\s+UK\b|"
    r"\bSvensk\s+Hockey\b|\bFolkrace\b|\bTV4\s+Play\b|\bAftonbladet\b|\bCanalplay\b|\bArabic\s+Music\b|"
    r"\bCampeonato\b|\bLiga\s+Profesional\b|\bFlo\s+(?:Hockey|Racing|Baseball|Bikes|Bowling|College|Cricket)\b|"
    r"\bCollege\s+Baseball\b|\bSOFTBALL\b|\bDirtvision\b|\bFOX\s+One\b|\bGOLF\s+US\b|\bMLB\s+US\b|\bMiLB\b|"
    r"\bNBA\s+(?:Games|Replays)\b|\bNCAA\s+March\b|\bTennis\s+Channel\s+Plus\b|\bSportsnet\+\b|\bTSN\+\b|"
    r"\bSuper\s+Sports\s+CA\b|\bGaago\b|\bLoiTV\b|\bSkweek\b|\bEx-Yu\s+Filmovi\b|\bMotoGP\b|\bNbc\s+Sports\b|\bVictory\+\b|\bLeagues\s+Cup\b)",
    re.IGNORECASE,
)


@contextlib.contextmanager
def open_xml_stream(path: str):
    with open(path, "rb") as probe:
        magic = probe.read(128)
    is_gz = magic[:2] == b"\x1f\x8b"
    if not is_gz and magic.lstrip()[:15].lower().startswith((b"<!doctype html", b"<html")):
        raise RuntimeError("Palvelin palautti HTML-sivun XML-tiedoston sijaan.")
    raw = gzip.open(path, "rb") if is_gz else open(path, "rb")
    try:
        with io.BufferedReader(raw, buffer_size=IO_BUFFER_BYTES) as reader:
            head = reader.peek(128).lstrip()[:15].lower()
            if head.startswith((b"<!doctype html", b"<html")) or not head:
                raise RuntimeError("Tiedosto on tyhjä tai ei ole kelvollinen XMLTV-opas.")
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
    text = text.lower().translate(EXTRA_FOLD_MAP)
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def transliterate_cyrillic(text: str) -> str:
    if not HAS_CYRILLIC_RE.search(text):
        return ""
    return text.lower().translate(CYRILLIC_TRANSLIT)


def phonetic_fold_cis(norm: str) -> str:
    if len(norm) < 5 or norm.isdigit():
        return ""
    s = norm.lower()
    s = (
        s.replace("shch", "sh")
        .replace("kh", "h")
        .replace("x", "h")
        .replace("zh", "j")
        .replace("ts", "c")
        .replace("ye", "e")
        .replace("yu", "u")
        .replace("ya", "a")
        .replace("y", "i")
    )
    s = re.sub(r"ii+", "i", s)
    return s if len(s) >= 5 else ""


def strip_meta_and_quality(text: str, country: str = "") -> str:
    cleaned = SUPERSCRIPT_HD_RE.sub(" ", text)
    cleaned = expand_stylized_tags(cleaned)
    cleaned = META_BRACKET_RE.sub(" ", cleaned)
    cleaned = SHORT_META_BRACKET_RE.sub(" ", cleaned)
    cleaned = PLEX_STAR_TAG_RE.sub(" ", cleaned)
    cleaned = LATAM_OPC_RE.sub(" ", cleaned)
    cleaned = STUCK_QUALITY_RE.sub(" ", cleaned)
    cleaned = QUALITY_TAG_RE.sub(" ", cleaned)
    if country in {"ua", "ru"}:
        cleaned = SAT_TAG_RE.sub(" ", cleaned)
    if country == "si":
        cleaned = SLOVENIA_TYPO_RE.sub("", cleaned)
    cleaned = EMPTY_BRACKETS_RE.sub(" ", cleaned)
    cleaned = LEADING_DECOR_RE.sub("", cleaned)
    cleaned = TRAILING_DECOR_RE.sub("", cleaned)
    return cleaned.strip()


def extract_epg_country(channel_id: str, is_mjh: bool = False) -> str:
    cid = channel_id.strip().lower()
    if cid.endswith((".plex", ".pluto", ".tubi", ".roku")):
        return "us"
    if EPG_NO_DK_LEAK_RE.search(cid):
        return "dk"
    if DOTLESS_OSN_AE_RE.match(cid):
        return "ae"
    m = EPG_ID_COUNTRY_RE.search(cid)
    if m:
        code = COUNTRY_ALIASES.get(m.group(1), "")
        if code in KNOWN_EPG_COUNTRIES:
            return code
    if is_mjh:
        m_pre = MJH_PREFIX_COUNTRY_RE.match(cid)
        if m_pre:
            code = COUNTRY_ALIASES.get(m_pre.group(1), "")
            if code in KNOWN_EPG_COUNTRIES:
                return code
    return ""


def normalize_id_slug(raw_id: str, country: str = "") -> str:
    s = NUMERIC_ID_PREFIX_RE.sub("", raw_id.strip())
    s = EPG_LEADING_TAG_RE.sub("", s)
    s = EPG_TRAILING_SUFFIX_RE.sub("", s)
    s = strip_meta_and_quality(s, country=country)
    folded = fold_text(s)
    folded = folded.replace("+", " plus ").replace("&", " ")
    words = re.findall(r"[^\W_]+", folded)
    slug = "".join(words)
    if len(slug) < 2 or slug.isdigit():
        return ""
    return slug


def is_valid_us_callsign(cs: str, in_parens: bool = False) -> bool:
    if len(cs) == 3:
        return cs in KNOWN_3LETTER_CALLSIGNS
    if len(cs) != 4:
        return False
    return cs not in (US_CALLSIGN_PAREN_STOPWORDS if in_parens else US_CALLSIGN_BARE_STOPWORDS)


def extract_us_callsign(text: str, is_local_group: bool = False):
    net_m = US_NET_TAG_RE.search(text)
    net = net_m.group(1).lower() if net_m else ""

    m = US_CALLSIGN_PAREN_RE.search(text)
    if m:
        cs = m.group(1).upper()
        sub = m.group(2) or m.group(3) or ""
        if sub == "1":
            sub = ""
        if is_valid_us_callsign(cs, in_parens=True):
            return cs, sub, net

    if is_local_group:
        for m in US_CALLSIGN_BARE_RE.finditer(text):
            cs = m.group(1).upper()
            sub = m.group(2) or ""
            if sub == "1":
                sub = ""
            if is_valid_us_callsign(cs, in_parens=False):
                return cs, sub, net
    return "", "", ""


def strip_country_prefix(raw_name: str, is_arabic_ctx: bool = False):
    flag_country, text = extract_and_strip_flags(raw_name)
    text = text.strip()

    text = PIPE_CATEGORY_PREFIX_RE.sub("", text).strip()
    text = WORD_PIPE_PREFIX_RE.sub("", text).strip()

    if NOW_HK_PREFIX_RE.match(text):
        return "hk", NOW_HK_PREFIX_RE.sub("", text).strip()

    text = LEADING_DECOR_RE.sub("", text).strip()

    m = BRACKET_PREFIX_RE.match(text)
    if m:
        tok = m.group(1).lower()
        if not (is_arabic_ctx and tok in {"ar", "al"}):
            code = COUNTRY_ALIASES.get(tok, "")
            return code or flag_country, text[m.end():].strip()

    m = PUNCT_PREFIX_RE.match(text)
    if m:
        tok_raw = m.group(1)
        tok = tok_raw.lower()
        if tok == "al" and not tok_raw.isupper():
            return flag_country, text
        if tok == "ar" and is_arabic_ctx:
            return flag_country, text[m.end():].strip()
        code = COUNTRY_ALIASES.get(tok, "")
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


def extract_group_country(group_title: str, is_arabic_ctx: bool) -> str:
    if not group_title:
        return ""
    gt_clean = SHORT_META_BRACKET_RE.sub(" ", group_title).strip()
    m_gt_end = TRAILING_COUNTRY_UPPER_RE.search(gt_clean)
    if m_gt_end:
        code_low = m_gt_end.group(1).lower()
        if code_low in COUNTRY_ALIASES and not (is_arabic_ctx and code_low in {"ar", "al"}):
            return COUNTRY_ALIASES[code_low]

    c, cleaned_group = strip_country_prefix(gt_clean, is_arabic_ctx=is_arabic_ctx)
    if c:
        return c
    m_long = GROUP_COUNTRY_NAME_RE.search(cleaned_group)
    if m_long:
        return COUNTRY_ALIASES.get(m_long.group(1).lower(), "")
    for token in re.split(r"[\s:|\-–—•┃│/\[\]\(\)]+", cleaned_group):
        t_low = token.lower()
        if is_arabic_ctx and t_low in {"ar", "al"}:
            continue
        if t_low in COUNTRY_ALIASES and (len(t_low) >= 3 or t_low not in AMBIGUOUS_UPPER_WORDS):
            return COUNTRY_ALIASES[t_low]
    return ""


def extract_m3u_country(tvg_id: str, ch_name: str, group_title: str) -> str:
    if IS_247_RE.search(ch_name):
        return ""

    if NOW_HK_PREFIX_RE.match(ch_name.strip()):
        return "hk"

    is_arabic_ctx = bool(ARABIC_GROUP_RE.search(group_title or "")) or bool(re.match(r"^\s*AR\s*[:|]", ch_name))

    if tvg_id:
        c = extract_epg_country(tvg_id)
        if c and not (is_arabic_ctx and c == "ar"):
            return c

    if group_title and US_GROUP_END_RE.search(group_title.strip()):
        m_st = US_STATE_PREFIX_RE.match(ch_name.strip())
        if m_st and m_st.group(1) in US_STATE_CODES:
            return "us"

    c, _ = strip_country_prefix(ch_name, is_arabic_ctx=is_arabic_ctx)
    if c:
        return c

    is_multi_group = bool(group_title and MULTI_COUNTRY_GROUP_RE.search(group_title))
    group_country = extract_group_country(group_title, is_arabic_ctx=is_arabic_ctx)

    if group_country and not is_multi_group:
        return group_country

    no_quality = strip_meta_and_quality(ch_name)
    m_trail_br = TRAILING_COUNTRY_BRACKET_RE.search(no_quality)
    if m_trail_br:
        code_low = m_trail_br.group(1).lower()
        if not (is_arabic_ctx and code_low in {"ar", "al"}):
            return COUNTRY_ALIASES.get(code_low, "")

    m_trail_up = TRAILING_COUNTRY_UPPER_RE.search(no_quality)
    if m_trail_up:
        before = no_quality[:m_trail_up.start()].strip()
        code_low = m_trail_up.group(1).lower()
        if not (is_arabic_ctx and code_low in {"ar", "al"}):
            if before and not (code_low == "id" and before.lower().endswith("discovery")):
                if not (code_low in AMBIGUOUS_UPPER_WORDS and no_quality.isupper() and len(before.split()) < 2):
                    return COUNTRY_ALIASES.get(code_low, "")

    m_ch_long = GROUP_COUNTRY_NAME_RE.search(no_quality)
    if m_ch_long:
        return COUNTRY_ALIASES.get(m_ch_long.group(1).lower(), "")

    _, ch_no_decor = extract_and_strip_flags(ch_name)
    c, _ = strip_upper_space_prefix(LEADING_DECOR_RE.sub("", ch_no_decor).strip())
    if c and not (is_arabic_ctx and c in {"ar", "al"}):
        return c

    return group_country


def get_fallback_countries(ch_name: str, group_title: str, primary_country: str) -> list:
    fb = []
    gt = group_title or ""

    if re.search(r"\bLAM\b\s*$", ch_name):
        fb.extend(["mx", "co", "ar", "cl", "pe", "us"])

    for grp_re, extra_ccs in REGIONAL_GROUP_COUNTRIES:
        if grp_re.search(gt):
            fb.extend(extra_ccs)

    if primary_country == "is":
        fb.extend(["no", "dk", "uk", "de", "fr", "us"])
    elif primary_country == "my":
        fb.extend(["sg", "hk", "in", "uk"])
    elif primary_country in {"se", "no", "dk"} and re.search(r"\bE!\b", ch_name):
        fb.extend(["uk", "us"])
    elif primary_country in {"ua", "by", "kz", "kg", "uz", "tj"}:
        fb.append("ru")
    elif primary_country == "za" and "dstv" in gt.lower():
        fb.extend(["uk", "us"])

    seen = {primary_country} if primary_country else set()
    out = []
    for c in fb:
        if c and c not in seen:
            seen.add(c)
            out.append(c)
    return out


def has_brand_conflict(m3u_name: str, orig_id: str) -> bool:
    """Estää kilpailevien brändien väärät nimitörmäykset (ml. yhteenkirjoitetut ID:t kuten SonyMax.uk)."""
    mn = m3u_name.lower()
    oi = orig_id.lower()
    for a, b in BRAND_CONFLICT_PAIRS:
        a_in_m3u = bool(re.search(rf"\b{a}\b", mn))
        b_in_m3u = bool(re.search(rf"\b{b}\b", mn))
        a_in_id = bool(re.search(rf"(?:^|[.\-_]){a}", oi))
        b_in_id = bool(re.search(rf"(?:^|[.\-_]){b}", oi))
        if (a_in_m3u and b_in_id and not b_in_m3u) or (b_in_m3u and a_in_id and not a_in_m3u):
            return True
    return False


def make_name_signature(
    raw_name: str,
    expected_country: str = "",
    allow_space_prefix: bool = False,
    amp_as_and: bool = False,
):
    text = EPG_LEADING_TAG_RE.sub("", raw_name.strip())
    _, text = strip_country_prefix(text, is_arabic_ctx=(expected_country == ""))
    cleaned = strip_meta_and_quality(text, country=expected_country)
    cleaned = TRAILING_COUNTRY_BRACKET_RE.sub("", cleaned).strip()

    for _ in range(2):
        m_tu = ALL_TRAILING_UPPER_RE.search(cleaned)
        if m_tu:
            code_low = m_tu.group(1).lower()
            tw_code = COUNTRY_ALIASES.get(code_low, "")
            before = cleaned[:m_tu.start()].strip()
            if not before:
                break
            if code_low == "id" and before.lower().endswith("discovery"):
                break
            if tw_code != expected_country and code_low in AMBIGUOUS_UPPER_WORDS and cleaned.isupper() and len(before.split()) < 2:
                break
            cleaned = strip_meta_and_quality(before, country=expected_country)
            continue
        m_tw = TRAILING_COUNTRY_WORD_RE.search(cleaned)
        if m_tw:
            tw_code = COUNTRY_ALIASES.get(m_tw.group(1).lower(), "")
            before = cleaned[:m_tw.start()].strip()
            if tw_code and before and tw_code == expected_country and m_tw.group(1).lower() not in AMBIGUOUS_UPPER_WORDS:
                cleaned = strip_meta_and_quality(before, country=expected_country)
                continue
        break

    if allow_space_prefix:
        prefix_country, rest = strip_upper_space_prefix(cleaned)
        if prefix_country and (not expected_country or prefix_country == expected_country):
            cleaned = rest

    folded = fold_text(cleaned)
    folded = LEAD_NUM_RE.sub("", folded)
    folded = folded.replace("+", " plus ")
    folded = folded.replace("&", " and " if amp_as_and else " ")
    words = re.findall(r"[^\W_]+", folded)
    if not words:
        return "", "", frozenset(), (), False

    norm = "".join(words)
    digit_sig = tuple(re.findall(r"\d+", norm))
    has_plus = ("plus" in words) or bool(re.search(r"plus(?:\d|$)", norm))

    core_words = [w for w in words if w not in REGIONAL_AND_FILLER_WORDS]
    core_joined = "".join(core_words)
    if len(core_joined) < 3 or core_joined.isdigit():
        core_words = words
        core_joined = norm

    core_tokens = frozenset(
        tok
        for w in core_words
        for tok in re.findall(r"[^\W\d_]+|\d+", w)
        if len(tok) >= 2 or tok.isdigit()
    )
    return norm, core_joined, core_tokens, digit_sig, has_plus


def make_all_signatures(raw_name: str, expected_country: str = "", allow_space_prefix: bool = False) -> list:
    sigs = []
    s1 = make_name_signature(raw_name, expected_country=expected_country, allow_space_prefix=allow_space_prefix, amp_as_and=False)
    if s1[0]:
        sigs.append(s1)

    if "&" in raw_name:
        s_amp = make_name_signature(raw_name, expected_country=expected_country, allow_space_prefix=allow_space_prefix, amp_as_and=True)
        if s_amp[0] and s_amp not in sigs:
            sigs.append(s_amp)

    if HAS_CYRILLIC_RE.search(raw_name):
        trans = transliterate_cyrillic(raw_name)
        s_tr = make_name_signature(trans, expected_country=expected_country, allow_space_prefix=allow_space_prefix, amp_as_and=False)
        if s_tr[0] and s_tr not in sigs:
            sigs.append(s_tr)

    return sigs


def _expand_once(country: str, norm: str) -> list:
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
    elif norm.startswith("ballysports"):
        rest = norm[len("ballysports"):]
        aliases.append("fanduelsportsnetwork" + rest)
        if rest.endswith("plus"):
            aliases.append("fanduelsportsnetwork" + rest[:-4] + "extra")
            aliases.append("ballysports" + rest[:-4] + "extra")
    elif norm.startswith("fanduelsportsnetwork"):
        rest = norm[len("fanduelsportsnetwork"):]
        aliases.append("ballysports" + rest)
        if rest.endswith("plus"):
            aliases.append("fanduelsportsnetwork" + rest[:-4] + "extra")
            aliases.append("ballysports" + rest[:-4] + "extra")
    elif norm == "disneyjr":
        aliases.append("disneyjunior")
    elif norm == "nickjunior":
        aliases.append("nickjr")
    elif norm in {"h2", "h2history"}:
        aliases.append("history2")

    if country in EURO_STAR_COUNTRIES or country in LATAM_COUNTRIES or country == "":
        if norm == "fox":
            aliases.append("starchannel")
        elif norm.startswith("fox") and norm[3:] in {"crime", "life", "movies", "comedy", "action", "family", "series"}:
            aliases.append("star" + norm[3:])

    if country == "fr" and norm.startswith("f3") and len(norm) > 2:
        aliases.append("france3" + norm[2:])

    if country == "ca" and norm.startswith("globalnews") and len(norm) > len("globalnews") + 2:
        aliases.append("global" + norm[len("globalnews"):])

    if country in LATAM_COUNTRIES or country == "":
        if norm.startswith("directtvsport"):
            aliases.append("directvsport" + norm[len("directtvsport"):])
        for suf in ("premium", "primera"):
            if norm.endswith(suf) and len(norm) > len(suf) + 2:
                aliases.append(norm[:-len(suf)])
        if norm.startswith("directvsports"):
            rest = norm[len("directvsports"):]
            aliases.append("dsports" + rest)

    return aliases


def expand_brand_aliases(country: str, norm: str) -> list:
    out = []
    seen = {norm}
    first = _expand_once(country, norm)
    for a in first:
        if a and a not in seen:
            seen.add(a)
            out.append(a)
    for a in list(out):
        for b in _expand_once(country, a):
            if b and b not in seen:
                seen.add(b)
                out.append(b)
    return out


def generate_fast_variants(raw_name: str) -> list:
    variants = []
    v1 = FAST_PREFIX_RE.sub("", raw_name).strip()
    if v1 and v1 != raw_name:
        variants.append(v1)
    v_osn = OSN_PREFIX_RE.sub("", v1).strip()
    if v_osn and v_osn != v1 and len(v_osn) >= 3:
        variants.append(v_osn)
    v2 = FAST_BY_SUFFIX_RE.sub("", v1).strip()
    if v2 and v2 != v1 and len(v2) >= 4:
        variants.append(v2)
    if " - " in v1:
        left = v1.split(" - ", 1)[0].strip()
        if len(left) >= 5 and left not in variants:
            variants.append(left)
    if ": " in v1:
        left = v1.split(": ", 1)[0].strip()
        if len(left) >= 5 and left not in variants:
            variants.append(left)
    return variants


def is_programme_expired(stop_attr: str, cutoff_date: str) -> bool:
    return len(stop_attr) >= 8 and stop_attr[:8].isdigit() and stop_attr[:8] < cutoff_date


def urlopen_with_retry(url: str, timeout: int = 60, retries: int = 3, sensitive: bool = False):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(1, retries + 1):
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            err_text = sanitize_error(e) if sensitive else f"HTTP {e.code} {e.reason}"
            if e.code in (400, 401, 403, 404, 410) or attempt == retries:
                if sensitive:
                    raise RuntimeError(f"Lataus epäonnistui ({err_text}).") from None
                raise
            print(f"Latausyritys {attempt}/{retries} epäonnistui ({err_text}). Yritetään uudelleen 6s kuluttua...")
            time.sleep(6)
        except Exception as e:
            err_text = sanitize_error(e) if sensitive else str(e)
            if attempt == retries:
                if sensitive:
                    raise RuntimeError(f"Lataus epäonnistui {retries} yrityksen jälkeen ({err_text}).") from None
                raise
            print(f"Latausyritys {attempt}/{retries} epäonnistui ({err_text}). Yritetään uudelleen 6s kuluttua...")
            time.sleep(6)


def discover_open_epg_sources() -> dict:
    discovered = {}
    unmapped = []
    try:
        print(f"Haetaan open-epg.com-opashakemisto ({OPEN_EPG_INDEX_URL})...")
        with urlopen_with_retry(OPEN_EPG_INDEX_URL, timeout=45, retries=2) as resp:
            raw = resp.read()
            if resp.headers.get("Content-Encoding", "").lower() == "gzip" or raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            html = raw.decode("utf-8", errors="ignore")

        seen_files = set()
        for fname in OPEN_EPG_LINK_RE.findall(html):
            fname_clean = fname.strip()
            key_low = fname_clean.lower()
            if key_low in seen_files:
                continue
            seen_files.add(key_low)

            base = re.sub(r"\.xml\.gz$", "", key_low)
            slug = re.sub(r"[^a-z]", "", re.sub(r"\d+$", "", base))
            cc = OPEN_EPG_SLUG_TO_COUNTRY.get(slug, "")
            url = f"https://www.open-epg.com/files/{fname_clean}"
            if cc:
                discovered.setdefault(cc, []).append(url)
            else:
                unmapped.append((fname_clean, url))

        if unmapped:
            discovered["_extra"] = [u for _, u in unmapped[:15]]

        if discovered:
            total_files = sum(len(v) for v in discovered.values())
            print(f"  Löydettiin {total_files} opastiedostoa ({len(discovered)} ryhmää/maata) open-epg.com-sivulta.")
            if unmapped:
                print(f"  Lisättiin myös yleisoppaat: {', '.join(fn for fn, _ in unmapped[:15])}")
            return discovered
    except Exception as e:
        print(f"  VAROITUS: open-epg.com-hakemiston haku epäonnistui ({e}), käytetään varalistaa.")

    return {k: list(v) for k, v in FALLBACK_OPEN_EPG_SOURCES.items()}


def derive_xtream_epg_url(m3u_url: str) -> str:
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
    """Hakee M3U-listan, suodattaa VOD:it ja otsikkorivit pois, ja indeksoi TV-kanavat."""
    print("Haetaan M3U-soittolista...")
    with urlopen_with_retry(url, timeout=60, sensitive=True) as resp:
        raw = resp.read()
        if resp.headers.get("Content-Encoding", "").lower() == "gzip" or raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        lines = raw.decode("utf-8-sig", errors="ignore").splitlines()

    by_id_exact = {}
    by_id_exact_provider = {}
    by_country_slug = {}
    by_country_slug_alt = {}
    by_country_name = {}
    by_country_name_alt = {}
    by_fallback_country_name = {}
    by_cis_phonetic = {}
    by_us_callsign = {}
    by_us_callsign_net = {}
    by_name_nocountry = {}
    by_global_exact = {}
    all_channels = {}
    vod_skipped = 0
    sep_skipped = 0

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

            if ch_name and SEPARATOR_NAME_RE.match(ch_name):
                sep_skipped += 1
                pending_extinf = None
                pending_extgrp = ""
                continue

            target_id = tvg_id if tvg_id else ch_name
            if target_id:
                country = extract_m3u_country(tvg_id, ch_name, group_title)
                fb_countries = get_fallback_countries(ch_name, group_title, country)
                id_slug = normalize_id_slug(tvg_id, country=country) if tvg_id else ""
                entry = all_channels.setdefault(target_id, {
                    "name": ch_name or target_id,
                    "group": group_title or "(Ei ryhmää)",
                    "country": country,
                    "fb_countries": fb_countries,
                    "id_slug": id_slug,
                    "aliases": [],
                    "sigs": [],
                })
                if not entry["country"] and country:
                    entry["country"] = country
                if not entry["id_slug"] and id_slug:
                    entry["id_slug"] = id_slug
                for fc in fb_countries:
                    if fc not in entry["fb_countries"]:
                        entry["fb_countries"].append(fc)

                for alias in (ch_name, tvg_name):
                    if alias and alias not in entry["aliases"]:
                        entry["aliases"].append(alias)

                eff_country = entry["country"]

                if eff_country in {"us", "ca"}:
                    is_loc = bool(US_LOCAL_GROUP_RE.search(group_title or ""))
                    cs, sub, net = extract_us_callsign(ch_name, is_local_group=is_loc)
                    if cs:
                        by_us_callsign.setdefault((cs, sub), set()).add(target_id)
                        if net:
                            by_us_callsign_net.setdefault((cs, net), set()).add(target_id)

                if tvg_id:
                    tid_low = tvg_id.lower()
                    by_id_exact_provider.setdefault(tid_low, set()).add(target_id)
                    if not tid_low.isdigit():
                        by_id_exact.setdefault(tid_low, set()).add(target_id)
                        stripped_id = NUMERIC_ID_PREFIX_RE.sub("", tvg_id).strip().lower()
                        if stripped_id and stripped_id != tid_low and not stripped_id.isdigit():
                            by_id_exact.setdefault(stripped_id, set()).add(target_id)
                        if "@" in stripped_id:
                            base_id = stripped_id.split("@", 1)[0].strip()
                            if base_id and not base_id.isdigit():
                                by_id_exact.setdefault(base_id, set()).add(target_id)

                    if eff_country and id_slug:
                        by_country_slug.setdefault((eff_country, id_slug), set()).add(target_id)
                        for b_alias in expand_brand_aliases(eff_country, id_slug):
                            by_country_slug_alt.setdefault((eff_country, b_alias), set()).add(target_id)

                for candidate_name in (ch_name, tvg_name):
                    if not candidate_name:
                        continue
                    sigs_exact = make_all_signatures(candidate_name, expected_country=eff_country, allow_space_prefix=False)
                    sigs_stripped = make_all_signatures(candidate_name, expected_country=eff_country, allow_space_prefix=True)

                    for sig in sigs_exact + sigs_stripped:
                        if sig[0] and sig not in entry["sigs"]:
                            entry["sigs"].append(sig)

                    # Sallitaan numeronimet (esim. "7" AU, "324" ES) maakohtaisessa haussa, estetään yleishaussa
                    exact_norms = [s[0] for s in sigs_exact if s[0]]
                    stripped_norms = [s[0] for s in sigs_stripped if s[0] and s[0] not in exact_norms]

                    if eff_country == "us":
                        for norm_e in exact_norms:
                            if norm_e in US_KNOWN_STATION_CALLSIGNS:
                                cs, sub, net = US_KNOWN_STATION_CALLSIGNS[norm_e]
                                by_us_callsign.setdefault((cs, sub), set()).add(target_id)
                                if net:
                                    by_us_callsign_net.setdefault((cs, net), set()).add(target_id)

                    if eff_country:
                        for norm_e in exact_norms:
                            by_country_name.setdefault((eff_country, norm_e), set()).add(target_id)
                            if eff_country in CIS_PHONETIC_COUNTRIES and not norm_e.isdigit():
                                pf = phonetic_fold_cis(norm_e)
                                if pf:
                                    by_cis_phonetic.setdefault((eff_country, pf), set()).add(target_id)

                            for b_alias in expand_brand_aliases(eff_country, norm_e):
                                by_country_name_alt.setdefault((eff_country, b_alias), set()).add(target_id)
                                a_sig = make_name_signature(b_alias, expected_country=eff_country, allow_space_prefix=False)
                                if a_sig[0] and a_sig not in entry["sigs"]:
                                    entry["sigs"].append(a_sig)
                            if len(norm_e) >= 5 and not norm_e.isdigit() and norm_e not in GENERIC_CROSS_COUNTRY_BLOCKLIST:
                                by_global_exact.setdefault(norm_e, set()).add(target_id)

                        for norm_s in stripped_norms:
                            by_country_name_alt.setdefault((eff_country, norm_s), set()).add(target_id)
                            for b_alias in expand_brand_aliases(eff_country, norm_s):
                                by_country_name_alt.setdefault((eff_country, b_alias), set()).add(target_id)

                        for fast_v in generate_fast_variants(candidate_name):
                            for fv_sig in make_all_signatures(fast_v, expected_country=eff_country, allow_space_prefix=False):
                                fv_n = fv_sig[0]
                                if fv_n and not fv_n.isdigit() and fv_n not in exact_norms:
                                    by_country_name_alt.setdefault((eff_country, fv_n), set()).add(target_id)
                                    if len(fv_n) >= 7 and fv_n not in GENERIC_CROSS_COUNTRY_BLOCKLIST:
                                        by_global_exact.setdefault(fv_n, set()).add(target_id)
                    else:
                        for norm_e in exact_norms:
                            if len(norm_e) >= 3 and not norm_e.isdigit():
                                by_name_nocountry.setdefault(norm_e, set()).add(target_id)
                                for b_alias in expand_brand_aliases("", norm_e):
                                    by_name_nocountry.setdefault(b_alias, set()).add(target_id)
                            for fast_v in generate_fast_variants(candidate_name):
                                for fv_sig in make_all_signatures(fast_v, expected_country="", allow_space_prefix=False):
                                    fv_n = fv_sig[0]
                                    if fv_n and not fv_n.isdigit() and len(fv_n) >= 4:
                                        by_name_nocountry.setdefault(fv_n, set()).add(target_id)

                    if entry["fb_countries"]:
                        fb_norms = list(exact_norms)
                        for fast_v in generate_fast_variants(candidate_name):
                            for fv_sig in make_all_signatures(fast_v, expected_country=eff_country, allow_space_prefix=False):
                                if fv_sig[0] and fv_sig[0] not in fb_norms:
                                    fb_norms.append(fv_sig[0])
                        for norm_f in fb_norms:
                            if len(norm_f) < 2 or norm_f.isdigit():
                                continue
                            all_fb_aliases = [norm_f] + expand_brand_aliases(eff_country, norm_f)
                            for fbc in entry["fb_countries"]:
                                for n_key in all_fb_aliases:
                                    by_fallback_country_name.setdefault((fbc, n_key), set()).add(target_id)
                                for fb_a in expand_brand_aliases(fbc, norm_f):
                                    by_fallback_country_name.setdefault((fbc, fb_a), set()).add(target_id)

            pending_extinf = None
            pending_extgrp = ""

    print(
        f"M3U luettu: {len(all_channels)} TV-kanavaa "
        f"(ohitettiin {vod_skipped} VOD-nimikettä ja {sep_skipped} otsikkoriviä)."
    )
    if not all_channels:
        raise RuntimeError("M3U-listasta ei löytynyt yhtään kanavaa! Keskeytetään, jotta vanha EPG ei tyhjene.")

    return (
        by_id_exact,
        by_id_exact_provider,
        by_country_slug,
        by_country_slug_alt,
        by_country_name,
        by_country_name_alt,
        by_fallback_country_name,
        by_cis_phonetic,
        by_us_callsign,
        by_us_callsign_net,
        by_name_nocountry,
        by_global_exact,
        all_channels,
    )


def download_file(url: str, dest_path: str, timeout: int = 180, retries: int = 3, sensitive: bool = False):
    with urlopen_with_retry(url, timeout=timeout, retries=retries, sensitive=sensitive) as resp, open(dest_path, "wb") as out_f:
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
    base = EPG_LEADING_TAG_RE.sub("", orig_id.strip())
    base = EPG_TRAILING_SUFFIX_RE.sub("", base)
    return re.sub(r"[._\-]+", " ", base).strip()


def scan_epg_source(
    source_name: str,
    source_rank: int,
    source_path: str,
    default_countries: list,
    cutoff_date: str,
    all_channels: dict,
    custom_epg_to_targets: dict,
    reserved_targets: set,
    m3u_by_id_exact: dict,
    m3u_by_id_exact_provider: dict,
    m3u_by_country_slug: dict,
    m3u_by_country_slug_alt: dict,
    m3u_by_country_name: dict,
    m3u_by_country_name_alt: dict,
    m3u_by_fallback_country_name: dict,
    m3u_by_cis_phonetic: dict,
    m3u_by_us_callsign: dict,
    m3u_by_us_callsign_net: dict,
    m3u_by_name_nocountry: dict,
    m3u_by_global_exact: dict,
    global_best: dict,
    all_meta: dict,
    is_provider: bool = False,
):
    """Kierros 1 yhdelle lähteelle: etsii aktiiviset ehdokkaat ja päivittää globaalin parhaan valinnan."""
    local_candidates = {}
    channel_meta = {}
    epg_core_index = {}
    epg_fuzzy_entries = {}
    epg_token_index = {}
    orig_has_progs = set()
    seen_custom_epg = set()
    is_mjh = source_name.startswith("mjh:")

    def add_cand(target_id: str, tier: int, subrank: float, orig_id: str, o_slug: str = ""):
        if tier > 1 and not is_provider:
            ch_info = all_channels.get(target_id)
            if ch_info:
                if has_brand_conflict(ch_info["name"], orig_id):
                    return
                if tier in (3, 4) and o_slug:
                    t_slug = ch_info.get("id_slug", "")
                    if len(t_slug) >= 4:
                        o_base = re.sub(r"(?:dt|ld|cd|lp)\d*$", "", o_slug)
                        if (
                            t_slug == o_slug
                            or t_slug in o_slug
                            or (len(o_slug) >= 4 and o_slug in t_slug)
                            or (len(o_base) >= 4 and o_base in t_slug)
                        ):
                            subrank -= 0.05
        score = (tier, source_rank, subrank)
        prev_global = global_best.get(target_id)
        if prev_global is not None and score >= prev_global[0]:
            return
        by_orig = local_candidates.setdefault(target_id, {})
        prev_local = by_orig.get(orig_id)
        if prev_local is None or score < prev_local:
            by_orig[orig_id] = score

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
                    if orig_id and (is_provider or not DUMMY_EPG_RE.search(orig_id)):
                        orig_id_lower = orig_id.lower()
                        detected_cc = extract_epg_country(orig_id_lower, is_mjh=is_mjh)
                        epg_countries = [detected_cc] if detected_cc else list(default_countries)
                        primary_epg_cc = epg_countries[0] if epg_countries else ""
                        country_rank = COUNTRY_PRIORITY.get(primary_epg_cc, 5)
                        epg_slug = "" if is_provider else normalize_id_slug(orig_id, country=primary_epg_cc)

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
                                add_cand(t_id, 1, 0.0, orig_id)

                        if is_provider:
                            if orig_id_lower in m3u_by_id_exact_provider:
                                for t_id in m3u_by_id_exact_provider[orig_id_lower]:
                                    if t_id not in reserved_targets:
                                        add_cand(t_id, 5, 0.0, orig_id)
                            for dn in display_names:
                                for sig in make_all_signatures(dn, expected_country=primary_epg_cc, allow_space_prefix=False):
                                    norm = sig[0]
                                    if not norm:
                                        continue
                                    for cc in epg_countries:
                                        if (cc, norm) in m3u_by_country_name:
                                            for t_id in m3u_by_country_name[(cc, norm)]:
                                                if t_id not in reserved_targets:
                                                    add_cand(t_id, 5, 0.2, orig_id)
                                    if norm in m3u_by_name_nocountry and len(norm) >= 4 and not norm.isdigit():
                                        for t_id in m3u_by_name_nocountry[norm]:
                                            if t_id not in reserved_targets:
                                                add_cand(t_id, 5, 0.4, orig_id)
                        else:
                            # Taso 2: Tarkka ID-osuma (ei puhtaasti numeerisille ID:ille) tai ID-slug
                            if not orig_id_lower.isdigit() and orig_id_lower in m3u_by_id_exact:
                                for t_id in m3u_by_id_exact[orig_id_lower]:
                                    if t_id not in reserved_targets:
                                        add_cand(t_id, 2, 0.0, orig_id, epg_slug)

                            if epg_slug:
                                for c_idx, cc in enumerate(epg_countries):
                                    if (cc, epg_slug) in m3u_by_country_slug:
                                        for t_id in m3u_by_country_slug[(cc, epg_slug)]:
                                            if t_id not in reserved_targets:
                                                add_cand(t_id, 2, 0.1 + c_idx * 0.05, orig_id, epg_slug)
                                    if (cc, epg_slug) in m3u_by_country_slug_alt:
                                        for t_id in m3u_by_country_slug_alt[(cc, epg_slug)]:
                                            if t_id not in reserved_targets:
                                                add_cand(t_id, 4, 0.0 + c_idx * 0.05, orig_id, epg_slug)

                            # Taso 3: USA:n paikallis-TV:n FCC-kutsumerkkihaku (estää AM/FM-radiot)
                            if "us" in epg_countries and m3u_by_us_callsign:
                                combined_raw = " ".join([orig_id] + display_names)
                                if not US_RADIO_EPG_RE.search(combined_raw):
                                    is_tv_local = ".us_locals" in orig_id_lower
                                    base_sr = 0.15 if is_tv_local else 0.25
                                    net_matches = {nm.group(1).lower() for nm in US_NET_TAG_RE.finditer(combined_raw)}
                                    found_cs = set()

                                    for cs_src in [orig_id] + display_names:
                                        for m_cs in US_CALLSIGN_EPG_RE.finditer(cs_src.upper()):
                                            cs = m_cs.group(1)
                                            if is_valid_us_callsign(cs, in_parens=True):
                                                sub = m_cs.group(2) or m_cs.group(3) or ""
                                                found_cs.add((cs, "" if sub == "1" else sub))

                                    m_glued = OPEN_EPG_US_GLUED_RE.match(orig_id)
                                    if m_glued:
                                        net_matches.add(m_glued.group(1).lower())
                                        cs = m_glued.group(2)
                                        if is_valid_us_callsign(cs, in_parens=True):
                                            sub = m_glued.group(3) or ""
                                            found_cs.add((cs, "" if sub == "1" else sub))

                                    for cs, sub in found_cs:
                                        if (cs, sub) in m3u_by_us_callsign:
                                            for t_id in m3u_by_us_callsign[(cs, sub)]:
                                                if t_id not in reserved_targets:
                                                    add_cand(t_id, 3, base_sr, orig_id, epg_slug)
                                        for nm in net_matches:
                                            if (cs, nm) in m3u_by_us_callsign_net:
                                                for t_id in m3u_by_us_callsign_net[(cs, nm)]:
                                                    if t_id not in reserved_targets:
                                                        add_cand(t_id, 3, base_sr + 0.2, orig_id, epg_slug)

                            raw_names = list(display_names)
                            if not orig_id_lower.isdigit():
                                id_as_name = epg_id_to_name(orig_id)
                                if id_as_name and not id_as_name.isdigit() and id_as_name not in raw_names:
                                    raw_names.append(id_as_name)

                            fuzzy_sigs = []
                            for dn in raw_names:
                                for norm, core_norm, core_tokens, digit_sig, has_plus in make_all_signatures(
                                    dn, expected_country=primary_epg_cc, allow_space_prefix=False
                                ):
                                    if not norm:
                                        continue

                                    for c_idx, cc in enumerate(epg_countries):
                                        sr_off = c_idx * 0.05
                                        if (cc, norm) in m3u_by_country_name:
                                            for t_id in m3u_by_country_name[(cc, norm)]:
                                                if t_id not in reserved_targets:
                                                    add_cand(t_id, 3, sr_off, orig_id, epg_slug)

                                        if (cc, norm) in m3u_by_country_name_alt:
                                            for t_id in m3u_by_country_name_alt[(cc, norm)]:
                                                if t_id not in reserved_targets:
                                                    add_cand(t_id, 4, 0.1 + sr_off, orig_id, epg_slug)

                                        if not norm.isdigit():
                                            if cc in CIS_PHONETIC_COUNTRIES:
                                                pf = phonetic_fold_cis(norm)
                                                if pf and (cc, pf) in m3u_by_cis_phonetic:
                                                    for t_id in m3u_by_cis_phonetic[(cc, pf)]:
                                                        if t_id not in reserved_targets:
                                                            add_cand(t_id, 4, 0.25 + sr_off, orig_id, epg_slug)

                                            if (cc, norm) in m3u_by_fallback_country_name:
                                                for t_id in m3u_by_fallback_country_name[(cc, norm)]:
                                                    if t_id not in reserved_targets:
                                                        add_cand(t_id, 4, 0.5 + sr_off, orig_id, epg_slug)

                                    if not norm.isdigit():
                                        if norm in m3u_by_name_nocountry and (len(norm) >= 4 or norm.startswith("247")):
                                            for t_id in m3u_by_name_nocountry[norm]:
                                                if t_id not in reserved_targets:
                                                    add_cand(t_id, 8, float(country_rank), orig_id, epg_slug)

                                        if norm in m3u_by_global_exact:
                                            for t_id in m3u_by_global_exact[norm]:
                                                if t_id not in reserved_targets:
                                                    add_cand(t_id, 8, float(country_rank) + 0.5, orig_id, epg_slug)

                                    if core_norm and not core_norm.isdigit() and epg_countries:
                                        sig_tuple = (core_norm, core_tokens, digit_sig, has_plus)
                                        if sig_tuple not in fuzzy_sigs:
                                            fuzzy_sigs.append(sig_tuple)
                                        for cc in epg_countries[:3]:
                                            epg_core_index.setdefault((cc, core_norm), set()).add(orig_id)
                                            for tok in core_tokens:
                                                epg_token_index.setdefault((cc, tok), set()).add(orig_id)

                            if fuzzy_sigs:
                                epg_fuzzy_entries[orig_id] = fuzzy_sigs

                elif elem.tag == "programme":
                    orig_ch = elem.attrib.get("channel", "").strip()
                    if orig_ch and orig_ch not in orig_has_progs:
                        if not is_programme_expired(elem.attrib.get("stop", ""), cutoff_date):
                            orig_has_progs.add(orig_ch)

                elem.clear()
                root.clear()

            depth -= 1

    improved = 0
    for t_id, by_orig in local_candidates.items():
        active = [(score, orig_id) for orig_id, score in by_orig.items() if orig_id in orig_has_progs]
        if not active:
            continue
        best_score, best_orig = min(active, key=lambda x: x[0])
        prev = global_best.get(t_id)
        if prev is None or best_score < prev[0]:
            global_best[t_id] = (best_score, source_name, best_orig)
            if best_orig in channel_meta:
                all_meta[(source_name, best_orig)] = channel_meta[best_orig]
            improved += 1

    # Tasot 6–7: Ydinnimi ja tiukka sumea haku vain taso 1–5 ulkopuolisille
    if not is_provider and (epg_core_index or epg_token_index):
        for t_id, info in all_channels.items():
            if t_id in reserved_targets or not info["country"] or not info["sigs"]:
                continue
            prev = global_best.get(t_id)
            if prev is not None and prev[0][0] <= 5:
                continue

            country = info["country"]
            best_fuzzy = None

            for _, m3u_core, m3u_tokens, m3u_digits, m3u_plus in info["sigs"]:
                if len(m3u_core) < 3 or m3u_core.isdigit() or not m3u_tokens:
                    continue

                cand_origs = set(epg_core_index.get((country, m3u_core), ()))
                for tok in m3u_tokens:
                    cand_origs.update(epg_token_index.get((country, tok), ()))

                for orig_id in cand_origs:
                    if orig_id not in orig_has_progs or has_brand_conflict(info["name"], orig_id):
                        continue
                    epg_sigs = epg_fuzzy_entries[orig_id]
                    for epg_core, epg_tokens, epg_digits, epg_plus in epg_sigs:
                        if epg_digits != m3u_digits or epg_plus != m3u_plus:
                            continue

                        if m3u_core == epg_core:
                            score = (6, source_rank, -1.0)
                        elif len(m3u_core) >= 6 and len(epg_core) >= 6:
                            extra = epg_tokens - m3u_tokens
                            if (
                                len(m3u_tokens) >= 2
                                and m3u_tokens.issubset(epg_tokens)
                                and 1 <= len(extra) <= 2
                                and not (extra & FORBIDDEN_EXTRA_TOKENS)
                            ):
                                ratio = len(m3u_tokens) / len(epg_tokens)
                                score = (7, source_rank, -ratio)
                            else:
                                ratio = difflib.SequenceMatcher(None, m3u_core, epg_core).ratio()
                                if ratio >= 0.91:
                                    score = (7, source_rank, -ratio)
                                else:
                                    continue
                        else:
                            continue

                        if best_fuzzy is None or score < best_fuzzy[0]:
                            best_fuzzy = (score, orig_id)

            if best_fuzzy is not None:
                b_score, b_orig = best_fuzzy
                if prev is None or b_score < prev[0]:
                    global_best[t_id] = (b_score, source_name, b_orig)
                    if b_orig in channel_meta:
                        all_meta[(source_name, b_orig)] = channel_meta[b_orig]
                    improved += 1

    print(f"  [{source_name}] löysi/paransi {improved} kanavaosumaa.")
    return seen_custom_epg, improved


def write_final_epg(
    output_path: str,
    cutoff_date: str,
    global_best: dict,
    all_meta: dict,
    all_channels: dict,
    source_files: dict,
):
    """Kierros 2: Kirjoittaa XMLTV-tiedoston ja suojaa prioriteettimaiden oppaan pituuden 95 Mt rajalla."""
    winners_by_source = {}
    for t_id, (_, src_name, orig_id) in global_best.items():
        winners_by_source.setdefault(src_name, {}).setdefault(orig_id, []).append(t_id)

    tmp_output = output_path + ".tmp"
    now_utc = datetime.now(timezone.utc)
    max_7d = (now_utc + timedelta(days=7)).strftime("%Y%m%d")
    max_5d = (now_utc + timedelta(days=5)).strftime("%Y%m%d")
    max_3d = (now_utc + timedelta(days=3)).strftime("%Y%m%d")
    max_2d = (now_utc + timedelta(days=2)).strftime("%Y%m%d")

    def render(compresslevel: int, max_prio: str = "", max_other: str = "", log_sources: bool = False) -> tuple:
        prog_count = 0
        with (
            gzip.open(tmp_output, "wb", compresslevel=compresslevel) as raw_out,
            io.BufferedWriter(raw_out, buffer_size=IO_BUFFER_BYTES) as out,
        ):
            out.write(b'<?xml version="1.0" encoding="utf-8"?>\n<tv generator-info-name="Nordic1-EPG">\n')

            for t_id in sorted(global_best.keys()):
                _, src_name, orig_id = global_best[t_id]
                display_names, icons = all_meta.get((src_name, orig_id), ([], []))
                aliases = all_channels.get(t_id, {}).get("aliases") or [t_id]
                out.write(build_channel_xml(t_id, aliases, display_names, icons))

            for src_name, orig_map in winners_by_source.items():
                src_path = source_files[src_name]
                src_progs = 0
                with open_xml_stream(src_path) as xml_in:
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
                                targets = orig_map.get(orig_ch)
                                if targets and not is_programme_expired(elem.attrib.get("stop", ""), cutoff_date):
                                    start_attr = elem.attrib.get("start", "")
                                    start_day = start_attr[:8] if len(start_attr) >= 8 else ""
                                    elem.tail = None
                                    for t_id in targets:
                                        is_prio = all_channels.get(t_id, {}).get("country") in PRIORITY_KEEP_FULL
                                        limit = max_prio if is_prio else max_other
                                        if not limit or not start_day or start_day <= limit:
                                            elem.attrib["channel"] = t_id
                                            out.write(ET.tostring(elem, encoding="utf-8") + b"\n")
                                            src_progs += 1

                            elem.clear()
                            root.clear()

                        depth -= 1

                prog_count += src_progs
                if log_sources:
                    print(f"  Kirjoitettu [{src_name}]: {len(orig_map)} lähdekanavaa, {src_progs} ohjelmaa.")

            out.write(b"</tv>\n")

        return prog_count, os.path.getsize(tmp_output) / (1024 * 1024)

    try:
        prog_count, out_size_mb = render(compresslevel=6, log_sources=True)
        if prog_count == 0:
            raise RuntimeError("Yhtään ohjelmatietoa ei kirjoitettu! Vanha EPG säilytetään.")

        if out_size_mb > MAX_OUTPUT_MB:
            print(f"Tiedosto {out_size_mb:.1f} Mt > {MAX_OUTPUT_MB} Mt, pakataan tasolla 9...")
            tmp_l9 = output_path + ".l9.tmp"
            with gzip.open(tmp_output, "rb") as src_gz, gzip.open(tmp_l9, "wb", compresslevel=9) as dst_gz:
                shutil.copyfileobj(src_gz, dst_gz, length=IO_BUFFER_BYTES)
            os.replace(tmp_l9, tmp_output)
            out_size_mb = os.path.getsize(tmp_output) / (1024 * 1024)

        trim_steps = [
            ("", max_5d, "toissijaiset maat 5 pv (prioriteettimaat täysi)"),
            (max_7d, max_3d, "prioriteettimaat 7 pv, muut 3 pv"),
            (max_5d, max_2d, "prioriteettimaat 5 pv, muut 2 pv"),
            (max_3d, max_2d, "prioriteettimaat 3 pv, muut 2 pv"),
        ]
        for mp, mo, desc in trim_steps:
            if out_size_mb <= MAX_OUTPUT_MB:
                break
            print(f"Tiedosto {out_size_mb:.1f} Mt > {MAX_OUTPUT_MB} Mt, rajataan: {desc}...")
            prog_count, out_size_mb = render(compresslevel=9, max_prio=mp, max_other=mo)

        if out_size_mb > MAX_OUTPUT_MB:
            raise RuntimeError(f"Valmis {output_path} ylittää GitHubin 100 Mt rajan ({out_size_mb:.1f} Mt).")

        os.replace(tmp_output, output_path)
        return prog_count, out_size_mb

    except Exception:
        for p in (tmp_output, output_path + ".l9.tmp"):
            if os.path.exists(p):
                os.remove(p)
        raise


def is_non_linear_channel(t_id: str, ch: dict) -> bool:
    return bool(
        NON_LINEAR_NAME_RE.search(t_id)
        or NON_LINEAR_NAME_RE.search(ch["name"])
        or NON_LINEAR_GROUP_RE.search(ch["group"])
    )


def write_report(
    report_path: str,
    summary_lines: list,
    real_missing: list,
    global_best: dict,
    all_channels: dict,
):
    sorted_missing = sorted(
        real_missing,
        key=lambda t_id: (
            COUNTRY_PRIORITY.get(all_channels[t_id]["country"], 9),
            all_channels[t_id]["group"].lower(),
            all_channels[t_id]["name"].lower(),
        ),
    )

    with open(report_path, "w", encoding="utf-8") as f:
        f.write("=== YHTEENVETO ===\n")
        for line in summary_lines:
            f.write(line + "\n")

        f.write("\n=== PUUTTUVAT LINEAARISET TV-KANAVAT (Pohjoismaat ensin) ===\n")
        for t_id in sorted_missing:
            ch = all_channels[t_id]
            f.write(f"[{ch['group']} | maa={ch['country'] or '-'}] {t_id}  (M3U: {ch['name']})\n")

        f.write("\n=== YHDISTETYT KANAVAT ===\n")
        for t_id in sorted(global_best.keys()):
            score, src, orig_id = global_best[t_id]
            ch = all_channels.get(t_id, {})
            f.write(f"[Taso {score[0]} | {src}] {t_id} ({ch.get('name', '')}) -> {orig_id}\n")


def build_filtered_epg():
    if not M3U_URL:
        raise ValueError("M3U_URL puuttuu! Lisää se GitHub Secrets -asetuksiin.")

    cutoff_date = (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%Y%m%d")
    custom_epg_to_targets, reserved_targets, custom_entries = load_custom_map()
    (
        m3u_by_id_exact,
        m3u_by_id_exact_provider,
        m3u_by_country_slug,
        m3u_by_country_slug_alt,
        m3u_by_country_name,
        m3u_by_country_name_alt,
        m3u_by_fallback_country_name,
        m3u_by_cis_phonetic,
        m3u_by_us_callsign,
        m3u_by_us_callsign_net,
        m3u_by_name_nocountry,
        m3u_by_global_exact,
        all_channels,
    ) = parse_m3u(M3U_URL)

    open_epg_sources = discover_open_epg_sources()

    global_best = {}
    all_meta = {}
    source_files = {}
    seen_custom_epg = set()

    with tempfile.TemporaryDirectory() as tmpdir:
        def fetch_and_scan(
            source_name: str,
            source_rank: int,
            url: str,
            default_countries: list = None,
            timeout: int = 60,
            retries: int = 2,
            sensitive: bool = False,
            fatal: bool = False,
            is_provider: bool = False,
        ):
            safe_fname = re.sub(r"[^a-z0-9_]", "_", source_name.lower()) + ".xml"
            src_path = os.path.join(tmpdir, safe_fname)
            try:
                label = "[Palveluntarjoajan EPG]" if sensitive else url
                print(f"Ladataan lähde ({source_name}): {label}")
                size_mb = download_file(url, src_path, timeout=timeout, retries=retries, sensitive=sensitive)
                print(f"  Ladattu ({size_mb:.1f} Mt), skannataan...")
                seen_c, improved = scan_epg_source(
                    source_name=source_name,
                    source_rank=source_rank,
                    source_path=src_path,
                    default_countries=default_countries or [],
                    cutoff_date=cutoff_date,
                    all_channels=all_channels,
                    custom_epg_to_targets=custom_epg_to_targets,
                    reserved_targets=reserved_targets,
                    m3u_by_id_exact=m3u_by_id_exact,
                    m3u_by_id_exact_provider=m3u_by_id_exact_provider,
                    m3u_by_country_slug=m3u_by_country_slug,
                    m3u_by_country_slug_alt=m3u_by_country_slug_alt,
                    m3u_by_country_name=m3u_by_country_name,
                    m3u_by_country_name_alt=m3u_by_country_name_alt,
                    m3u_by_fallback_country_name=m3u_by_fallback_country_name,
                    m3u_by_cis_phonetic=m3u_by_cis_phonetic,
                    m3u_by_us_callsign=m3u_by_us_callsign,
                    m3u_by_us_callsign_net=m3u_by_us_callsign_net,
                    m3u_by_name_nocountry=m3u_by_name_nocountry,
                    m3u_by_global_exact=m3u_by_global_exact,
                    global_best=global_best,
                    all_meta=all_meta,
                    is_provider=is_provider,
                )
                seen_custom_epg.update(seen_c)
                if improved > 0 or seen_c:
                    source_files[source_name] = src_path
                elif os.path.exists(src_path):
                    os.remove(src_path)
            except Exception as e:
                err_text = sanitize_error(e) if sensitive else str(e)
                if os.path.exists(src_path):
                    os.remove(src_path)
                if fatal:
                    raise
                print(f"  Ohitetaan täydentävä lähde {source_name}: {err_text}")

        # 1. Päälähde: epgshare01
        fetch_and_scan("epgshare01", 0, EPG_PRIMARY_SOURCE, timeout=180, retries=3, fatal=True)

        # 2. Täydentävät open-epg.com-lähteet (maat + alueet + FAST)
        need_by_country = {}
        for t_id, ch in all_channels.items():
            prev = global_best.get(t_id)
            if prev is not None and prev[0][0] <= 4:
                continue
            if is_non_linear_channel(t_id, ch):
                continue

            c = ch["country"]
            if c and c in open_epg_sources:
                need_by_country[c] = need_by_country.get(c, 0) + 1
            for fc in ch["fb_countries"]:
                if fc in open_epg_sources:
                    need_by_country[fc] = need_by_country.get(fc, 0) + 1

        if any(IS_247_RE.search(ch["name"]) for ch in all_channels.values()) and "us" in open_epg_sources:
            need_by_country.setdefault("us", 1)

        special_map = {
            "_ar": ARAB_COUNTRIES,
            "_lam": list(LATAM_COUNTRIES),
            "_af": ["za", "ng", "gh", "ke", "ug", "tz", "sn", "ci", "cm"],
            "_car": ["jm", "do", "pr", "tt", "cu", "ht"],
            "_exyu": ["rs", "hr", "ba", "si", "me", "mk"],
            "_global": [],
            "_extra": [],
        }
        needed_keys = sorted(
            need_by_country.keys(),
            key=lambda c: (COUNTRY_PRIORITY.get(c, 9), -need_by_country[c]),
        )
        for sk in special_map:
            if sk in open_epg_sources:
                needed_keys.append(sk)

        if needed_keys:
            print(f"\nTäydennetään open-epg.com-lähteistä ({len(needed_keys)} ryhmää/maata): {', '.join(needed_keys)}")
            for key in needed_keys:
                urls = open_epg_sources[key]
                def_ccs = special_map.get(key, [key])
                for idx, url in enumerate(urls, start=1):
                    src_label = f"open-epg:{key}" if len(urls) == 1 else f"open-epg:{key}_{idx}"
                    fetch_and_scan(src_label, 1, url, default_countries=def_ccs, timeout=60, retries=2, fatal=False)
                    time.sleep(0.2)

        # 3. Matt Huisman (i.mjh.nz) Plex US, Pluto TV, Samsung TV Plus & AU/NZ
        print("\nTäydennetään FAST- ja AU/NZ-lähteistä (i.mjh.nz)...")
        for mjh_name, mjh_url, mjh_ccs in MJH_SOURCES:
            fetch_and_scan(mjh_name, 2, mjh_url, default_countries=mjh_ccs, timeout=75, retries=2, fatal=False)

        # 4. iptvx.one (Venäjä, Ukraina, Valko-Venäjä, Kazakstan, Kirgisia, Uzbekistan, Armenia, Georgia, Baltia)
        cis_missing = sum(
            1 for t_id, ch in all_channels.items()
            if ch["country"] in CIS_COUNTRIES
            and not is_non_linear_channel(t_id, ch)
            and (t_id not in global_best or global_best[t_id][0][0] > 4)
        )
        if cis_missing >= 5:
            print(f"\nTäydennetään IVY/Venäjä/Ukraina-lähteestä (iptvx.one, puuttuu {cis_missing} kanavaa)...")
            fetch_and_scan("iptvx:cis", 2, IPTVX_CIS_SOURCE, default_countries=CIS_COUNTRIES, timeout=90, retries=2, fatal=False)

        # 5. epg.pw maakohtaiset oppaat maille, joista puuttuu vielä >= 3 lineaarista kanavaa
        epg_pw_need = {}
        for t_id, ch in all_channels.items():
            prev = global_best.get(t_id)
            if prev is not None and prev[0][0] <= 4:
                continue
            if is_non_linear_channel(t_id, ch):
                continue
            c = ch["country"]
            if c in EPG_PW_COUNTRY_MAP:
                epg_pw_need[c] = epg_pw_need.get(c, 0) + 1

        pw_countries = sorted(
            (c for c, cnt in epg_pw_need.items() if cnt >= 3),
            key=lambda c: (COUNTRY_PRIORITY.get(c, 9), -epg_pw_need[c]),
        )
        if pw_countries:
            print(f"\nTäydennetään epg.pw-lähteistä ({len(pw_countries)} maata): {', '.join(pw_countries)}")
            for c in pw_countries:
                pw_code = EPG_PW_COUNTRY_MAP[c]
                pw_url = f"https://epg.pw/xmltv/epg_{pw_code}.xml.gz"
                fetch_and_scan(f"epg.pw:{c}", 2, pw_url, default_countries=[c], timeout=60, retries=2, fatal=False)
                time.sleep(0.2)

        # 6. Palveluntarjoajan oma xmltv.php
        provider_epg = derive_xtream_epg_url(M3U_URL)
        if provider_epg:
            print("\nSkannataan palveluntarjoajan oma EPG-lähde...")
            fetch_and_scan("provider", 3, provider_epg, timeout=180, retries=3, sensitive=True, fatal=False, is_provider=True)

        if not global_best:
            raise RuntimeError("Yhtään aktiivista EPG-osumaa ei löytynyt! Vanha EPG säilytetään.")

        print("\nKierros 2/2: Kootaan lopullinen epg.xml.gz...")
        total_progs, out_size_mb = write_final_epg(
            OUTPUT_FILE, cutoff_date, global_best, all_meta, all_channels, source_files
        )

    for m3u_target, epg_id in custom_entries.items():
        if m3u_target not in global_best:
            if epg_id.lower() in seen_custom_epg:
                print(f"VAROITUS ({CUSTOM_MAP_FILE}): '{epg_id}' löytyi, mutta sillä ei ollut aktiivisia ohjelmia.")
            else:
                print(f"VAROITUS ({CUSTOM_MAP_FILE}): '{epg_id}' (kanavalle '{m3u_target}') ei löytynyt lähteistä.")

    all_missing = sorted(set(all_channels.keys()) - set(global_best.keys()))
    real_missing = []
    non_linear_missing = 0
    missing_groups = {}

    for t_id in all_missing:
        ch = all_channels[t_id]
        if is_non_linear_channel(t_id, ch):
            non_linear_missing += 1
        else:
            real_missing.append(t_id)
            missing_groups[ch["group"]] = missing_groups.get(ch["group"], 0) + 1

    linear_total = sum(1 for t_id, ch in all_channels.items() if not is_non_linear_channel(t_id, ch))
    linear_matched = sum(
        1 for t_id, ch in all_channels.items()
        if t_id in global_best and not is_non_linear_channel(t_id, ch)
    )
    pct = (linear_matched / linear_total * 100.0) if linear_total > 0 else 0.0

    tier_counts = {}
    source_family_counts = {}
    for score, src, _ in global_best.values():
        tier_counts[score[0]] = tier_counts.get(score[0], 0) + 1
        fam = src.split(":", 1)[0]
        source_family_counts[fam] = source_family_counts.get(fam, 0) + 1

    summary_lines = [
        f"Tiedoston koko: {out_size_mb:.2f} Mt",
        f"Tallennettu yhteensä: {len(global_best)} kanavaa ja {total_progs} ohjelmaa",
        f"Lineaaristen TV-kanavien kattavuus: {linear_matched}/{linear_total} ({pct:.1f} %)",
        f"Ohitettiin {non_linear_missing} kpl ei-lineaarisia kanavia (tapahtumat/ottelut, 24/7, N1 Play, aikuisviihde, radiot, PPV).",
        f"Ilman EPG-osumaa jäi {len(real_missing)} lineaarista TV-kanavaa.",
        "Osumat lähteittäin:",
    ]
    for fam, cnt in sorted(source_family_counts.items(), key=lambda x: -x[1]):
        summary_lines.append(f"  {fam}: {cnt} kanavaa")

    summary_lines.append(
        "Osumat tasoittain (1=custom, 2=ID, 3=maa+nimi/FCC, 4=alias/alue, 5=provider, 6=ydinnimi, 7=sumea, 8=kv-täsmä/maaton):"
    )
    for t in sorted(tier_counts):
        summary_lines.append(f"  Taso {t}: {tier_counts[t]} kanavaa")

    if missing_groups:
        summary_lines.append("Eniten puuttuvia lineaarisia TV-kanavia sisältävät ryhmät (Top 15):")
        for grp, cnt in sorted(missing_groups.items(), key=lambda x: -x[1])[:15]:
            summary_lines.append(f"  - {grp}: {cnt} kpl")

    write_report(REPORT_FILE, summary_lines, real_missing, global_best, all_channels)

    print("\nValmis!")
    for line in summary_lines:
        print(line)

    nordic_missing = [
        t_id for t_id in real_missing if all_channels[t_id]["country"] in {"fi", "se", "no", "dk"}
    ]
    if nordic_missing:
        print(f"\nPuuttuvat pohjoismaiset lineaariset kanavat ({len(nordic_missing)} kpl):")
        for t_id in nordic_missing[:80]:
            ch = all_channels[t_id]
            print(f"  - [{ch['group']} | maa={ch['country']}] {t_id}  (M3U: {ch['name']})")


if __name__ == "__main__":
    build_filtered_epg()
