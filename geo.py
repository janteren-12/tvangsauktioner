"""Placerer andelsboligforeningerne på et kort (data/foreninger_kort.json).

Position findes via OpenStreetMaps Nominatim (max ét kald i sekundet, alt gemmes i data/geo_cache.json,
så hver adresse kun slås op én gang - de daglige kørsler slår kun nye adresser op).
  1. foreningens egen CVR-adresse (vej + postnr.)
  2. har CVR kun administratorens adresse: en adresse i foreningens navn, fx 'A/B Vodroffsvej 19'
     (kun hvis Nominatim finder præcis ét sted på Sjælland/Lolland-Falster/Bornholm)
  3. ellers: adressen på foreningens egen hjemmeside (typisk i sidefoden), fx 'Pakhusstrædet 1, 4220 Korsør'
     (hjemmesiden hentes kun én gang; resultatet gemmes i cachen)
Foreninger uden brugbar adresse kommer ikke på kortet.

Kørsel:
    python geo.py              # slå nye adresser op og skriv kortdata
    python geo.py --max 200    # højst 200 nye opslag (fx i den daglige kørsel)
"""
import argparse
import collections
import json
import re
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

UA = "TvangsauktionerOverblik/0.1 (privat hobbyprojekt; kontakt: https://github.com/janteren-12/tvangsauktioner)"
URL = "https://nominatim.openstreetmap.org/search"
DELAY = 1.1
DATA = Path(__file__).parent / "data"
CACHE = DATA / "geo_cache.json"
OUT = DATA / "foreninger_kort.json"
VIEWBOX = "10.8,56.2,15.3,54.5"  # Sjælland, øerne og Bornholm

VEJ_I_NAVN = re.compile(
    r"(?:([A-ZÆØÅ][\wæøåéü.'-]*)\s+)?([A-ZÆØÅ](?:[\wæøåéü'-]*(?i:vej|vejen|gade|allé|alle|stræde|vænge|vænget|plads|boulevard|torv|"
    r"bakke|have|haven|park|parken|sti|stien|vang|gården|bro|kaj|toft|toften|engen|høj|holm|lund|dal|passage)|(?i:llé|lle|lads|orv|ade)))"
    r"\s+(\d{1,3}(?:\s?[A-Za-z](?![.\w]))?)\b", re.U)
# vejnavne der kun er endelsen (fx 'Pile Allé', 'Holcks Plads', 'Bagsværd Hovedgade') skal have ordet foran med
KORT = {"allé", "alle", "vej", "vejen", "gade", "plads", "boulevard", "torv", "stræde", "have", "haven", "park", "parken",
        "hovedgade", "landevej", "kongevej", "strandvej", "bakke", "passage", "kaj", "bro", "sti", "stien", "vænge", "vænget"}

session = requests.Session()
session.headers["User-Agent"] = UA
_last = [0.0]


def lookup(params):
    wait = DELAY - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    try:
        r = session.get(URL, params={**params, "countrycodes": "dk", "format": "jsonv2", "addressdetails": 1}, timeout=30)
        r.raise_for_status()
        return r.json()
    finally:
        _last[0] = time.time()


def geo_own(vej, postnr):
    """Egen adresse: vej + postnr. Kræver at postnummeret passer."""
    street = re.split(r",", vej)[0].strip()
    res = lookup({"street": street, "postalcode": postnr, "limit": 1})
    for h in res:
        if (h.get("address") or {}).get("postcode") in (postnr, None):
            return {"lat": round(float(h["lat"]), 5), "lng": round(float(h["lon"]), 5), "kilde": "cvr"}
    # vejen findes ikke i OSM: brug postnummerets midte, markeret som omtrentlig
    res = lookup({"postalcode": postnr, "limit": 1})
    if res:
        return {"lat": round(float(res[0]["lat"]), 5), "lng": round(float(res[0]["lon"]), 5), "kilde": "postnr"}
    return None


def geo_name(street):
    """Adresse fra navnet: kun hvis den giver ét entydigt sted i området."""
    res = lookup({"street": street, "viewbox": VIEWBOX, "bounded": 1, "limit": 5})
    steder = {((h.get("address") or {}).get("postcode") or h.get("display_name")) for h in res}
    if len(res) >= 1 and len(steder) == 1:
        h = res[0]
        return {"lat": round(float(h["lat"]), 5), "lng": round(float(h["lon"]), 5), "kilde": "navn",
                "postnr": (h.get("address") or {}).get("postcode", "")}
    return None


