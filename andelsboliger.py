"""Finder andelsboliger til salg direkte på andelsboligforeningernes egne hjemmesider.

Foreningerne og deres hjemmesider findes af foreninger.py (data/foreninger.json).
For hver hjemmeside:
  1. forsiden gennemses for links til salgssider ('til salg', 'ledige boliger', 'andele til salg' ...)
     (linkene huskes og findes igen hver RELINK_DAYS. dag)
  2. hver salgsside hentes og vurderes:
       'til salg'  - konkret bolig: pris i kr. og m²/værelser/etage, og ingen 'ingen ledige'-tekst
       'ingen'     - siden siger, at der ikke er noget til salg
       'uklar'     - salgsside uden tydelige oplysninger (fx en vejledning)
  3. ændres sidens tekst, markeres den som ændret (tit tegn på at en bolig er kommet til salg)
Kun fakta (pris, m², værelser) og links gemmes. Max ét kald hvert 2. sekund pr. server, robots.txt overholdes.

Kørsel:
    python andelsboliger.py               # alle foreninger med fundet hjemmeside
    python andelsboliger.py --limit 20    # test på 20 hjemmesider
"""
import argparse
import hashlib
import json
import re
import sys
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path
from urllib import robotparser
from urllib.parse import unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

UA = "TvangsauktionerOverblik/0.1 (privat hobbyprojekt; kontakt: https://github.com/janteren-12/tvangsauktioner)"
DELAY = 2.0
RELINK_DAYS = 7
MAX_PAGES = 8  # salgssider pr. forening
DATA = Path(__file__).parent / "data"
FORENINGER = DATA / "foreninger.json"
OUT = DATA / "andelsboliger.json"
CACHE = DATA / "andelsboliger_cache.json"

# administratorer der selv lister andelsboliger til salg for de foreninger, de administrerer
# rigtige andelsforeninger, hvis hjemmeside ikke kan kobles entydigt til ét CVR-nummer
EKSTRA_FIL = DATA / "ekstra_sider.json"
EKSTRA = [
    {"cvr": None, "navn": "Advice Administration (administrator)", "postnr": "", "by": "",
     "site": "https://www.advice-adm.dk/ledige-lejemaal/andelsboliger-til-salg.aspx", "direkte": True},
]

SALE_LINK = re.compile(
    r"til[\s_-]*salg|for-sale|ledige?[\s_-]*(bolig|lejlighed|andel)|(andel|bolig|lejlighed)(e|er)?[\s_-]*til[\s_-]*salg|"
    r"salg[\s_-]*af[\s_-]*(andel|bolig|lejlighed)|k[øo]b[\s_-]*af[\s_-]*andel|ledig[\s_-]*andel|s[æa]lges|"
    r"k[øo]b[\s_-]*(og|&|og-)?[\s_-]*salg|\bhandel\b|salgsopstilling|ledige[\s_-]*(andele|lejligheder)|venteliste", re.I)
TIL_SALG_LINK = re.compile(r"til[\s_-]*salg|ledige?[\s_-]*(andel|bolig|lejlighed)|s[æa]e?lges|salgsopstilling", re.I)
GAMMEL_DAGE = 180
NYT_DAGE = 60
SKIP_LINK = re.compile(r"\.(pdf|docx?|xlsx?|jpe?g|png|zip)$|login|logout|member|wp-admin|mailto:|tel:|vedt[æa]gt|"
                       r"probo\.dk/for-sale|[?&]id=(?:blog|sitemap)\b", re.I)  # ProBo's 'til salg' viser kun boligsiden.dk's mæglerannoncer
_BOLIG = r"(?:ledige\s+|aktuelle\s+)?(?:andelsboliger|andelslejligheder|boliger|andele|lejligheder|andel|lejlighed|bolig)\b"
NEG = re.compile(
    rf"\bingen\s+{_BOLIG}|"
    rf"(?:pt\.?|p\.t\.|i øjeblikket|lige nu|for tiden|aktuelt|for øjeblikket)\s+(?:er\s+der\s+)?\bingen\s+(?:{_BOLIG}|til\s+salg)|"
    r"\bingen\s+til\s+salg|\bintet\s+til\s+salg|\bingen\s+(?:pt\b|p\.t\.|for\s+tiden|i\s+øjeblikket)|ikke\s+(?:nogen|en|et)\s+(?:ledig\w*\s+)?(?:andel|bolig|lejlighed)\w*\s+til\s+salg|"
    rf"ikke\s+nogen\s+{_BOLIG}|ikke\s+orienteret\s+om\s+{_BOLIG}|"
    rf"der\s+er\s+(?:ikke|ingen)\s+(?:nogen\s+)?{_BOLIG}", re.I)
