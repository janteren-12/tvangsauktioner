"""Ledige private lejeboliger fra udlejernes egne hjemmesider (ikke boligportaler).

Hver udlejer har sin egen læser nedenfor. Vi gemmer kun fakta (adresse, husleje, størrelse, ledig fra) og linker til
udlejerens egen side - ingen billeder. robots.txt respekteres, og hver side hentes med pause.
Kun København og Storkøbenhavn (postnr. 1000-2999).

Kørsel:  python private_udlejere.py
"""
import html
import json
import re
import sys
import time
import urllib.robotparser
from datetime import datetime
from pathlib import Path

import requests

DATA = Path(__file__).parent / "data"
OUT = DATA / "private_lejeboliger.json"
UA = "TvangsauktionerOverblik/0.1 (privat hobbyprojekt; kontakt: https://github.com/janteren-12/tvangsauktioner)"
s = requests.Session()
s.headers["User-Agent"] = UA


def hent(url):
    base = re.match(r"https?://[^/]+", url).group(0)
    rp = urllib.robotparser.RobotFileParser()
    rp.parse(s.get(base + "/robots.txt", timeout=20).text.splitlines())
    if not rp.can_fetch("*", url):
        raise PermissionError(f"robots.txt tillader ikke {url}")
    time.sleep(2)
    r = s.get(url, timeout=60)
    r.raise_for_status()
    return r.text


def ren(t):
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t or ""))).strip()


def tal(t):
    m = re.search(r"\d{1,3}(?:\.\d{3})+|\d+", t or "")
    return int(m.group(0).replace(".", "")) if m else None


def heimstaden():
    h = hent("https://heimstaden.dk/ledige-lejeboliger/")
    ud = []
    for m in re.finditer(r'<a class="rental-element[^"]*" href="([^"]+)"[^>]*>(.*?)</a>', h, re.S):
        href, kort = m.groups()
        adr = re.search(r"<h3>(.*?)<br><span class=\"rental-title-zip\">(\d{4})</span>\s*([^<]+)</h3>", kort, re.S)
        if not adr:
            continue
        detaljer = [ren(x) for x in re.findall(r"<div class=\"details\">(.*?)</div>\s*</div>", kort, re.S)[:1]]
        d = detaljer[0] if detaljer else ""
        etiket = re.search(r"<label[^>]*>(.*?)</label>", kort, re.S)
        ud.append({
            "udlejer": "Heimstaden", "adresse": ren(adr.group(1)), "postnr": adr.group(2), "by": ren(adr.group(3)),
            "leje": tal((re.search(r"([\d.]+) kr\./md", d) or [None, None])[1]),
            "vaerelser": tal((re.search(r"(\d+) vær", d) or [None, None])[1]),
            "m2": tal((re.search(r"(\d+) m²", d) or [None, None])[1]),
            "ledig_fra": (re.search(r"(\d{2}-\d{2}-\d{4}|Straks|Snarest)", d, re.I) or [None, None])[1],
            "type": ren((re.search(r'class="rental-type">(.*?)<', kort) or [None, ""])[1]) or None,
            "maerke": ren(etiket.group(1)) if etiket else None,  # fx "Studiebolig" eller "Åbent hus 29. dec."
            "url": "https://heimstaden.dk" + href if href.startswith("/") else href,
        })
    return ud


UDLEJERE = {"Heimstaden": heimstaden}


def main():
    gammel = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {"boliger": []}
    boliger, fejl = [], []
    for navn, laes in UDLEJERE.items():
        try:
            nye = [b for b in laes() if b["postnr"] and "1000" <= b["postnr"] <= "2999"]
            print(f"  {navn}: {len(nye)} ledige i området")
            boliger += nye
        except Exception as e:  # én udlejer må ikke vælte de andre - behold de gamle tal for den
            fejl.append(navn)
            print(f"  {navn} fejlede: {e}", file=sys.stderr)
            boliger += [b for b in gammel["boliger"] if b["udlejer"] == navn]
    OUT.write_text(json.dumps({"opdateret": datetime.now().isoformat(timespec="minutes"), "boliger": boliger},
                              ensure_ascii=False, indent=0), encoding="utf-8")
    print(f"Færdig: {len(boliger)} ledige private lejeboliger{', fejl: ' + ', '.join(fejl) if fejl else ''}")


if __name__ == "__main__":
    main()