def name_street(navn):
    navn = re.sub(r"\b(?:A/B|AB|A\.B\.|ABF|E/F|Andelsboligforeningen|Andelsforeningen|Boligforeningen)\b", " ", navn)
    m = VEJ_I_NAVN.search(navn)
    if not m:
        return None
    vej = m.group(2)
    if m.group(1) and vej.lower() in KORT and m.group(1).lower() not in vej.lower():
        vej = f"{m.group(1)} {vej}"
    return f"{vej} {m.group(3).replace(' ', '')}"


# '... Pakhusstrædet 1, 4220 Korsør' / 'Bakkegårdsparken 11, Slagslunde, 3660 Stenløse' (postnr. 1000-4999: Sjælland, øerne, Bornholm)
SITE_ADR = re.compile(r"(?:(\S+)\s)?([A-ZÆØÅ][\wæøåé'-]{3,})\s(\d{1,3}[A-Za-z]?)(?:\s?-\s?\d{1,3}[A-Za-z]?)?"
                      r"(?:,?\s(?:st\.?|\d\.?\s?(?:sal|th|tv|mf)?\.?))?(?:,\s?[A-ZÆØÅ][a-zæøå]+)?,?\s+(?:DK-)?([1-4]\d{3})\s+[A-ZÆØÅ][a-zæøå]+")
SKIP_ADR = re.compile(r"administrat|advokat|revision|revisor|\ba/s\b|\baps\b|\bi/s\b|deas|newsec|cobblestone|boligexperten|qvortrup|"
                      r"vicevært|mægler|ejendomsservice", re.I)
FORAN = {"gl.", "gammel", "gamle", "lille", "store", "nørre", "søndre", "øster", "vester", "ny", "nye", "sankt", "skt.", "h.c.", "c.f.", "kong", "dronning", "prins", "prinsesse"}
IKKE_VEJ = {"etage", "postboks", "box", "tlf", "telefon", "mobil", "cvr", "reg", "konto", "side", "andel", "lejlighed", "nr"}


def site_address(url):
    """Foreningens adresse fra hjemmesiden. Springer adresser over, der står ved administrator/advokat o.l."""
    try:
        r = session.get(url, timeout=20)
        r.raise_for_status()
    except requests.RequestException:
        return None
    soup = BeautifulSoup(r.content, "html.parser")
    for t in soup.select("script, style, noscript"):
        t.decompose()
    text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
    for m in SITE_ADR.finditer(text):
        forrige, vej = m.group(1) or "", m.group(2)
        if vej.lower() in IKKE_VEJ or SKIP_ADR.search(text[max(0, m.start() - 80):m.start()]) \
                or re.search(r"administreret\s+af|velabo", text[m.end():m.end() + 120], re.I):  # platformens sidefod
            continue
        veje = [f"{vej} {m.group(3)}"]
        if forrige[:1].isupper() and forrige.lower() not in IKKE_VEJ:
            veje.insert(0, f"{forrige} {vej} {m.group(3)}")  # 'Ishøj Østergade 30', 'Pile Allé 27'
        return {"veje": veje, "postnr": m.group(4)}
    # ingen postnr.: en adresse med etage, fx i et salgsopslag ('Nikolajgade 17, 1. tv.')
    m = re.search(r"\b([A-ZÆØÅ][\wæøåé'-]{3,}(?:vej|vejen|gade|allé|alle|stræde|vænge|vænget|plads|boulevard|torv|parken|have|haven|bakke))"
                  r"\s(\d{1,3}[A-Za-z]?),?\s(?:st\.|\d\.)", text)
    if m:
        return {"veje": [f"{m.group(1)} {m.group(2)}"], "postnr": None}
    return None


def geo_site(urls):
    """Første af foreningens sider (forside, salgsside), hvor en adresse kan placeres sikkert."""
    for url in urls:
        adr = site_address(url)
        if not adr:
            continue
        for vej in adr["veje"]:
            g = geo_own(vej, adr["postnr"]) if adr["postnr"] else geo_name(vej)
            if g and g["kilde"] in ("cvr", "navn"):
                return {**g, "kilde": "site", "adresse": f"{vej}, {adr['postnr'] or g.get('postnr', '')}".strip(", ")}
    return None


