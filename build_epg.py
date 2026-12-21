from datetime import datetime, timedelta, timezone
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
import urllib.request
import xml.etree.ElementTree as ET

M3U_URL = os.environ.get("M3U_URL", "").strip()
EPG_SOURCE = "https://epgshare01.online/epgshare01/epg_ripper_ALL_SOURCES1.xml.gz"
OUTPUT_FILE = "epg.xml.gz"
CUSTOM_MAP_FILE = "custom_map.json"
MAX_OUTPUT_MB = 95.0
IO_BUFFER_BYTES = 1024 * 1024
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Tunnetut maatunnukset ja aliakset -> epgshare01:n 2-kirjaiminen maakoodi
COUNTRY_ALIASES = {
    "fi": "fi", "fin": "fi", "finland": "fi", "suomi": "fi",
    "se": "se", "sv": "se", "swe": "se", "sweden": "se", "sverige": "se",
    "no": "no", "nor": "no", "norway": "no", "norge": "no",
    "dk": "dk", "den": "dk", "dnk": "dk", "denmark": "dk", "danmark": "dk",
    "is": "is", "isl": "is", "iceland": "is",
    "uk": "uk", "gb": "uk", "gbr": "uk", "united kingdom": "uk",
    "ie": "ie", "irl": "ie", "ireland": "ie",
    "us": "us", "usa": "us", "united states": "us",
    "ca": "ca", "can": "ca", "canada": "ca",
    "au": "au", "aus": "au", "australia": "au",
    "nz": "nz", "nzl": "nz", "new zealand": "nz",
    "de": "de", "ger": "de", "deu": "de", "germany": "de", "deutschland": "de",
    "fr": "fr", "fra": "fr", "fre": "fr", "france": "fr",
    "es": "es", "esp": "es", "spa": "es", "spain": "es",
    "it": "it", "ita": "it", "italy": "it", "italia": "it",
    "nl": "nl", "nld": "nl", "ned": "nl", "netherlands": "nl", "holland": "nl",
    "be": "be", "bel": "be", "belgium": "be",
    "pl": "pl", "pol": "pl", "poland": "pl", "polska": "pl",
    "pt": "pt", "prt": "pt", "por": "pt", "portugal": "pt",
    "at": "at", "aut": "at", "austria": "at",
    "ch": "ch", "che": "ch", "sui": "ch", "switzerland": "ch",
    "ee": "ee", "est": "ee", "estonia": "ee",
    "lv": "lv", "lva": "lv", "latvia": "lv",
    "lt": "lt", "ltu": "lt", "lithuania": "lt",
    "tr": "tr", "tur": "tr", "turkey": "tr",
    "gr": "gr", "grc": "gr", "gre": "gr", "greece": "gr",
    "ru": "ru", "rus": "ru", "russia": "ru",
    "ua": "ua", "ukr": "ua", "ukraine": "ua",
    "cz": "cz", "cze": "cz", "czech": "cz",
    "sk": "sk", "svk": "sk", "slovakia": "sk",
    "hu": "hu", "hun": "hu", "hungary": "hu",
    "ro": "ro", "rou": "ro", "rom": "ro", "romania": "ro",
    "bg": "bg", "bgr": "bg", "bul": "bg", "bulgaria": "bg",
    "hr": "hr", "hrv": "hr", "cro": "hr", "croatia": "hr",
    "rs": "rs", "srb": "rs", "serbia": "rs",
    "br": "br", "bra": "br", "brazil": "br",
    "mx": "mx", "mex": "mx", "mexico": "mx",
    "ar": "ar", "arg": "ar", "argentina": "ar",
    "za": "za", "zaf": "za", "south africa": "za",
    "in": "in", "ind": "in", "india": "in",
    "jp": "jp", "jpn": "jp", "japan": "jp",
    "kr": "kr", "kor": "kr", "korea": "kr",
    "il": "il", "isr": "il", "israel": "il",
    "ae": "ae", "uae": "ae",
}
KNOWN_EPG_COUNTRIES = set(COUNTRY_ALIASES.values())
SHORT_COUNTRY_CODES = "|".join(sorted((k for k in COUNTRY_ALIASES if len(k) <= 3), key=len, reverse=True))
LONG_COUNTRY_NAMES = "|".join(sorted((re.escape(k) for k in COUNTRY_ALIASES if len(k) > 3), key=len, reverse=True))
AMBIGUOUS_UPPER_WORDS = {"at", "be", "in", "is", "it", "no", "us"}

