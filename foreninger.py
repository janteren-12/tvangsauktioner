"""Finder andelsboligforeningernes egne hjemmesider.

Kilde: CVR-udtræk (branche 682020 'Udlejning af private andelsboliger', aktive) fra datacvr.virk.dk,
gemt som XLSX i data/cvr/ (holdes uden for git, fordi de indeholder private e-mails).
For hver forening prøver vi:
  1. foreningens e-mail-domæne, hvis det ikke er en administrator eller en gratis mailudbyder
  2. gættede domæner ud fra navnet: ab-<navn>.dk, ab<navn>.dk, abf<navn>.dk, <navn>.dk ...
Et domæne godkendes kun, hvis forsiden nævner 'andel' og foreningens navn eller adresse.
Resultatet gemmes i data/foreninger.json (kun offentlige oplysninger: navn, CVR, adresse, hjemmeside).

Kørsel:
    python foreninger.py              # find hjemmesider for nye foreninger (og prøv igen efter RETRY_DAYS)
    python foreninger.py --limit 200  # test på 200 foreninger
"""
import argparse
import collections
import json
import re
import socket
import sys
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from urllib.parse import urlparse
from pathlib import Path

import requests
from bs4 import BeautifulSoup

UA = "TvangsauktionerOverblik/0.1 (privat hobbyprojekt; kontakt: https://github.com/janteren-12/tvangsauktioner)"
DATA = Path(__file__).parent / "data"
CVR_DIR = DATA / "cvr"
OUT = DATA / "foreninger.json"
RETRY_DAYS = 60  # foreninger uden fundet hjemmeside prøves igen efter så mange dage
PROBO_PER_RUN = 300  # ProBo (EG) er én server: gæt højst så mange foreninger pr. kørsel, langsomt
PROBO_DELAY = 1.5
FORMER = {"Forening", "Andelsselskab (-forening)", "Andelsselskab med begrænset ansvar", "Forening med begrænset ansvar"}
FREEMAIL = re.compile(r"^(gmail|googlemail|hotmail|outlook|live|msn|yahoo|icloud|me|mail|email|jubii|webspeed|stofanet|"
                      r"tdcadsl|get2net|youmail|privat|ofir|pc|city|forum|gmx|protonmail|proton|sol|fiberpost|post\.tele|"
                      r"mail\.tele|tele|godmail|worldonline|.*cybercity|.*\.mail)\.", re.I)
# ord der ikke siger noget om netop denne forening
STOP = {"a", "b", "ab", "af", "andelsboligforeningen", "andelsboligforening", "andelsbolig", "foreningen", "forening",
        "andelshaveforeningen", "andelsselskabet", "andelsforeningen", "afd", "afdeling", "nr", "og", "i", "the", "etape",
        "boligforeningen", "andelsboligforeningnen", "andelsboligforeninngen", "c", "o", "st", "th", "tv", "mf"}

session = requests.Session()
session.headers["User-Agent"] = UA


def ascii_variants(s):
    """'Ørnevej' -> {'oernevej', 'ornevej'} (æøå kan stå på to måder i domæner)."""
    s = s.lower()
    a = s.replace("æ", "ae").replace("ø", "oe").replace("å", "aa")
    b = s.replace("æ", "ae").replace("ø", "o").replace("å", "a")
    out = set()
    for v in (a, b):
        v = unicodedata.normalize("NFKD", v).encode("ascii", "ignore").decode()
        out.add(v)
    return out


def words(name):
    name = re.sub(r"\b(a/b|a\.b\.|abf|a\s*/\s*b)\b", " ", name, flags=re.I)
    return [w for w in re.findall(r"[a-zæøåéü0-9]+", name.lower()) if w not in STOP]


def core_slugs(name):
    """Navnets kerne som domænedele, fx 'A/B Falkoner Allé 60-62' -> falkoneralle60-62, falkoner-alle-60-62."""
    w = words(name)
    if not w:
        return set()
    raw = " ".join(w)
    raw = re.sub(r"(\d+)\s+(\d+)", r"\1-\2", raw)  # '60 62' -> '60-62'
    out = set()
    for v in ascii_variants(raw):
        out.add(v.replace(" ", ""))
        out.add(v.replace(" ", "-"))
    return {s for s in out if 3 <= len(s) <= 50}