ADM = re.compile(r"administrat|advoka|advodan|revis|by\s*(?:&|og)\s*bolig|ejendom|bolig(?:kontor|service)|\ba/s\b|\baps\b|\bi/s\b|"
                 r"deas|newsec|cobblestone|boligexperten|qvortrup|\bcej\b", re.I)


SIDEFOD = set()
DELTE = set()  # adresser, som mange foreninger er registreret på: en administrators (sættes i main)


def adr_nøgle(f):
    return re.sub(r"\W", "", f"{(f.get('vej') or '').split(',')[0]}{f.get('postnr')}".lower())


def egen_adresse(f):
    """Er CVR-adressen foreningens egen? Ikke hvis det er administratorens adresse eller hans sagsnummer
    ('7-155', 'matr. 4022, C/O Vest Administrationen A/S')."""
    vej = f.get("vej") or ""
    if f.get("adm_adresse") or not vej or not f.get("postnr") or adr_nøgle(f) in DELTE:
        return False
    gade, *co = re.split(r"\bc/o\b", vej, flags=re.I)
    if co and ADM.search(" ".join(co)):
        return False
    return bool(re.search(r"[A-Za-zÆØÅæøåéü]{3,}\D*\s\d", gade)) and not re.match(r"\s*matr", gade, re.I) and not ADM.search(gade)


def landsdel(postnr):
    p = int(postnr) if str(postnr or "").isdigit() else 0
    return ("København og omegn" if 1000 <= p < 3000 else "Nordsjælland" if 3000 <= p < 3700 else
            "Bornholm" if 3700 <= p < 4000 else "Sjælland og øerne" if 4000 <= p < 5000 else None)


def ret_sted(foreninger, punkter, byer):
    """Salgssiderne har fået by/postnr. fra CVR. Er det administratorens, bruges foreningens rigtige sted - eller intet."""
    p = DATA / "andelsboliger.json"
    if not p.exists():
        return
    adm = {f["cvr"] for f in foreninger if f.get("cvr") and not egen_adresse(f)}
    sted = {x["cvr"]: (re.findall(r"\b[1-4]\d{3}\b(?=\D*$)", x["adresse"]) or [""])[0] for x in punkter if x["cvr"] in adm}
    salg = json.loads(p.read_text(encoding="utf-8"))
    for a in salg:
        if a.get("cvr") in adm:
            nr = sted.get(a["cvr"], "")
            a["postnr"], a["by"], a["landsdel"] = nr, byer.get(nr, ""), landsdel(nr)
    p.write_text(json.dumps(salg, ensure_ascii=False, indent=0), encoding="utf-8")