# Ensisijaisuusjärjestys maattomille M3U-kanaville
COUNTRY_PRIORITY = {"fi": 0, "se": 1, "no": 1, "dk": 1, "uk": 2, "us": 2}

# Merkit, joita NFKD ei taita ASCII-muotoon
EXTRA_FOLD_MAP = str.maketrans({
    "ø": "o", "æ": "ae", "ß": "ss", "ł": "l", "đ": "d", "ı": "i", "ð": "d", "þ": "th",
})

# M3U-parsinnan regex-lausekkeet
EXTINF_NAME_RE = re.compile(r'#EXTINF:[^,"]*(?:"[^"]*"[^,"]*)*,(.*)')
TVG_ID_RE = re.compile(r'tvg-id="([^"]*)"', re.IGNORECASE)
TVG_NAME_RE = re.compile(r'tvg-name="([^"]*)"', re.IGNORECASE)
GROUP_TITLE_RE = re.compile(r'group-title="([^"]*)"', re.IGNORECASE)
VOD_URL_RE = re.compile(r"(/movie/|/series/|\.(mp4|mkv|avi|mov|m4v)(\?|$))", re.IGNORECASE)
URL_SANITIZE_RE = re.compile(r"https?://\S+", re.IGNORECASE)
DUMMY_IDS = {"", "0", "none", "null", "n/a", "na", "-", "dummy", "unknown", "undefined"}

# Etuliite-, maapääte- ja laatutagien tunnistus
PUNCT_PREFIX_RE = re.compile(
    rf"^[\[\(]?({SHORT_COUNTRY_CODES})(?:/(?:{SHORT_COUNTRY_CODES}))?[\]\)]?\s*[:|\-•┃/]+\s*",
    re.IGNORECASE,
)
UPPER_SPACE_PREFIX_RE = re.compile(rf"^({SHORT_COUNTRY_CODES.upper()})\s+(.+)$")
TRAILING_COUNTRY_RE = re.compile(rf"\s*[\[\(]({SHORT_COUNTRY_CODES})[\]\)]\s*$", re.IGNORECASE)
GROUP_COUNTRY_NAME_RE = re.compile(rf"\b({LONG_COUNTRY_NAMES})\b", re.IGNORECASE)
EPG_ID_COUNTRY_RE = re.compile(r"\.([a-z]{2})\d*(?:@[^.]+)?$")

# Lookaround estää sulkumerkkien jäämisen roikkumaan (esim. "Nelonen (FI) [HD]")
QUALITY_TAG_RE = re.compile(
    r"(?<![^\W_])"
    r"(?:fhd\+?|uhd\+?|4k\+?|8k|hd|sd|hevc|h\.?265|h\.?264|raw|vip|backup|50fps|60fps|25fps|1080p|720p|hq|lq)"
    r"(?![^\W_])",
    re.IGNORECASE,
)
EMPTY_BRACKETS_RE = re.compile(r"[\[\(]\s*[\]\)]")

# Suodattaa puuttuvien lokista pois kanavat, joille ei yleensä ole julkista EPG:tä
IGNORE_MISSING_PATTERN = re.compile(
    r"(\b24/7\b|\b24x7\b|\bppv\b|\bevent\b|\blive\s*event\b|\bmatch\s*\d+\b)",
    re.IGNORECASE,
)


def sanitize_error(err: Exception) -> str:
    """Poistaa URL-osoitteet virheviesteistä, etteivät salaiset tunnukset vuoda julkiseen lokiin."""
    if isinstance(err, urllib.error.HTTPError):
        return f"HTTP {err.code} {err.reason}"
    msg = URL_SANITIZE_RE.sub("[URL PIILOTETTU]", str(err))
    return f"{type(err).__name__}: {msg}"