def candidates(name, email):
    doms = []
    if email and "@" in email:
        d = email.split("@")[-1].lower().strip()
        if not FREEMAIL.match(d):
            doms.append(d)
    for c in sorted(core_slugs(name)):
        for p in ("ab-", "ab", "abf-", "abf", "andelsboligforeningen-", ""):
            if p == "" and (len(c) < 8 or not re.search(r"\d|-", c)):
                continue  # rene ord som 'solgaarden.dk' tilhører næsten altid nogen andre
            doms.append(f"{p}{c}.dk")
    return list(dict.fromkeys(doms))


def resolves(domain):
    try:
        socket.getaddrinfo(domain, 443)
        return True
    except (socket.gaierror, UnicodeError, OSError):
        return False


def homepage(domain):
    for url in (f"https://{domain}/", f"https://www.{domain}/", f"http://{domain}/"):
        try:
            r = session.get(url, timeout=15, allow_redirects=True)
            if r.status_code == 200 and "html" in r.headers.get("content-type", ""):
                return r.url, r.text
        except requests.RequestException:
            continue
    return None, None


def matches(html, f):
    """Siden skal handle om andelsbolig og nævne foreningens navn (et kendetegnende ord) eller vejnavn."""
    soup = BeautifulSoup(html, "html.parser")
    for t in soup.select("script, style"):
        t.decompose()
    text = " ".join(ascii_variants(soup.get_text(" ", strip=True)[:20000]))
    if "andel" not in text:
        return False
    keys = [w for w in words(f["navn"]) if len(w) >= 4 and not w.isdigit()]
    street = re.match(r"([^\d,]+)", f.get("vej") or "")
    if street:
        keys.append(street.group(1).strip().lower())
    return any(any(v in text for v in ascii_variants(k)) for k in keys if k)


def find_site(f):
    for d in candidates(f["navn"], f.get("email")):
        if not resolves(d):
            continue
        url, html = homepage(d)
        if html and matches(html, f):
            return url
    return None


_probo_last = [0.0]


def probo_site(f):
    """Mange administratorer giver foreningen en side på <navn>.probo.dk. Ukendte navne giver fejl 500.
    Siden godkendes, hvis titlen eller indholdet nævner foreningens navn."""
    slugs = sorted({s for s in core_slugs(f["navn"]) if "-" not in s} | {"ab" + s for s in core_slugs(f["navn"]) if "-" not in s})
    for s in slugs[:3]:
        wait = PROBO_DELAY - (time.time() - _probo_last[0])
        if wait > 0:
            time.sleep(wait)
        try:
            r = session.get(f"https://{s}.probo.dk/", timeout=15, allow_redirects=False)
        except requests.RequestException:
            continue
        finally:
            _probo_last[0] = time.time()
        if r.status_code == 200 and matches(r.text, f):
            return f"https://{s}.probo.dk/"
    return None


def dedupe(old):
    """Samme hjemmeside fundet for flere foreninger med samme navn (fx 'Søparken'): behold kun de foreninger,
    hvis postnr. eller vejnavn står på siden. Står ingen af dem der, er siden ikke tildelt nogen."""
    by_site = collections.defaultdict(list)
    for f in old.values():
        if f.get("site"):
            by_site[f["site"].rstrip("/")].append(f)
    for site, fs in by_site.items():
        if len(fs) < 2:
            continue
        _, html = homepage(urlparse(site).netloc.removeprefix("www.")) if not urlparse(site).path.strip("/") else (None, None)
        if html is None:
            try:
                html = session.get(site, timeout=15).text
            except requests.RequestException:
                html = ""
        text = " ".join(ascii_variants(BeautifulSoup(html, "html.parser").get_text(" ", strip=True)))
        for f in fs:
            street = re.match(r"([^\d,]+)", f.get("vej") or "")
            street = street.group(1).strip().lower() if street else ""
            ok = (f.get("postnr") and f["postnr"] in text) or (len(street) > 4 and any(v in text for v in ascii_variants(street)))
            if not ok:
                f["site"] = None
                f["dublet_af"] = site
        print(f"  {site}: {len(fs)} foreninger med samme navn -> {sum(1 for f in fs if f.get('site'))} beholdt", flush=True)