# tegn på et konkret opslag: adresse med etage, åbent hus med dato, eller salgsfelter fra en annonce/tabel
ADR = re.compile(r"\b[A-ZÆØÅ][\wæøåé.-]+(?:vej|gade|allé|alle|stræde|vænge|vænget|park|have|plads|boulevard|torv|bakke|parken)"
                 r"\s+\d+\s?[A-Za-z]?,?\s+(?:\d{1,2}\.?\s*(?:sal|th|tv|mf|t\.?h\.?|t\.?v\.?|\d)?|st\.?(?:\s*(?:th|tv|mf))?|stuen|kld\.?)", re.U)
DATO = r"(?:(?<!kl\.\s)(?<!kl\s)\b\d{1,2}\s?[./]\s?(?:0?[1-9]|1[0-2])\b(?![.:]?\d)|\d{1,2}\.\s*(?:jan|feb|mar|apr|maj|jun|jul|aug|sep|okt|nov|dec)\w*)"
AABENT = re.compile(rf"(?:åbent\s+hus|fremvis\w*)\W(?:[^.]|\.(?=\s?\d)){{0,60}}{DATO}", re.I)
FELT = re.compile(r"udbudspris|samlet\s+pris|salgspris|pris\s+i\s+alt|bolignr|andel\s+nr|andelsnr|overtagelse(?:sdato)?\s*:|"
                  r"overdragelse(?:sdato(?:en)?)?\s+(?:er\s+)?(?:pr\.|d\.|den)|til\s+salg\s+pr\.\s*\d|salgsopstilling", re.I)
# sætninger der siger at noget ER til salg (uden 'ingen' foran)
POS = re.compile(
    r"(?<!ingen )(?<!ikke )\b(?:følgende|ledig|ledige|en|et|1|to|tre|flere)\s+(?:andel|andele|lejlighed|lejligheder|bolig|boliger|"
    r"andelsbolig|andelsboliger)\s+(?:er\s+)?til\s+salg|"
    r"\b(?:andel|lejlighed|bolig|andelsbolig)\s+sælges|"
    r"er\s+der\s+(?:nu\s+)?(?:andele|lejligheder|boliger)\s+til\s+salg|"
    r"(?:har\s+vi|vi\s+har)\s+(?:nu\s+)?(?:en|et|\d)\s+(?:ledig\s+)?(?:andel|lejlighed|bolig)\w*\s+til\s+salg", re.I)
# tekst lige før et match, der viser at det er en vejledning eller et 'hvis/når' - ikke et konkret salg
BETINGET = re.compile(r"(?:når|skulle|prisniveau|priser\s+på|information\s+om|hver\s+gang|fx|så snart|hvis|såfremt|kommer|bliver|inden|før|eksempel|eksemplet|f\.eks\.?|fx|ifølge årsrapport|"
                      r"typisk|omegnen|omkring|cirka|ca\.|mellem|fra|op til|ligger på|"
                      r"årsrapport|regnskab|beregn\w*|andelskrone|pr\.?\s*m2|pr\.?\s*m²|x\s*\d+\s*kvm|maksimal\w*|max\.?)\W(?:[^.!?]|\.(?=\d)){0,90}$", re.I)
PRIS = re.compile(r"(?:(?:pris|andelsværdi|købesum|salgspris|kr\.?)\D{0,25}?(\d{1,3}(?:\.\d{3}){1,2}))|"
                  r"(?:(\d{1,3}(?:\.\d{3}){1,2})\s*(?:kr|,-|dkk))", re.I)
AREAL = re.compile(r"(\d{2,3})(?:[.,]\d)?\s*(?:m²|m2|kvm|kvadratmeter)\b", re.I)
VAER = re.compile(r"(\d)\s*(?:-\s*)?(?:værelse|vær\.|rum)", re.I)
YDELSE = re.compile(r"(?:boligafgift|boligydelse|månedlig ydelse|husleje|ydelse)\D{0,25}?(\d{1,2}\.\d{3}|\d{3,5})\s*(?:kr|,-)", re.I)

