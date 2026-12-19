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
METODE = 3  # hæves når gættene udvides, så tidligere undersøgte foreninger prøves igen med de nye gæt
# hjemmesideplatforme, hvor foreningen får <navn>.<platform>: (domæne, slug-præfikser)
PLATFORME = {
    "probo": ("probo.dk", ("", "ab")),
    "velabo": ("boligforeningsweb.dk", ("ab-", "andelsboligforeningen-", "abf-", "")),
}
FORMER = {"Forening", "Andelsselskab (-forening)", "Andelsselskab med begrænset ansvar", "Forening med begrænset ansvar"}
FREEMAIL = re.compile(r"^(gmail|googlemail|hotmail|outlook|live|msn|yahoo|icloud|me|mail|email|jubii|webspeed|stofanet|"
                      r"tdcadsl|get2net|youmail|privat|ofir|pc|city|forum|gmx|protonmail|proton|sol|fiberpost|post\.tele|"
                      r"mail\.tele|tele|godmail|worldonline|.*cybercity|.*\.mail)\.", re.I)
# ord der ikke siger noget om netop denne forening
STOP = {"a", "b", "ab", "af", "andelsboligforeningen", "andelsboligforening", "andelsbolig", "foreningen", "forening",
        "andelshaveforeningen", "andelsselskabet", "andelsforeningen", "afd", "afdeling", "nr", "og", "i", "the", "etape",
        "boligforeningen", "andelsboligforeningnen", "andelsboligforeninngen", "c", "o", "st", "th", "tv", "mf"}

_local = __import__("threading").local()


class _Session:
    """Én requests.Session pr. tråd (en delt Session er ikke trådsikker og kan blande svar sammen)."""

    def __getattr__(self, name):
        if not hasattr(_local, "s"):
            _local.s = requests.Session()
            _local.s.headers["User-Agent"] = UA
        return getattr(_local.s, name)


session = _Session()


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


def street_slugs(vej):
    """CVR-adressen som domænedele: 'Ahornsgade 6, st.' -> ahornsgade6, ahornsgade-6. Mange foreninger med
    et helt andet navn har alligevel adressen som domæne."""
    m = re.match(r"\s*([^\d,]+?)\s*(\d+\s*[a-z]?(?:\s*-\s*\d+\s*[a-z]?)?)\b", (vej or "").lower())
    if not m or len(m.group(1)) < 4:
        return set()
    nr = re.sub(r"\s+", "", m.group(2))
    out = set()
    for v in ascii_variants(m.group(1)):
        v = re.sub(r"[^a-z0-9 ]", "", v).strip()
        if len(v) < 4:
            continue
        out |= {v.replace(" ", "") + nr, v.replace(" ", "-") + "-" + nr}
    return out


def candidates(name, email, vej=None):
    """Domæner at prøve som (domæne, strengt tjek). E-mail-domænet kræver strengere tjek (kan være administrator)."""
    doms = []
    if email and "@" in email:
        d = email.split("@")[-1].lower().strip()
        if not FREEMAIL.match(d):
            doms.append((d, True))
    for c in sorted(core_slugs(name)):
        for p in ("ab-", "ab", "abf-", "abf", "andelsboligforeningen-", "andelsboligforeningen", "andelsforeningen-",
                  "a-b-", ""):
            if p == "" and (len(c) < 8 or not re.search(r"\d|-", c)):
                continue  # rene ord som 'solgaarden.dk' tilhører næsten altid nogen andre
            doms.append((f"{p}{c}.dk", False))
        if len(c) >= 6:
            doms += [(f"{c}-ab.dk", False), (f"{c}ab.dk", False)]
    # adresser i navnet, fx 'A/B Vodroffsvej 19 - Vodroffs Tværgade 2-4' -> vodroffsvej19.dk
    navn_adr = set()
    for part in re.split(r"\s(?:-|&|og|samt)\s|,|/", re.sub(r"\b(a/b|a\.b\.)\b", " ", name, flags=re.I)):
        navn_adr |= street_slugs(part)
    for c in sorted(street_slugs(vej) | navn_adr):
        for p in ("", "ab-", "ab", "abf"):
            doms.append((f"{p}{c}.dk", False))
    seen, out = set(), []
    for d, strict in doms:
        if d not in seen:
            seen.add(d)
            out.append((d, strict))
    return out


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


ANDEL_ORD = re.compile(r"andels?bolig|andelsforening|andelshaver|andelslejlighed|\bandel(?:e|en|ene|s)?\b|\ba/b\b|\babf?\b", re.I)