def fold_text(text: str) -> str:
    """Taittaa aksentit ja erikoiskirjaimet (esim. é->e, ö->o, ø->o) ASCII-vertailua varten."""
    text = text.lower().translate(EXTRA_FOLD_MAP)
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def strip_quality_tags(text: str) -> str:
    """Poistaa laatutagit ja tyhjiksi jääneet sulkeet siististi."""
    cleaned = QUALITY_TAG_RE.sub(" ", text)
    cleaned = EMPTY_BRACKETS_RE.sub(" ", cleaned)
    return cleaned.strip()


def extract_epg_country(channel_id: str) -> str:
    """Poimii 2-kirjaimisen maatunnuksen EPG/tvg-id:n lopusta (esim. Yle.TV1.fi -> fi)."""
    m = EPG_ID_COUNTRY_RE.search(channel_id.strip().lower())
    if m and m.group(1) in KNOWN_EPG_COUNTRIES:
        return m.group(1)
    return ""


def strip_punct_prefix(raw_name: str):
    """Poistaa välimerkillä erotetun maatunnuksen (esim. 'FI: ', 'UK | ', '[NO] - ')."""
    text = raw_name.strip()
    m = PUNCT_PREFIX_RE.match(text)
    if m:
        code = COUNTRY_ALIASES.get(m.group(1).lower(), "")
        return code, text[m.end():].strip()
    return "", text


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

    c, _ = strip_punct_prefix(ch_name)
    if c:
        return c

    if group_title:
        c, _ = strip_punct_prefix(group_title)
        if c:
            return c
        m_long = GROUP_COUNTRY_NAME_RE.search(group_title)
        if m_long:
            return COUNTRY_ALIASES.get(m_long.group(1).lower(), "")
        gt_token = re.split(r"[\s:|\-•┃/]+", group_title.strip(), maxsplit=1)[0].lower()
        if gt_token in COUNTRY_ALIASES:
            return COUNTRY_ALIASES[gt_token]

    no_quality = strip_quality_tags(ch_name)
    m_trail = TRAILING_COUNTRY_RE.search(no_quality)
    if m_trail:
        return COUNTRY_ALIASES.get(m_trail.group(1).lower(), "")

    c, _ = strip_upper_space_prefix(ch_name.strip())
    if c:
        return c

    return ""


def normalize_name(raw_name: str, expected_country: str = "", allow_space_prefix: bool = False) -> str:
    """Siivoaa maatunnukset, laatumerkinnät ja aksentit tarkkaa nimivertailua varten."""
    cleaned = strip_quality_tags(raw_name)
    cleaned = TRAILING_COUNTRY_RE.sub("", cleaned).strip()
    _, cleaned = strip_punct_prefix(cleaned)

    if allow_space_prefix:
        prefix_country, rest = strip_upper_space_prefix(cleaned)
        if prefix_country and (not expected_country or prefix_country == expected_country):
            cleaned = rest

    folded = fold_text(cleaned)
    # Säilytetään '+' jotta esim. Discovery+ ja +1-kanavat eivät sekoitu pääkanavaan
    return re.sub(r"[^a-z0-9+]", "", folded)


def is_programme_expired(stop_attr: str, cutoff_date: str) -> bool:
    """Tarkistaa turvallisesti, onko ohjelma päättynyt yli 2 vuorokautta sitten."""
    return len(stop_attr) >= 8 and stop_attr[:8].isdigit() and stop_attr[:8] < cutoff_date