def status_map():
    """cvr/forening -> bedste salgsstatus fra andelsboliger.json."""
    p = DATA / "andelsboliger.json"
    out = {}
    if not p.exists():
        return out
    rang = {"til salg": 3, "uklar": 2, "ingen": 1}
    for a in json.loads(p.read_text(encoding="utf-8")):
        if not a.get("paa_sitet") or not (a.get("cvr") or a.get("site")):
            continue
        k = a.get("cvr") or a["site"]
        prev = out.get(k)
        if not prev or rang.get(a["status"], 0) > rang.get(prev["status"], 0):
            out[k] = {"status": a["status"], "url": a["url"], "pris": a.get("pris"), "areal": a.get("areal")}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=10_000, help="højst så mange nye opslag")
    args = ap.parse_args()
    foreninger = [f for f in json.loads((DATA / "foreninger.json").read_text(encoding="utf-8")) if f.get("i_cvr", True)]
    ekstra = DATA / "ekstra_sider.json"  # foreninger uden entydigt CVR-nummer: placeres efter navn eller hjemmeside
    if ekstra.exists():
        foreninger += [{**e, "adm_adresse": True} for e in json.loads(ekstra.read_text(encoding="utf-8"))]
    taelling = collections.Counter(adr_nøgle(f) for f in foreninger if f.get("vej"))
    DELTE.update(k for k, n in taelling.items() if n >= 3)
    cache = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}
    # adresser, der står på mange foreningers hjemmesider: platformens eller administratorens (sidefod)
    paa_sider = collections.Counter(re.sub(r"\W", "", v["adresse"].lower()) for k, v in cache.items() if k.startswith("site|") and v)
    SIDEFOD.update(k for k, n in paa_sider.items() if n >= 2)
    salg = status_map()
    calls = 0
    for i, f in enumerate(foreninger):
        if calls >= args.max:
            print(f"Stopper efter {calls} nye opslag - resten tages næste gang")
            break
        if egen_adresse(f):
            key = f"cvr|{f['vej']}|{f['postnr']}"
            if key not in cache:
                try:
                    cache[key] = geo_own(f["vej"], f["postnr"])
                except requests.RequestException as e:
                    print("  fejl", key, e)
                    continue
                calls += 1
        else:
            street = name_street(f["navn"])
            key = f"navn|{street}"
            if street and key not in cache:
                try:
                    cache[key] = geo_name(street)
                except requests.RequestException as e:
                    print("  fejl", key, e)
                    continue
                calls += 1
            if (not street or not cache.get(key)) and f.get("site"):
                skey = f"site|{f['site']}"
                if skey not in cache:
                    urls = [f["site"]] + [u for u in [salg.get(f.get("cvr") or f.get("site"), {}).get("url")] if u and u != f["site"]]
                    try:
                        cache[skey] = geo_site(urls)
                    except requests.RequestException:
                        continue
                    calls += 1
        if calls and calls % 100 == 0:
            CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=0), encoding="utf-8")
            print(f"  {calls} opslag ({i + 1}/{len(foreninger)} foreninger)", flush=True)
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=0), encoding="utf-8")

    # postnr. -> by, så alle adresser kan søges frem på bynavn
    tael = collections.defaultdict(collections.Counter)
    for f in foreninger:
        if f.get("postnr") and f.get("by"):
            tael[f["postnr"]][f["by"]] += 1
    byer = {str(nr): "København K" if nr < 1500 else "København V" if nr < 1800 else "Frederiksberg C" for nr in range(1000, 2000)}
    byer.update({nr: c.most_common(1)[0][0] for nr, c in tael.items()})

    punkter = []
    for f in foreninger:
        if egen_adresse(f):
            g, adr = cache.get(f"cvr|{f['vej']}|{f['postnr']}"), f"{f['vej']}, {f['postnr']} {f.get('by', '')}"
        else:
            street = name_street(f["navn"])
            g = cache.get(f"navn|{street}") if street else None
            adr = f"{street}, {g.get('postnr', '')}".strip(", ") if g else ""
            if not g and f.get("site"):
                g = cache.get(f"site|{f['site']}")
                adr = re.sub(r"^(\S+) \1\b", r"\1", g["adresse"]) if g else ""
                if g and re.sub(r"\W", "", g["adresse"].lower()) in SIDEFOD:
                    g = None
                gade = lambda x: re.sub(r"[\d\W]", "", re.split(r"\d", x or "")[0].lower())
                if g and f.get("vej") and gade(adr) == gade(f["vej"]) and f.get("postnr", "") in adr:
                    g = None  # hjemmesidens adresse er den samme som administratorens i CVR
        if not g or not (54.4 < g["lat"] < 56.3 and 10.7 < g["lng"] < 15.3):
            continue
        adr = re.sub(r"([1-4]\d{3})$", lambda m: f"{m.group(1)} {byer.get(m.group(1), '')}".strip(), adr)
        s = salg.get(f.get("cvr") or f.get("site")) or {}
        punkter.append({
            "navn": f["navn"], "cvr": f.get("cvr"), "adresse": adr, "lat": g["lat"], "lng": g["lng"],
            "ca": g["kilde"] == "postnr", "site": f.get("site"),
            "status": s.get("status") or ("hjemmeside" if f.get("site") else ""),
            "url": s.get("url"), "pris": s.get("pris"), "areal": s.get("areal"),
        })
    # samme adresse for mange foreninger = administratorens (fra hjemmesidens sidefod): ikke foreningens placering
    deles = collections.Counter(re.sub(r"\W", "", x["adresse"].lower()) for x in punkter)
    punkter = [x for x in punkter if deles[re.sub(r"\W", "", x["adresse"].lower())] < 3]
    nøgle = lambda adr: re.sub(r"\W", "", re.sub(r"^(.*?,\s*[1-9]\d{3}).*$", r"\1", adr).lower())
    punkter = [x for x in punkter if nøgle(x["adresse"]) not in DELTE]  # en kendt administrators adresse
    ret_sted(foreninger, punkter, byer)
    OUT.write_text(json.dumps(punkter, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Færdig: {len(punkter)} af {len(foreninger)} foreninger på kortet ({calls} nye opslag)")


if __name__ == "__main__":
    main()