def matches(html, f, strict=False):
    """Siden skal handle om andelsbolig og nævne foreningens navn (et kendetegnende ord) eller vejnavn.
    strict (foreningens e-mail-domæne): navnet skal stå i sidens titel - ellers er det typisk en administrators,
    advokats eller revisors side, hvor foreningen blot er nævnt."""
    soup = BeautifulSoup(html, "html.parser")
    for t in soup.select("script, style"):
        t.decompose()
    text = " ".join(ascii_variants(soup.get_text(" ", strip=True)[:20000]))
    if strict:
        title = " ".join(ascii_variants(soup.title.get_text(" ", strip=True) if soup.title else ""))
        keys = [w for w in words(f["navn"]) if len(w) >= 4 and not w.isdigit()]
        return bool(keys) and any(any(v in title for v in ascii_variants(k)) for k in keys)
    if not ANDEL_ORD.search(text):  # ikke bare 'andel' - det står også i 'handel', 'handelsbetingelser' ...
        return False
    keys = [w for w in words(f["navn"]) if len(w) >= 4 and not w.isdigit()]
    street = re.match(r"([^\d,]+)", own_vej(f))
    if street:
        keys.append(street.group(1).strip().lower())
    return any(any(v in text for v in ascii_variants(k)) for k in keys if k)


KENDTE_CVR = set()  # alle foreninger i CVR-udtrækket (sættes i main)
CVR_NR = re.compile(r"(?:CVR|SE)[^0-9]{0,20}(\d{2} ?\d{2} ?\d{2} ?\d{2})\b", re.I)


def anden_forening(html, f):
    """Siden tilhører en anden: den oplyser en anden kendt forenings CVR-nr., eller ligger vest for Storebælt.
    (Mange foreninger hedder det samme, fx 'Søparken' og 'Toftebækhus', så navnet alene er ikke nok.)"""
    soup = BeautifulSoup(html, "html.parser")
    for t in soup.select("script, style"):
        t.decompose()
    text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
    numre = {n.replace(" ", "") for n in CVR_NR.findall(text)}
    if f["cvr"] in numre:
        return False
    if numre & KENDTE_CVR:
        return True
    postnr = [p for p in re.findall(r"\b([1-9]\d{3}) [A-ZÆØÅ][a-zæøå]{2,}", text) if not p.startswith(("19", "20"))]
    return bool(postnr) and sum(p >= "5000" for p in postnr) * 2 > len(postnr)


def find_site(f):
    for d, strict in candidates(f["navn"], f.get("email"), own_vej(f)):
        if not resolves(d):
            continue
        url, html = homepage(d)
        if not html:
            continue
        # sendt videre til et andet domæne (fx en administrator eller en anden forening): kræv navnet i titlen
        moved = urlparse(url).netloc.lower().removeprefix("www.") != d
        if matches(html, f, strict or moved) and not anden_forening(html, f):
            return url
    return None


_platform_last = collections.defaultdict(float)
NOT_ANDEL = re.compile(r"^\s*(e\s*/\s*f|g\s*/\s*f|ejerforening|grundejerforening|grundejerf|haveforening|boligselskab)\b", re.I)


def platform_ok(html, f):
    """Platformenes standardtekst nævner 'andelsbolig' på alle sider, så her skal foreningens navn stå i titlen,
    og ejer-, grundejer- og haveforeninger med samme navn afvises."""
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    h1 = soup.find("h1")
    head = f"{title} {h1.get_text(' ', strip=True) if h1 else ''}"
    if NOT_ANDEL.search(title) or (h1 and NOT_ANDEL.search(h1.get_text(" ", strip=True))):
        return False
    return matches(html, f) and matches(f"<title>{head}</title>", f, strict=True)


def platform_site(f, platform):
    """Gæt <navn>.<platform> (fx abvesterhegnet.probo.dk). Én server pr. platform: højst ét kald pr. PROBO_DELAY.
    Siden godkendes, hvis den handler om andelsbolig og nævner foreningens navn eller vej."""
    host, prefixes = PLATFORME[platform]
    cores = sorted(core_slugs(f["navn"]), key=len)
    if platform == "probo":
        cores = [c for c in cores if "-" not in c]  # ProBo-navne er uden bindestreg
    else:
        cores = [c for c in cores if "-" in c] or cores
    slugs = [s for s in dict.fromkeys(p + c for p in prefixes for c in cores) if len(s) <= 63][:4]  # DNS: højst 63 tegn
    for s in slugs:
        wait = PROBO_DELAY - (time.time() - _platform_last[platform])
        if wait > 0:
            time.sleep(wait)
        try:
            r = session.get(f"https://{s}.{host}/", timeout=15, allow_redirects=False)
        except requests.RequestException:
            continue
        finally:
            _platform_last[platform] = time.time()
        if r.status_code == 200 and platform_ok(r.text, f) and not anden_forening(r.text, f):
            return f"https://{s}.{host}/"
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
            street = re.match(r"([^\d,]+)", own_vej(f))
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
    # adresser som mange foreninger deler, er administratorens (fx 'c/o' uden at det står) - ikke foreningens egen
    m = collections.Counter((f["vej"].lower(), f["postnr"]) for f in out.values())
    for f in out.values():
        if m[(f["vej"].lower(), f["postnr"])] > 2:
            f["adm_adresse"] = True
    return out