session = requests.Session()
session.headers["User-Agent"] = UA
_lock = threading.Lock()
_robots = {}


def landsdel(postnr):
    p = int(postnr) if str(postnr or "").isdigit() else 0
    if 1000 <= p < 3000:
        return "København og omegn"
    if 3000 <= p < 3700:
        return "Nordsjælland"
    if 3700 <= p < 4000:
        return "Bornholm"
    if 4000 <= p < 5000:
        return "Sjælland og øerne"
    return None


def group_key(url):
    """Sider på samme server (fx alle *.probo.dk) hentes af samme tråd, så serveren aldrig får mere end ét kald pr. 2 sek."""
    host = urlparse(url).netloc.lower().removeprefix("www.")
    return ".".join(host.split(".")[-2:])


class Fetcher:
    def __init__(self):
        self.last = 0.0

    def get(self, url):
        wait = DELAY - (time.time() - self.last)
        if wait > 0:
            time.sleep(wait)
        try:
            r = session.get(url, timeout=20)
        finally:
            self.last = time.time()
        r.raise_for_status()
        if "html" not in r.headers.get("content-type", "html"):
            raise requests.RequestException("ikke html")
        return r.url, BeautifulSoup(r.content, "html.parser")  # bytes: BeautifulSoup finder selv tegnsættet

    def allowed(self, url):
        host = urlparse(url).netloc
        with _lock:
            rp = _robots.get(host)
        if rp is None:
            rp = robotparser.RobotFileParser()
            try:
                r = session.get(f"{urlparse(url).scheme}://{host}/robots.txt", timeout=15)
                self.last = time.time()
                ok = r.status_code == 200 and "<html" not in r.text[:300].lower()
                rp.parse(r.text.splitlines() if ok else [])
            except requests.RequestException:
                rp.parse([])
            with _lock:
                _robots[host] = rp
        return rp.can_fetch(UA, url)


def main_text(soup):
    for t in soup.select("script, style, noscript"):
        t.decompose()
    full = re.sub(r"\s+", " ", (soup.body or soup).get_text(" ", strip=True))
    for t in soup.select("header, footer, nav, aside"):
        t.decompose()
    m = soup.find("main") or soup.find(id=re.compile("content|main", re.I)) or soup.find("article") or soup.body or soup
    text = re.sub(r"\s+", " ", m.get_text(" ", strip=True))
    return text if len(text) >= 80 else full  # nogle sider (fx ASP.NET) har alt indhold inde i <header>/<form>


def sale_links(soup, base):
    host = urlparse(base).netloc.lower().removeprefix("www.")
    out = []
    for a in soup.select("a[href]"):
        href = re.sub(r"(?<!:)//+", "/", urljoin(base, a["href"]).split("#")[0])
        u = urlparse(href)
        if u.scheme not in ("http", "https") or u.netloc.lower().removeprefix("www.") != host:
            continue
        if SKIP_LINK.search(href) or not SALE_LINK.search(a.get_text(" ", strip=True) + " " + u.path):
            continue
        if href.rstrip("/") not in [o.rstrip("/") for o in out]:
            out.append(href)
    # egentlige salgssider først, vejledninger og ventelister sidst - ellers kan de fortrænge opslagene
    out.sort(key=lambda h: 0 if TIL_SALG_LINK.search(unquote(h)) else 1 if not re.search(r"venteliste|procedure|vejledning", h, re.I) else 2)
    return out[:MAX_PAGES]


MAANED = {m: i for i, m in enumerate("jan feb mar apr maj jun jul aug sep okt nov dec".split(), 1)}
VEJLEDNING = re.compile(r"venteliste|procedure|vejledning|regler", re.I)