def urlopen_with_retry(url: str, timeout: int = 60, retries: int = 3, sensitive: bool = False):
    """Avaa HTTP-yhteyden uudelleenyrityksillä ilman tunnusten vuotoriskiä lokiin."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(1, retries + 1):
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except Exception as e:
            err_text = sanitize_error(e) if sensitive else str(e)
            if attempt == retries:
                if sensitive:
                    raise RuntimeError(f"M3U-lataus epäonnistui {retries} yrityksen jälkeen ({err_text}).") from None
                raise
            print(f"Latausyritys {attempt}/{retries} epäonnistui ({err_text}). Yritetään uudelleen 10s kuluttua...")
            time.sleep(10)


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
    by_country_name_stripped = {}
    by_name_nocountry = {}
    all_channels = {}
    channel_aliases = {}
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
                all_channels.setdefault(target_id, ch_name or target_id)
                aliases = channel_aliases.setdefault(target_id, [])
                for alias in (ch_name, tvg_name):
                    if alias and alias not in aliases:
                        aliases.append(alias)

                country = extract_m3u_country(tvg_id, ch_name, group_title)

                if tvg_id:
                    by_id.setdefault(tvg_id.lower(), set()).add(target_id)
                    if "@" in tvg_id:
                        base_id = tvg_id.split("@", 1)[0].strip().lower()
                        if base_id:
                            by_id.setdefault(base_id, set()).add(target_id)

                for candidate_name in (ch_name, tvg_name):
                    if not candidate_name:
                        continue
                    norm_exact = normalize_name(candidate_name, allow_space_prefix=False)
                    norm_stripped = normalize_name(
                        candidate_name, expected_country=country, allow_space_prefix=True
                    )
                    if country:
                        if norm_exact:
                            by_country_name.setdefault((country, norm_exact), set()).add(target_id)
                        if norm_stripped and norm_stripped != norm_exact:
                            by_country_name_stripped.setdefault((country, norm_stripped), set()).add(target_id)
                    else:
                        if norm_exact:
                            by_name_nocountry.setdefault(norm_exact, set()).add(target_id)

            pending_extinf = None
            pending_extgrp = ""

    print(f"M3U luettu: {len(all_channels)} TV-kanavaa (ohitettiin {vod_skipped} VOD-nimikettä).")
    if not all_channels:
        raise RuntimeError("M3U-listasta ei löytynyt yhtään kanavaa! Keskeytetään, jotta vanha EPG ei tyhjene.")

    return by_id, by_country_name, by_country_name_stripped, by_name_nocountry, all_channels, channel_aliases


def download_file(url: str, dest_path: str):
    """Lataa EPG-lähdetiedoston levylle ennen parsimista."""
    print(f"Ladataan EPG-lähde: {url}")
    with urlopen_with_retry(url, timeout=180, sensitive=False) as resp, open(dest_path, "wb") as out_f:
        shutil.copyfileobj(resp, out_f, length=IO_BUFFER_BYTES)
    size_mb = os.path.getsize(dest_path) / (1024 * 1024)
    print(f"Ladattu ({size_mb:.1f} Mt). Aloitetaan kaksivaiheinen suodatus...")


def build_channel_xml(target_id: str, m3u_aliases: list, display_names: list, icons: list) -> bytes:
    """Rakentaa XMLTV-standardin mukaisen <channel>-elementin turvallisesti."""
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


def pass1_match_channels(
    source_path: str,
    cutoff_date: str,
    custom_epg_to_targets,
    reserved_targets,
    m3u_by_id,
    m3u_by_country_name,
    m3u_by_country_name_stripped,
    m3u_by_name_nocountry,
):
    """Kierros 1: Kerää ehdokkaat ja varmistaa, että valituilla kanavilla on ajankohtaisia ohjelmia."""
    print("Kierros 1/2: Etsitään parhaat aktiiviset kanavaosumat...")
    candidates = {}         # target_id -> {orig_id: (tier, country_rank)}
    channel_meta = {}       # orig_id -> (display_names, icons)
    orig_has_progs = set()  # orig_id:t, joilla on vähintään yksi ajankohtainen <programme>
    seen_custom_epg = set() # custom_map.json-tunnisteet, jotka löytyivät <channel>-tageista

    def add_candidate(target_id: str, score: tuple, orig_id: str) -> bool:
        by_orig = candidates.setdefault(target_id, {})
        prev = by_orig.get(orig_id)
        if prev is None or score < prev:
            by_orig[orig_id] = score
            return True
        return False

    with gzip.open(source_path, "rb") as raw_gz, io.BufferedReader(raw_gz, buffer_size=IO_BUFFER_BYTES) as gz_in:
        context = ET.iterparse(gz_in, events=("start", "end"))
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
                        epg_country = extract_epg_country(orig_id_lower)
                        country_rank = COUNTRY_PRIORITY.get(epg_country, 3)
                        display_names = [
                            dn.text.strip() for dn in elem.findall("display-name")
                            if dn.text and dn.text.strip()
                        ]
                        matched = False

                        # Taso 1: Manuaalinen custom_map.json
                        if orig_id_lower in custom_epg_to_targets:
                            seen_custom_epg.add(orig_id_lower)
                            for t_id in custom_epg_to_targets[orig_id_lower]:
                                if add_candidate(t_id, (1, 0), orig_id):
                                    matched = True

                        # Taso 2: Tarkka tvg-id-osuma
                        if orig_id_lower in m3u_by_id:
                            for t_id in m3u_by_id[orig_id_lower]:
                                if t_id not in reserved_targets and add_candidate(t_id, (2, 0), orig_id):
                                    matched = True

                        # Tasot 3–5: Nimiosumat (tarkka -> välilyöntietuliite poistettu -> maaton)
                        for dn in display_names:
                            norm = normalize_name(dn, allow_space_prefix=False)
                            if not norm:
                                continue
                            if epg_country:
                                if (epg_country, norm) in m3u_by_country_name:
                                    for t_id in m3u_by_country_name[(epg_country, norm)]:
                                        if t_id not in reserved_targets and add_candidate(t_id, (3, 0), orig_id):
                                            matched = True
                                if (epg_country, norm) in m3u_by_country_name_stripped:
                                    for t_id in m3u_by_country_name_stripped[(epg_country, norm)]:
                                        if t_id not in reserved_targets and add_candidate(t_id, (4, 0), orig_id):
                                            matched = True
                            if norm in m3u_by_name_nocountry:
                                for t_id in m3u_by_name_nocountry[norm]:
                                    if t_id not in reserved_targets and add_candidate(t_id, (5, country_rank), orig_id):
                                        matched = True

                        if matched and orig_id not in channel_meta:
                            icons = [
                                ic.attrib.get("src", "").strip()
                                for ic in elem.findall("icon")
                                if ic.attrib.get("src", "").strip()
                            ]
                            channel_meta[orig_id] = (display_names, icons)

                elif elem.tag == "programme":
                    orig_ch = elem.attrib.get("channel", "").strip()
                    if orig_ch and orig_ch not in orig_has_progs:
                        stop_attr = elem.attrib.get("stop", "")
                        if not is_programme_expired(stop_attr, cutoff_date):
                            orig_has_progs.add(orig_ch)

                elem.clear()
                root.clear()

            depth -= 1

    best_match = {}
    epg_to_targets = {}
    for t_id, by_orig in candidates.items():
        active = [(score, orig_id) for orig_id, score in by_orig.items() if orig_id in orig_has_progs]
        if active:
            best_score, best_orig = min(active, key=lambda x: x[0])
            best_match[t_id] = (best_score, best_orig)
            epg_to_targets.setdefault(best_orig, []).append(t_id)

    return best_match, epg_to_targets, channel_meta, seen_custom_epg


def pass2_write_epg(
    source_path: str,
    output_path: str,
    cutoff_date: str,
    best_match,
    epg_to_targets,
    channel_meta,
    channel_aliases,
):
    """Kierros 2: Kirjoittaa ensin kaikki <channel>-elementit ja suoratoistaa ajankohtaiset ohjelmat."""
    print(f"Kierros 2/2: Kirjoitetaan {len(best_match)} kanavan ohjelmatiedot...")
    prog_count = 0
    tmp_output = output_path + ".tmp"

    try:
        with (
            gzip.open(source_path, "rb") as raw_gz_in,
            io.BufferedReader(raw_gz_in, buffer_size=IO_BUFFER_BYTES) as gz_in,
            gzip.open(tmp_output, "wb", compresslevel=6) as raw_gz_out,
            io.BufferedWriter(raw_gz_out, buffer_size=IO_BUFFER_BYTES) as out,
        ):
            out.write(b'<?xml version="1.0" encoding="utf-8"?>\n<tv generator-info-name="Nordic1-EPG">\n')

            for t_id in sorted(best_match.keys()):
                _, orig_id = best_match[t_id]
                display_names, icons = channel_meta.get(orig_id, ([], []))
                aliases = channel_aliases.get(t_id, [t_id])
                out.write(build_channel_xml(t_id, aliases, display_names, icons))

            context = ET.iterparse(gz_in, events=("start", "end"))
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
                                out.write(ET.tostring(elem, encoding="utf-8") + b"\n")
                                prog_count += 1

                    elem.clear()
                    root.clear()

                depth -= 1

            out.write(b"</tv>\n")

        if prog_count == 0:
            raise RuntimeError("Yhtään ohjelmatietoa ei kirjoitettu! Keskeytetään, jotta vanha EPG säilyy.")

        out_size_mb = os.path.getsize(tmp_output) / (1024 * 1024)
        if out_size_mb > MAX_OUTPUT_MB:
            raise RuntimeError(
                f"Valmis {output_path} on liian suuri GitHubiin ({out_size_mb:.1f} Mt, raja {MAX_OUTPUT_MB} Mt)."
            )

        os.replace(tmp_output, output_path)
        return prog_count, out_size_mb

    except Exception:
        if os.path.exists(tmp_output):
            os.remove(tmp_output)
        raise


def build_filtered_epg():
    if not M3U_URL:
        raise ValueError("M3U_URL puuttuu! Lisää se GitHub Secrets -asetuksiin.")

    cutoff_date = (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%Y%m%d")
    custom_epg_to_targets, reserved_targets, custom_entries = load_custom_map()
    (
        m3u_by_id,
        m3u_by_country_name,
        m3u_by_country_name_stripped,
        m3u_by_name_nocountry,
        all_channels,
        channel_aliases,
    ) = parse_m3u(M3U_URL)

    with tempfile.TemporaryDirectory() as tmpdir:
        source_path = os.path.join(tmpdir, "source.xml.gz")
        download_file(EPG_SOURCE, source_path)

        best_match, epg_to_targets, channel_meta, seen_custom_epg = pass1_match_channels(
            source_path,
            cutoff_date,
            custom_epg_to_targets,
            reserved_targets,
            m3u_by_id,
            m3u_by_country_name,
            m3u_by_country_name_stripped,
            m3u_by_name_nocountry,
        )

        if not best_match:
            raise RuntimeError("Yhtään aktiivista kanavaosumaa ei löytynyt! Keskeytetään, jotta vanha EPG säilyy.")

        prog_count, out_size_mb = pass2_write_epg(
            source_path, OUTPUT_FILE, cutoff_date, best_match, epg_to_targets, channel_meta, channel_aliases
        )

    for m3u_target, epg_id in custom_entries.items():
        if m3u_target not in best_match:
            if epg_id.lower() in seen_custom_epg:
                print(
                    f"VAROITUS ({CUSTOM_MAP_FILE}): '{epg_id}' (kanavalle '{m3u_target}') löytyi, "
                    "mutta sillä ei ole ajankohtaisia ohjelmatietoja!"
                )
            else:
                print(
                    f"VAROITUS ({CUSTOM_MAP_FILE}): EPG-tunnistetta '{epg_id}' "
                    f"(kanavalle '{m3u_target}') ei löytynyt lähteestä!"
                )
        elif m3u_target not in all_channels:
            print(f"HUOM ({CUSTOM_MAP_FILE}): Kanavaa '{m3u_target}' ei löytynyt nykyisestä M3U-listasta.")

    all_missing = sorted(set(all_channels.keys()) - set(best_match.keys()))
    real_missing = []
    ignored_count = 0

    for t_id in all_missing:
        ch_name = all_channels[t_id]
        if IGNORE_MISSING_PATTERN.search(t_id) or IGNORE_MISSING_PATTERN.search(ch_name):
            ignored_count += 1
        else:
            real_missing.append(t_id)

    print(f"\nValmis! Tiedoston koko: {out_size_mb:.2f} Mt")
    print(f"Tallennettu {len(best_match)} kanavaa ja {prog_count} ohjelmaa.")
    print(f"Ohitettiin {ignored_count} kpl 24/7- ja PPV-kanavaa.")
    print(f"Ilman EPG-osumaa jäi {len(real_missing)} varsinaista kanavaa:")
    for t_id in real_missing:
        print(f"  - {t_id}  (M3U nimi: {all_channels[t_id]})")


if __name__ == "__main__":
    build_filtered_epg()
