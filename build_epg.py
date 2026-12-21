import gzip
import os
import re
import urllib.request
import xml.etree.ElementTree as ET

M3U_URL = os.environ.get("M3U_URL", "").strip()
EPG_SOURCE = "https://epgshare01.online/epgshare01/epg_ripper_ALL_SOURCES1.xml.gz"
OUTPUT_FILE = "epg.xml.gz"


def normalize_name(name: str) -> str:
    """Siivoaa maatunnukset ja laatumerkinnät nimivertailua varten."""
    name = name.lower()
    # Poista yleiset etuliitteet esim. "FI: ", "UK | ", "SE - "
    name = re.sub(r"^[a-z]{2,3}\s*[:|\-]\s*", "", name)
    # Poista laatutagit
    name = re.sub(r"\b(fhd|uhd|hd|sd|4k|hevc|raw|vip|backup|50fps|60fps)\b", "", name)
    # Jätä vain kirjaimet ja numerot
    return re.sub(r"[^a-z0-9äöå]", "", name)


def parse_m3u(url: str):
    """Hakee M3U-listan ja kerää kanavien tvg-id:t ja siivotut nimet."""
    print("Haetaan M3U-soittolista...")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        lines = resp.read().decode("utf-8", errors="ignore").splitlines()

    by_id = {}
    by_name = {}

    for line in lines:
        if not line.startswith("#EXTINF"):
            continue
        id_match = re.search(r'tvg-id="([^"]*)"', line)
        tvg_id = id_match.group(1).strip() if id_match else ""
        ch_name = line.rsplit(",", 1)[-1].strip()

        target_id = tvg_id if tvg_id else ch_name
        if not target_id:
            continue

        if tvg_id:
            by_id.setdefault(tvg_id.lower(), set()).add(target_id)
        norm = normalize_name(ch_name)
        if norm:
            by_name.setdefault(norm, set()).add(target_id)

    print(f"M3U luettu: {len(by_id)} tvg-id:tä, {len(by_name)} kanavanimeä.")
    return by_id, by_name


def build_filtered_epg():
    if not M3U_URL:
        raise ValueError("M3U_URL puuttuu! Lisää se GitHub Secrets -asetuksiin.")

    m3u_by_id, m3u_by_name = parse_m3u(M3U_URL)

    print(f"Ladataan ja suodatetaan: {EPG_SOURCE}")
    req = urllib.request.Request(EPG_SOURCE, headers={"User-Agent": "Mozilla/5.0"})
    epg_to_targets = {}
    written_channels = set()
    prog_count = 0

    with urllib.request.urlopen(req, timeout=180) as resp:
        with gzip.GzipFile(fileobj=resp) as gz_in, gzip.open(OUTPUT_FILE, "wb", compresslevel=9) as out:
            out.write(b'<?xml version="1.0" encoding="utf-8"?>\n<tv generator-info-name="Nordic1-EPG">\n')

            for _, elem in ET.iterparse(gz_in, events=("end",)):
                if elem.tag == "channel":
                    orig_id = elem.attrib.get("id", "")
                    targets = set()

                    # 1. Tarkka tvg-id-osuma
                    if orig_id.lower() in m3u_by_id:
                        targets.update(m3u_by_id[orig_id.lower()])

                    # 2. Nimiosuma display-name-kentistä
                    for dn in elem.findall("display-name"):
                        if dn.text:
                            norm = normalize_name(dn.text)
                            if norm in m3u_by_name:
                                targets.update(m3u_by_name[norm])

                    if targets:
                        epg_to_targets[orig_id] = targets
                        for t_id in targets:
                            if t_id not in written_channels:
                                elem.attrib["id"] = t_id
                                out.write(ET.tostring(elem, encoding="utf-8") + b"\n")
                                written_channels.add(t_id)

                    elem.clear()

                elif elem.tag == "programme":
                    orig_ch = elem.attrib.get("channel", "")
                    targets = epg_to_targets.get(orig_ch)
                    if targets:
                        for t_id in targets:
                            elem.attrib["channel"] = t_id
                            out.write(ET.tostring(elem, encoding="utf-8") + b"\n")
                            prog_count += 1
                    elem.clear()

            out.write(b"</tv>\n")

    print(f"Valmis! Tallennettu {len(written_channels)} kanavaa ja {prog_count} ohjelmaa.")


if __name__ == "__main__":
    build_filtered_epg()