def opslagsdato(url, soup, text):
    """Hvornår er opslaget skrevet/rettet? Fra metadata, url'en (/2021/08/) eller datoen i toppen af et blogopslag."""
    meta = [m.get("content", "")[:10] for m in soup.select('meta[property="article:modified_time"], meta[property="article:published_time"]')]
    meta = [d for d in meta if re.fullmatch(r"\d{4}-\d\d-\d\d", d)]
    if meta:
        return date.fromisoformat(max(meta))
    try:
        m = re.search(r"/(20\d\d)/(\d\d)/", url)
        if m:
            return date(int(m.group(1)), int(m.group(2)), 28)
        if EET_OPSLAG.search(unquote(url)):
            m = re.search(r"\b(\d{1,2})\. (jan|feb|mar|apr|maj|jun|jul|aug|sep|okt|nov|dec)\w* (20\d\d)\b", text, re.I)
            if m:
                return date(int(m.group(3)), MAANED[m.group(2).lower()], int(m.group(1)))
    except ValueError:
        pass
    return None


# et blogopslag om én bolig: '/lejlighed-til-salg-37/' (ikke den faste side '/lejligheder-til-salg/')
EET_OPSLAG = re.compile(r"/(?:andel|bolig|lejlighed|andelsbolig|andelslejlighed)-til-salg[^/]*/?$", re.I)


def num(s):
    return int(s.replace(".", "")) if s else None


def analyse(text):
    """Vurder en salgsside. Returnerer status og de fakta der kan udtrækkes."""
    neg = bool(NEG.search(text))
    pris = None
    for m in PRIS.finditer(text):
        v = num(m.group(1) or m.group(2))
        before, after = text[max(0, m.start() - 120):m.start()], text[m.end():m.end() + 20]
        if re.match(r"\s*(?:,-|,00)?\s*(?:kr\.?|dkk)?\s*(?:til|og)\s+(?:kr\.?\s*)?\d", after, re.I):
            continue  # interval: 'kr. 1.858.000 til kr. 2.052.750' 
        if re.search(r"\d\s*(?:,-|,00)?\s*(?:kr\.?|dkk)?\s*til\s+(?:kr\.?\s*)?$", before, re.I):
            continue  # slutningen af et interval
        if re.search(r"niveau|\bca\.|\bfx\b|f\.\s?eks|cirka|omkring", m.group(0), re.I):
            continue  # 'prisniveau: ca. 450.000 kr', 'prisen fx 610.500 kr.'
        if BETINGET.search(before) or re.search(r"\d\s*[–-]\s*$", before) or re.match(r"\s*[–-]\s*\d", after) \
                or re.search(r"\d\s*[x×*+=]\s*[\d.]*\s*$|=\s*$", before[-40:]):
            continue  # regneeksempel, interval eller tal fra årsrapporten
        if v and 100_000 <= v <= 15_000_000:
            pris = v
            break
    areal = next((int(m.group(1)) for m in AREAL.finditer(text) if 20 <= int(m.group(1)) <= 300), None)
    vaer = next((int(m.group(1)) for m in VAER.finditer(text) if 1 <= int(m.group(1)) <= 8), None)
    yd = YDELSE.search(text)
    typer = {m.group(1) for m in re.finditer(r"(\d)\s*-?\s*værelses", text, re.I)}
    beloeb = set(re.findall(r"(?<![\d.])\d{1,2}(?:\.\d{3}){1,2}(?![\d.]\d)", text))
    skaeve = [b for b in beloeb if int(b.replace(".", "")) >= 100_000 and int(b.replace(".", "")) % 100]
    # flere lejlighedstyper med runde (beregnede) priser = prisliste; skæve beløb (fx 428.213 kr.) = konkrete boliger
    prisliste = len(typer) >= 2 and len(beloeb) >= 2 and len(skaeve) < 2
    konkret = pris is not None and not prisliste and (areal or vaer or re.search(r"\b\d\.\s*(sal|th|tv|mf)\b|stuen", text, re.I))
    pos = any(not BETINGET.search(text[max(0, m.start() - 80):m.start()])
              and not re.search(r"\b(?:om|uanset|at|hvordan|man|du)\s+(?:\w+\s+){0,2}$", text[max(0, m.start() - 35):m.start()], re.I)
              for m in POS.finditer(text))
    if pris is None and FELT.search(text):  # salgstabel: 'Udbudspris' o.l. - tag første rimelige beløb efter feltet
        rest = text[FELT.search(text).start():]
        for m in re.finditer(r"(?<![\d.])(\d{1,2}\.\d{3}\.\d{3}|\d{3}\.\d{3})(?![\d.]\d)", rest):
            before = rest[max(0, m.start() - 200):m.start()]
            if re.search(r"eksempel|f\.\s?eks|\bfx\b|årsrapport", before, re.I) or re.search(r"[x×*=+]\s*[\d.\s]*$", before[-40:]):
                continue  # regneeksempel
            v = num(m.group(1))
            if v and 100_000 <= v <= 15_000_000:
                pris = v
                break
    adr = any(not re.search(r"formand|kontakt|bestyrelse|administrat|kasserer|næstformand|e-?mail|tlf", text[max(0, m.start() - 80):m.start()], re.I)
              for m in ADR.finditer(text))
    opslag = (adr and pris is not None) or bool(AABENT.search(text) and (pris or areal)) \
        or bool(FELT.search(text) and pris is not None and (areal or vaer))
    if opslag:  # et konkret opslag vejer tungere end fx 'ingen ledige erhvervslejemål' et andet sted på siden
        status = "til salg"
    elif (konkret or pos) and not neg:
        status = "til salg"
    elif neg and not konkret and not pos:
        status = "ingen"
    else:
        status = "uklar"
    return {"status": status, "opslag": opslag, "pris": pris, "areal": areal, "vaerelser": vaer, "ydelse": num(yd.group(1)) if yd else None}


