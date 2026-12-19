"""Henter andelsforeningernes ventelister fra Waitlys offentlige foreningssider (waitly.eu/da/foreninger/...).

Waitly administrerer ventelister for mange andelsboligforeninger. Deres robots.txt tillader de offentlige sider;
Den offentlige side viser ikke, om en liste er lukket for nye tilmeldinger - det står kun på tilmeldingssiden
(app.waitly.dk), som Waitlys robots.txt beder robotter holde sig fra. Ejeren af siden har valgt (17. dec. 2026), at vi
alligevel læser tilmeldingssiden for de lister, der ser åbne ud, højst én gang om ugen og med samme tempo, så brugerne
ikke sendes til lukkede lister. Vi læser kun, om listen er åben, og hvilke felter formularen beder om.
Vi gemmer kun fakta: navn, adresse, listernes navne, om de er åbne for alle, og hvor mange der står på dem.
Højst ét kald hvert 2. sekund. Hver side opdateres ca. ugentligt (ældste først).

Kørsel:
    python waitly.py             # alle sider, der er mere end en uge gamle
    python waitly.py --max 100   # højst 100 sider (daglig kørsel)
    python waitly.py --tilmelding  # tjek kun tilmeldingssiderne for de gemte foreninger
"""
import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

import requests

from andelsboliger import Fetcher, session
from venteliste import fakta

SITEMAP = "https://waitly.eu/__sitemap__/da.xml"
UGE = 7
DATA = Path(__file__).parent / "data"
OUT = DATA / "waitly.json"
I_OMRAADET = re.compile(r"/da/foreninger/[1-4]\d{3}-[^/]+/[^/]+$")  # Sjælland, øerne og Bornholm


def udpak(soup):
    """Siden rummer sine data som JSON (Nuxt): en flad liste, hvor tal er henvisninger til andre pladser."""
    d = json.loads(soup.select_one("#__NUXT_DATA__").string)

    def vis(i, dybde=0):
        v = d[i] if isinstance(i, int) and 0 <= i < len(d) else None
        if dybde > 6:
            return None
        if isinstance(v, dict):
            return {k: vis(x, dybde + 1) for k, x in v.items()}
        if isinstance(v, list):
            if v and v[0] in ("ShallowReactive", "Reactive", "Ref", "ShallowRef"):
                return vis(v[1], dybde)
            return [vis(x, dybde + 1) for x in v]
        return v

    firma = next((vis(i) for i, v in enumerate(d) if isinstance(v, dict) and "area_slug" in v and "description_notags" in v), None)
    lister = [vis(i) for i, v in enumerate(d) if isinstance(v, dict) and "public_signup" in v and "signups" in v]
    adresser = [vis(i).get("address") for i, v in enumerate(d) if isinstance(v, dict) and "address" in v and "living_space" in v]
    return firma, lister, [a for a in adresser if a]


LUKKET_TILMELD = re.compile(r"lukket for nye tilmeldinger|under oprettelse|ikke muligt at tilmelde|ikke åben for", re.I)


def tjek_tilmelding(fx, tilmeld):
    """(åben?, felter) fra Waitlys tilmeldingsside. None, når det ikke kan afgøres."""
    try:
        _, soup = fx.get(tilmeld)
    except requests.RequestException:
        return None, []
    tekst = soup.get_text(" ", strip=True)
    felter = [re.sub(r"\s+", " ", l.get_text(" ", strip=True)) for l in soup.select("form label")]
    felter = [f for f in dict.fromkeys(felter) if f and len(f) < 60]
    if LUKKET_TILMELD.search(" ".join(a.get_text(" ", strip=True) for a in soup.select(".alert")) or tekst[:1500]):
        return False, []
    if soup.select_one("form input[name=email], form input[type=email]"):
        return True, felter
    return None, []


