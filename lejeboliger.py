"""Almene lejeboliger i København og Storkøbenhavn fra DanmarkBolig.dk.

DanmarkBolig.dk drives af Landsbyggefonden (udviklet med Indenrigs- og Boligministeriet, BL og KL) og bygger på det
offentlige Huslejeregister. robots.txt tillader alt. Vi henter langsomt (ét kald hvert 2. sekund) og linker altid
videre til DanmarkBolig og til udlejerens egen opskrivning.

To trin:
  1. Listen: alle lejlighedstyper i postnr. 1000-2999 (ca. 70 kald). Husleje, m², værelser, antal, ledige, placering.
  2. Detaljer: én detaljeside pr. afdeling (samme vej og postnr.) giver udlejer, indskud, forbrug og opskrivningslink.
     Afdelinger uden detaljer eller med detaljer ældre end 30 dage hentes, højst --detaljer pr. kørsel.

Kørsel:
    python lejeboliger.py                  # listen + op til 400 detaljesider
    python lejeboliger.py --detaljer 3000  # flere detaljesider (første gang)
"""
import argparse
import html
import json
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path

import requests

BASE = "https://danmarkbolig.dk"
DATA = Path(__file__).parent / "data"
RAA = DATA / "lejeboliger_raa.json"   # alle lejlighedstyper fra listen (til --byg)
OUT = DATA / "lejeboliger.json"       # kompakt udgave til siden
DETALJER = DATA / "lejeboliger_detaljer.json"
UA = "TvangsauktionerOverblik/0.1 (privat hobbyprojekt; kontakt: https://github.com/janteren-12/tvangsauktioner)"
PAUSE = 2.0
FORNY = 30  # dage


class Klient:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = UA
        self.sidst = 0.0
        self.token = None

    def _vent(self):
        d = PAUSE - (time.time() - self.sidst)
        if d > 0:
            time.sleep(d)
        self.sidst = time.time()

    def get(self, sti):
        self._vent()
        r = self.s.get(BASE + sti, timeout=60)
        r.raise_for_status()
        return r.text

    def soeg(self, side, pr_side=500):
        if not self.token:  # samme formular-nøgle, som browseren får, når man åbner forsiden
            self.token = re.search(r'name="RequestVerificationToken" value="([^"]+)"', self.get("/da/")).group(1)
        krit = {"currentPage": side, "resultSet": 0, "resultsPerPage": pr_side, "selectedSortMethod": 0, "paging": True,
                "zipCityQuery": "", "zipCodes": [], "kommuner": [], "zipCodeRanges": ["1000-2999"], "selectedRegion": None,
                "boligOrganisationIds": [], "displayValue": "", "facets": [], "roomMin": None, "roomMax": None, "roomIsDirty": False,
                "sizeMin": None, "sizeMax": None, "sizeIsDirty": False, "rentMin": None, "rentMax": None, "rentIsDirty": False,
                "loadPreviousPages": False, "boligTypeTags": [], "boligTypeTagsPhrases": []}
        self._vent()
        r = self.s.post(BASE + "/api/search?loadPreviousPages=false", json=krit,
                        headers={"RequestVerificationToken": self.token}, timeout=90)
        r.raise_for_status()
        return r.json()


def kr(t):
    tal = [int(x.replace(".", "")) for x in re.findall(r"\d{1,3}(?:\.\d{3})*", t or "")]
    return (min(tal), max(tal)) if tal else (None, None)


TYPE = {"ungdomsbolig": "ungdom", "ældrebolig": "aeldre", "familiebolig": "familie", "seniorbolig": "senior"}


def fra_liste(it):
    lo, hi = kr(it.get("priceFormatted"))
    bt = (it.get("boligTypeString") or "").lower()
    return {
        "id": it["checksum"], "vej": (it.get("title") or "").strip(), "postnr": str(it.get("zipCode") or ""), "by": it.get("city") or "",
        "vaerelser": it.get("rooms"), "m2": it.get("sizeM2"), "leje_min": lo, "leje_max": hi,
        "type": next((v for k, v in TYPE.items() if k[:-1] in bt), "andet"), "antal": it.get("antalBoliger"),
        "ledige": it.get("antalLedigeBoligerTotal") or 0, "status": it.get("statusText"),
        "lukket": bool(it.get("lukketForOpskrivning")), "lat": it.get("breddegrad"), "lng": it.get("laengdegrad"),
        "url": BASE + "/da/" + it["url"].split("?")[0],
    }


def tekst(h):
    h = re.sub(r"<script.*?</script>|<style.*?</style>", " ", h, flags=re.S)
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h)))


def felt(t, navn, til):
    m = re.search(re.escape(navn) + r"\s+(.+?)\s+(?:" + til + ")", t)
    return m.group(1).strip() if m else None