def check_forening(f, cache, today):
    """Returnerer {url: post} for foreningens salgssider."""
    fx = Fetcher()
    site = f["site"]
    c = cache.get(site) or {}
    out = {}
    home = None  # forsiden: bruges kun hvis den selv rummer et konkret opslag (nogle små foreninger har det dér)
    if f.get("direkte"):
        pages = [site]
    elif c.get("links") is not None and (date.fromisoformat(today) - date.fromisoformat(c["fundet"])).days < RELINK_DAYS:
        pages = c["links"]
    else:
        if not fx.allowed(site):
            return out, True
        try:
            base, soup = fx.get(site)
        except requests.RequestException:
            return out, False
        pages = sale_links(soup, base)
        cache[site] = {"links": pages, "fundet": today}
        home = (base, soup)
    if not f.get("direkte") and site.rstrip("/") not in [x.rstrip("/") for x in pages]:
        pages = pages + [None]  # None = forsiden
    pages = list(pages)
    for p in pages:  # listen kan vokse undervejs: opslag der linkes til fra en salgsside
        if p is None:
            if home is None:
                if not fx.allowed(site):
                    continue
                try:
                    home = fx.get(site)
                except requests.RequestException:
                    continue
            url, soup = home
            p = site
        elif not fx.allowed(p):
            continue
        else:
            try:
                url, soup = fx.get(p)
            except requests.RequestException:
                continue
        titel = (soup.title.get_text(" ", strip=True) if soup.title else "")[:120]
        if p != site and TIL_SALG_LINK.search(unquote(p)):
            kendt = {x.rstrip("/") for x in pages if x} | {url.rstrip("/")}
            pages += [x for x in sale_links(soup, url) if TIL_SALG_LINK.search(unquote(x)) and x.rstrip("/") not in kendt][:max(0, MAX_PAGES + 1 - len(pages))]
        salgsopslag = [x for x in sale_links(soup, url) if re.search(r"/20\d\d/\d\d/", x)] if p == site else []
        helside = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
        text = main_text(soup)
        dato = opslagsdato(url, soup, helside)
        if dato is None and salgsopslag:  # forside, der viser de seneste blogopslag: brug det nyeste salgsopslags dato
            dato = opslagsdato(max(salgsopslag), BeautifulSoup("", "html.parser"), "")
        alder = (date.today() - dato).days if dato else None
        rec = analyse(text)
        if rec["status"] == "uklar" and EET_OPSLAG.search(unquote(url)) and alder is not None and alder <= NYT_DAGE:
            rec["status"] = "til salg"  # nyt opslag om én bolig, hvor detaljerne ligger i en vedhæftet pdf
        if rec["status"] == "til salg" and not rec["opslag"] and VEJLEDNING.search(unquote(urlparse(url).path) + " " + titel):
            rec["status"] = "uklar"
        if rec["status"] == "til salg" and ((alder or 0) > GAMMEL_DAGE or re.search(r"\bSOLGT\b", text) or re.search(r"\bsolgt\b", titel, re.I) or re.search(r"\b(?:er|nu)\s+solgt\b", text[:600], re.I)):
            rec["status"], rec["opslag"] = "uklar", False
        if p == site and not f.get("direkte") and p not in (cache.get(site) or {}).get("links", []) and not rec["opslag"]:
            continue
        rec.update({
            "id": p, "url": url, "titel": titel, "forening": f["navn"], "cvr": f.get("cvr"), "site": site,
            "postnr": f.get("postnr", ""), "by": f.get("by", ""), "landsdel": landsdel(f.get("postnr")) or f.get("landsdel"),
            "hash": hashlib.sha1(text.encode()).hexdigest(),
        })
        out[p] = rec
    return out, True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--sites", help="json-fil med en liste af hjemmesider: tjek kun dem")
    args = ap.parse_args()
    if not FORENINGER.exists():
        sys.exit("Kør først foreninger.py")
    foreninger = [f for f in json.loads(FORENINGER.read_text(encoding="utf-8")) if f.get("site") and f.get("i_cvr", True)]
    ekstra = json.loads(EKSTRA_FIL.read_text(encoding="utf-8")) if EKSTRA_FIL.exists() else []
    har = {f["site"] for f in foreninger}
    foreninger = (EKSTRA + [e for e in ekstra if e["site"] not in har] + foreninger)[:args.limit]
    if args.sites:
        kun = set(json.loads(Path(args.sites).read_text(encoding="utf-8")))
        foreninger = [f for f in foreninger if f["site"] in kun]
    old = {a["id"]: a for a in json.loads(OUT.read_text(encoding="utf-8"))} if OUT.exists() else {}
    cache = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}
    today = date.today().isoformat()

    groups = defaultdict(list)
    for f in foreninger:
        groups[group_key(f["site"])].append(f)
    print(f"{len(foreninger)} hjemmesider på {len(groups)} servere")

    found, reached, done = {}, set(), [0]

    def work(fs):
        res, ok_sites = {}, []
        for f in fs:
            try:
                r, ok = check_forening(f, cache, today)
            except Exception as e:  # én hjemmeside må ikke vælte kørslen
                print(f"  fejl {f['site']}: {e}", file=sys.stderr)
                r, ok = {}, False
            res.update(r)
            if ok:
                ok_sites.append(f["site"])
            with _lock:
                done[0] += 1
                if done[0] % 100 == 0:
                    print(f"  {done[0]}/{len(foreninger)} hjemmesider ...", flush=True)
        return res, ok_sites

    with ThreadPoolExecutor(args.workers) as ex:
        for res, ok_sites in ex.map(work, groups.values()):
            found.update(res)
            reached.update(ok_sites)

    for k, rec in found.items():
        prev = old.get(k, {})
        if prev.get("hash") and prev["hash"] != rec["hash"]:
            rec["aendret"] = today
        if rec["status"] == "til salg" and prev.get("status") != "til salg":
            rec["til_salg_siden"] = today
        old[k] = {**prev, **rec, "tjekket": today, "paa_sitet": True, "sidst_set": today}
        old[k].setdefault("foerst_set", today)
    # sider vi ikke fandt igen: kun 'væk', hvis foreningens hjemmeside faktisk kunne nås
    aktive = {f["site"] for f in foreninger}
    for k, a in old.items():
        if k not in found and (a.get("site") in reached or (args.limit is None and not args.sites and a.get("site") not in aktive)):
            a["paa_sitet"] = False  # siden er væk, eller hjemmesiden er ikke længere koblet til en forening

    result = sorted(old.values(), key=lambda a: (a.get("forening", ""), a["url"]))
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=0), encoding="utf-8")
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=0), encoding="utf-8")
    alle = json.loads(FORENINGER.read_text(encoding="utf-8"))
    live = [a for a in result if a.get("paa_sitet")]
    meta = {"opdateret": datetime.now().isoformat(timespec="minutes"),
            "foreninger": sum(1 for f in alle if f.get("i_cvr", True)),
            "med_hjemmeside": sum(1 for f in alle if f.get("site") and f.get("i_cvr", True)),
            "med_salgsside": len({a["site"] for a in live}),
            "til_salg": sum(1 for a in live if a["status"] == "til salg")}
    (DATA / "andelsboliger_meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    print(f"Færdig: {meta['med_salgsside']} foreninger har en salgsside, {meta['til_salg']} sider med bolig til salg")


if __name__ == "__main__":
    main()