def load_cvr():
    import openpyxl
    out = {}
    for x in sorted(CVR_DIR.glob("*.xlsx")):
        rows = list(openpyxl.load_workbook(x, read_only=True).active.iter_rows(values_only=True))
        head = rows[0]
        for r in rows[1:]:
            d = dict(zip(head, r))
            if d.get("Virksomhedsform") not in FORMER:
                continue
            adr = (d.get("Adresse") or "").split(" - ")
            vej = next((p for p in adr if not p.upper().startswith("C/O") and re.search(r"\d", p)), adr[0])
            out[str(d["CVR-nummer/REG-nummer"])] = {
                "cvr": str(d["CVR-nummer/REG-nummer"]), "navn": d["Navn"], "vej": vej.strip(),
                "postnr": str(d.get("Postnr.") or ""), "by": d.get("By") or "", "email": d.get("Email"),
            }
    # e-mail-domæner der går igen hos mange foreninger er administratorer, ikke foreningens egen side
    n = collections.Counter((f["email"] or "").split("@")[-1].lower() for f in out.values() if f["email"])
    for f in out.values():
        if f["email"] and n[f["email"].split("@")[-1].lower()] > 2:
            f["email"] = None
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int)
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--probo", type=int, default=PROBO_PER_RUN, help="antal foreninger at gætte på ProBo")
    args = ap.parse_args()
    old = {f["cvr"]: f for f in json.loads(OUT.read_text(encoding="utf-8"))} if OUT.exists() else {}
    cvr = load_cvr()
    if not cvr:
        # fx på GitHub, hvor CVR-filerne ikke ligger: brug foreningerne fra sidste udtræk
        cvr = {c: {k: f[k] for k in ("cvr", "navn", "vej", "postnr", "by")} | {"email": None}
               for c, f in old.items() if f.get("i_cvr", True)}
    if not cvr:
        sys.exit(f"Ingen CVR-filer i {CVR_DIR} og ingen {OUT}")
    today = date.today().isoformat()

    def due(c):
        o = old.get(c)
        return not o or (not o.get("site") and not o.get("dublet_af") and (date.fromisoformat(today) - date.fromisoformat(o["tjekket"])).days >= RETRY_DAYS)

    todo = [c for c in cvr if due(c)][:args.limit]
    print(f"{len(cvr)} foreninger i CVR-udtræk, {len(todo)} skal undersøges")
    t0 = time.time()
    done = 0

    def work(c):
        f = cvr[c]
        try:
            site = find_site(f)
        except Exception as e:  # én forening må ikke vælte kørslen
            print(f"  fejl {f['navn']}: {e}", file=sys.stderr)
            site = None
        return c, site

    with ThreadPoolExecutor(args.workers) as ex:
        for c, site in ex.map(work, todo):
            f = {k: v for k, v in cvr[c].items() if k != "email"}
            old[c] = {**old.get(c, {}), **f, "site": site, "tjekket": today}
            done += 1
            if site:
                print(f"  {f['navn']}: {site}", flush=True)
            if done % 200 == 0:
                print(f"  ... {done}/{len(todo)} ({time.time() - t0:.0f}s)", flush=True)
    # langsom kø: ProBo-gæt for foreninger uden fundet hjemmeside (fordeles over mange dage)
    probo = [c for c in cvr if c in old and not old[c].get("site") and not old[c].get("probo_tjekket")][:args.probo]
    if probo:
        print(f"ProBo: undersøger {len(probo)} foreninger ...", flush=True)
    for c in probo:
        site = probo_site(cvr[c])
        old[c]["probo_tjekket"] = today
        if site:
            old[c]["site"] = site
            print(f"  {cvr[c]['navn']}: {site}", flush=True)
    dedupe(old)
    for c in list(old):
        old[c]["i_cvr"] = c in cvr
    res = sorted(old.values(), key=lambda f: f["navn"].lower())
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=0), encoding="utf-8")
    print(f"Færdig: {sum(1 for f in res if f.get('site'))} af {len(res)} foreninger har en fundet hjemmeside")


if __name__ == "__main__":
    main()