def hent(fx, url):
    _, soup = fx.get(url)
    firma, lister, adresser = udpak(soup)
    if not firma:
        raise ValueError("siden har ingen foreningsdata")
    beskrivelse = " ".join([firma.get("description_notags") or ""] +
                           [re.sub(r"<[^>]+>", " ", x.get("description") or "") for x in firma.get("information_details") or [] if isinstance(x, dict)])
    enheder = next((int(m.group(1)) for x in firma.get("details") or [] if isinstance(x, dict) and x.get("name") == "Antal enheder"
                    for m in [re.search(r"(\d+)", str(x.get("description")))] if m), None)
    detaljer = {x.get("name"): x.get("link") for x in firma.get("details") or [] if isinstance(x, dict)}
    tilmeld = firma.get("sign_up_url")
    sted = firma.get("address") or {}
    pris = (firma.get("stats") or {}).get("price") or {}
    tilmeld = tilmeld if str(tilmeld).startswith("https://app.waitly.dk/signup/") else None
    aaben, felter = (tjek_tilmelding(fx, tilmeld) if tilmeld and any(x["public_signup"] for x in lister) else (None, []))
    return {
        "tilmeld_aaben": aaben, "felter": felter,
        "url": url, "navn": firma["name"].strip(), "hjemmeside": detaljer.get("Hjemmeside"), "adresse": sted.get("input_address_text") or (adresser or [None])[0],
        "postnr": sted.get("zip"), "lat": sted.get("lat"), "lng": sted.get("lng"),
        "andel": firma.get("company_type") == "cooperative_association", "kunde": firma.get("type") == "customer",
        "tilmeld": tilmeld, "pris": pris, **{**fakta(beskrivelse), **({"enheder": enheder} if enheder else {})},
        "lister": [{"navn": x["name"], "aaben": bool(x["public_signup"]), "aktive": (x.get("signups") or {}).get("active"),
                    "antal": (x.get("signups") or {}).get("total")} for x in lister],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=10_000)
    ap.add_argument("--alle", action="store_true", help="hent alle igen")
    ap.add_argument("--tilmelding", action="store_true", help="tjek kun tilmeldingssiderne")
    args = ap.parse_args()
    fx, today = Fetcher(), date.today()
    if args.tilmelding:
        data = json.loads(OUT.read_text(encoding="utf-8"))
        todo = [w for w in data if w.get("tilmeld") and any(x["aaben"] for x in w["lister"])][:args.max]
        print(f"{len(todo)} tilmeldingssider tjekkes")
        for i, w in enumerate(todo, 1):
            w["tilmeld_aaben"], w["felter"] = tjek_tilmelding(fx, w["tilmeld"])
            if i % 50 == 0:
                OUT.write_text(json.dumps(data, ensure_ascii=False, indent=0), encoding="utf-8")
                print(f"  {i}/{len(todo)}", flush=True)
        OUT.write_text(json.dumps(data, ensure_ascii=False, indent=0), encoding="utf-8")
        print("Lukkede:", sum(w.get("tilmeld_aaben") is False for w in todo), "åbne:", sum(w.get("tilmeld_aaben") is True for w in todo))
        return
    if not fx.allowed("https://waitly.eu/da/foreninger/"):
        sys.exit("robots.txt tillader ikke længere siderne")
    r = session.get(SITEMAP, timeout=40)
    r.raise_for_status()
    urls = sorted({u for u in re.findall(r"<loc>(.*?)</loc>", r.text) if I_OMRAADET.search(u)})
    if len(urls) < 100:
        sys.exit(f"Kun {len(urls)} foreninger i oversigten - springer over, så gode data ikke slettes")
    old = {x["url"]: x for x in json.loads(OUT.read_text(encoding="utf-8"))} if OUT.exists() else {}
    gl = {u: old[u]["tjekket"] if u in old else "" for u in urls}
    todo = sorted((u for u in urls if args.alle or not gl[u] or (today - date.fromisoformat(gl[u])).days >= UGE), key=lambda u: gl[u])[:args.max]
    print(f"{len(urls)} foreninger i området, {len(todo)} hentes")

    def gem():
        OUT.write_text(json.dumps([old[u] for u in urls if u in old], ensure_ascii=False, indent=0), encoding="utf-8")

    fejl = 0
    for i, u in enumerate(todo, 1):
        try:
            old[u] = {**hent(fx, u), "tjekket": today.isoformat()}
        except (requests.RequestException, ValueError, AttributeError, KeyError, TypeError) as e:
            fejl += 1
            print(f"  fejl {u}: {e}", file=sys.stderr)
        if i % 50 == 0:
            gem()
            print(f"  {i}/{len(todo)}", flush=True)
    gem()
    aabne = sum(any(x["aaben"] for x in old[u]["lister"]) for u in urls if u in old)
    print(f"Færdig: {aabne} foreninger med åben venteliste, {fejl} fejl")


if __name__ == "__main__":
    main()