def own_vej(f):
    """Foreningens egen adresse, eller '' hvis CVR-adressen er en administrators (delt af mange foreninger)."""
    return "" if f.get("adm_adresse") else (f.get("vej") or "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int)
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--probo", type=int, default=PROBO_PER_RUN, help="antal foreninger at gætte på hver platform")
    args = ap.parse_args()
    old = {f["cvr"]: f for f in json.loads(OUT.read_text(encoding="utf-8"))} if OUT.exists() else {}
    cvr = load_cvr()
    if not cvr:
        # fx på GitHub, hvor CVR-filerne ikke ligger: brug foreningerne fra sidste udtræk
        cvr = {c: {k: f[k] for k in ("cvr", "navn", "vej", "postnr", "by")} | {"email": None, "adm_adresse": f.get("adm_adresse", False)}
               for c, f in old.items() if f.get("i_cvr", True)}
    if not cvr:
        sys.exit(f"Ingen CVR-filer i {CVR_DIR} og ingen {OUT}")
    today = date.today().isoformat()

    def due(c):
        o = old.get(c)
        if not o:
            return True
        if o.get("uden_for"):  # ligger uden for området - kun administratoren har adresse her
            return False
        if o.get("kilde") == "arkiv" and o.get("site"):  # fundet via Common Crawl og koblet på CVR-nr./adresse: kan ikke gættes igen
            return False
        if o.get("metode", 1) < METODE:  # nye gæt: prøv igen (fund på platformene beholdes)
            return not (o.get("site") and (".probo.dk" in o["site"] or ".boligforeningsweb.dk" in o["site"]))
        return not o.get("site") and not o.get("dublet_af") and (date.fromisoformat(today) - date.fromisoformat(o["tjekket"])).days >= RETRY_DAYS

    KENDTE_CVR.update(cvr)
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
            prev = old.get(c, {})
            if not site and prev.get("site"):
                print(f"  fjernet {f['navn']}: {prev['site']} (består ikke det nye tjek)", flush=True)
            old[c] = {**prev, **f, "site": site, "tjekket": today, "metode": METODE}
            if site:
                old[c].pop("dublet_af", None)
            done += 1
            if site:
                print(f"  {f['navn']}: {site}", flush=True)
            if done % 200 == 0:
                print(f"  ... {done}/{len(todo)} ({time.time() - t0:.0f}s)", flush=True)
                save(old, cvr)  # så en afbrudt kørsel kan fortsætte, hvor den slap
    save(old, cvr)
    # langsomme køer: gæt på platformene for foreninger uden fundet hjemmeside (fordeles over flere dage).
    # Platformene køres parallelt (forskellige servere), men hver platform får kun ét kald ad gangen.
    def lane(platform):
        key = f"{platform}_tjekket"
        q = [c for c in cvr if c in old and not old[c].get("site") and not old[c].get("dublet_af") and not old[c].get("uden_for") and not old[c].get(key)][:args.probo]
        print(f"{platform}: undersøger {len(q)} foreninger ...", flush=True)
        for i, c in enumerate(q, 1):
            if old[c].get("site"):  # fundet på en anden platform imens
                continue
            try:
                site = platform_site(cvr[c], platform)
            except Exception as e:
                print(f"  fejl {platform} {cvr[c]['navn']}: {e}", file=sys.stderr)
                continue
            old[c][key] = today
            if site and not old[c].get("site"):
                old[c]["site"] = site
                print(f"  {cvr[c]['navn']}: {site}", flush=True)
            if i % 250 == 0:
                print(f"  ... {platform} {i}/{len(q)}", flush=True)
                save(old, cvr)

    with ThreadPoolExecutor(len(PLATFORME)) as ex:
        list(ex.map(lane, PLATFORME))
    dedupe(old)
    res = save(old, cvr)
    print(f"Færdig: {sum(1 for f in res if f.get('site'))} af {len(res)} foreninger har en fundet hjemmeside")


_save_lock = __import__("threading").Lock()


def save(old, cvr):
    with _save_lock:
        for c in list(old):
            old[c]["i_cvr"] = c in cvr
        res = sorted(old.values(), key=lambda f: f["navn"].lower())
        tmp = OUT.with_suffix(".tmp")
        tmp.write_text(json.dumps(res, ensure_ascii=False, indent=0), encoding="utf-8")
        tmp.replace(OUT)
        return res


if __name__ == "__main__":
    main()