def detaljer(k, b):
    t = tekst(k.get(b["url"].replace(BASE, "")))
    op = json.loads(k.get("/api/lejlighedtype/OpskrivningContent/" + b["id"]))
    org = t[t.find("Boligorganisationen Udlejer"):]
    ud = {
        "udlejer": felt(t, "Udlejer", "Ejer|Husdyr|Boliger af"),
        "indskud": kr(felt(t, "Indskud", "Forbrugsafgifter|Depositum|Boligstøtte"))[0],
        "forbrug": kr(felt(t, "Forbrugsafgifter pr. måned", "Depositum|Boligstøtte"))[0],
        "adresse": felt(t, "Beliggenhed", "Udlejer"), "aar": (re.search(r"Opførelsesår (\d{4})", t) or [None, None])[1],
        "afdeling": felt(t, "Om afdelingen", "Etageejendom|Afdelingen består|Tæt|Rækkehuse|[A-ZÆØÅ][a-zæøå]+ i \\d"),
        "website": (re.search(r"Website (https?://\S+)", org) or [None, None])[1],
        "opskriv": op.get("entryPointUrl") if (op.get("entryPointUrl") or "").startswith("http") else None,
        "opskriv_via": {0: "web", 1: "mail", 2: "telefon"}.get(op.get("opskrivningEntryPoint"), "andet"),
        "tjekket": date.today().isoformat(),
    }
    if ud["afdeling"] and len(ud["afdeling"]) > 70:  # beskrivelse, ikke navn
        ud["afdeling"] = None
    return ud


def afdeling(b):
    return f'{b["vej"].lower()}|{b["postnr"]}'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--detaljer", type=int, default=400)
    ap.add_argument("--byg", action="store_true", help="hent intet, byg kun siden igen")
    args = ap.parse_args()
    if args.byg:
        return byg()
    k = Klient()

    boliger, side, sider = [], 1, 1
    while side <= sider:
        d = k.soeg(side)
        sider = d["totalPages"]
        boliger += [fra_liste(it) for it in d["items"]]
        print(f"  side {side}/{sider}: {len(boliger)} typer", flush=True)
        side += 1
    if len(boliger) < 2000:
        sys.exit(f"Kun {len(boliger)} lejlighedstyper - springer over, så gode data ikke slettes")

    det = json.loads(DETALJER.read_text(encoding="utf-8")) if DETALJER.exists() else {}
    grupper = {}
    for b in boliger:
        grupper.setdefault(afdeling(b), b)
    idag = date.today()
    gamle = lambda a: a not in det or (idag - date.fromisoformat(det[a]["tjekket"])).days >= FORNY
    # ledige først, så de vigtigste får udlejer og link hurtigst
    todo = sorted((a for a in grupper if gamle(a)), key=lambda a: (-grupper[a]["ledige"], det.get(a, {}).get("tjekket", "")))[:args.detaljer]
    print(f"{len(grupper)} afdelinger, {len(todo)} detaljesider hentes")
    for i, a in enumerate(todo, 1):
        try:
            det[a] = detaljer(k, grupper[a])
        except (requests.RequestException, AttributeError, ValueError) as e:
            print(f"  fejl {grupper[a]['url']}: {e}", file=sys.stderr)
        if i % 100 == 0:
            DETALJER.write_text(json.dumps(det, ensure_ascii=False, indent=0), encoding="utf-8")
            print(f"  {i}/{len(todo)}", flush=True)
    det = {a: v for a, v in det.items() if a in grupper}
    DETALJER.write_text(json.dumps(det, ensure_ascii=False, indent=0), encoding="utf-8")

    RAA.write_text(json.dumps(boliger, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    byg(boliger, det)


TYPER = ["familie", "ungdom", "aeldre", "senior", "andet"]


def byg(boliger=None, det=None):
    """Kompakt fil til siden: afdelinger (med udlejer og link) + lejlighedstyper som korte rækker."""
    boliger = boliger if boliger is not None else json.loads(RAA.read_text(encoding="utf-8"))
    det = det if det is not None else (json.loads(DETALJER.read_text(encoding="utf-8")) if DETALJER.exists() else {})
    afd, idx, typer = [], {}, []
    for b in boliger:
        a = afdeling(b)
        if a not in idx:
            x = det.get(a) or {}
            idx[a] = len(afd)
            afd.append({"vej": b["vej"], "postnr": b["postnr"], "by": b["by"], "lat": b["lat"], "lng": b["lng"],
                        "udlejer": x.get("udlejer"), "afdeling": x.get("afdeling"), "adresse": x.get("adresse"),
                        "opskriv": x.get("opskriv"), "via": x.get("opskriv_via"), "web": x.get("website"),
                        "indskud": x.get("indskud"), "forbrug": x.get("forbrug"), "aar": x.get("aar")})
        # [afdeling, type, værelser, m², leje fra, leje til, antal, ledige, lukket for opskrivning, id]
        typer.append([idx[a], TYPER.index(b["type"]), b["vaerelser"], b["m2"], b["leje_min"], b["leje_max"],
                      b["antal"], b["ledige"], int(b["lukket"]), b["id"]])
    # én afdeling/lejlighedstype pr. linje, så git kun gemmer de linjer, der ændrer sig
    d = lambda x: json.dumps(x, ensure_ascii=False, separators=(",", ":"))
    OUT.write_text('{"opdateret":%s,"typer_navne":%s,\n"afdelinger":[\n%s\n],\n"typer":[\n%s\n]}\n' % (
        d(datetime.now().isoformat(timespec="minutes")), d(TYPER), ",\n".join(map(d, afd)), ",\n".join(map(d, typer))), encoding="utf-8")
    print(f"Færdig: {len(typer)} lejlighedstyper i {len(afd)} afdelinger, {sum(t[7] for t in typer)} ledige boliger, "
          f"{sum(1 for x in afd if x['udlejer'])} afdelinger med udlejer")


if __name__ == "__main__":
    main()
