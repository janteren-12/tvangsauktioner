"""Finder ud af, hvordan man bliver skrevet op på andelsboligforeningernes ventelister (data/venteliste.json).

For hver forening med hjemmeside læses forsiden og op til fire sider om venteliste/interesseliste/køb. Teksten afgør:
  status   'aaben'      man kan skrive sig op udefra
           'anbefaling' kun hvis en nuværende andelshaver indstiller én
           'lukket'     listen er fyldt eller lukket
           'ingen'      foreningen har ingen venteliste for udefrakommende
           'uklar'      venteliste er nævnt, men ikke hvordan man kommer på den
  metode   'online'     tilmelding hos fx Waitly, Flatr eller en Google-formular
           'formular'   formular på foreningens egen side
           'mail'       man skriver en mail
           'side'       man skal læse foreningens side (brev, blanket, telefon ...)
Oplysningerne flettes med Waitlys offentlige oversigt (data/waitly.json), som er mest præcis.
Kun fælles postkasser (bestyrelsen@, venteliste@, foreningens navn@ ...) gemmes - aldrig private personers mailadresser.
Programmet skriver ingen op: brugeren sender selv sin mail eller udfylder selv formularen.

Kørsel:
    python venteliste.py             # alle hjemmesider, der er mere end en uge gamle
    python venteliste.py --max 120   # højst 120 hjemmesider, ældste først (daglig kørsel)
    python venteliste.py --byg       # flet kun de data, der allerede er hentet
"""
import argparse
import json
import re
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from urllib.parse import unquote, urljoin, urlparse

import requests

from andelsboliger import DATA, Fetcher, group_key, landsdel, main_text

UGE = 7
SALGSPRISER = {}
KUN_FOR_NOGLE = re.compile(r"intern|relation|beboer|medlem|bytte|fremleje|familie|børn", re.I)
SIDER = DATA / "venteliste_sider.json"  # det læste, pr. hjemmeside
OUT = DATA / "venteliste.json"

LISTE = r"(?:vente|interesse)\s?-?\s?list\w*"
LINK = re.compile(LISTE + r"|opskriv|skriv\s+(?:dig|jer)\s+op|bliv\s+andelshaver|k[øo]b[\s_-]*af|waitly|s[øo]g[\s_-]*(?:bolig|andel)", re.I)
UDBYDER = re.compile(r"waitly\.(?:dk|eu)/(?:signup/|da/foreninger/|foreninger/)|flatr\.dk/.|dabea\.dk/venteliste|forms\.gle/|docs\.google\.com/forms|"
                     r"boligforeningsweb\.dk/w/|jotform\.|typeform\.com|forms\.office\.com|survey", re.I)
# lister der ikke handler om boliger
ANDET = re.compile(r"garage|p-?\s?plads|parkering|kælderrum|nyttehave|altan|cykel|pulterrum|sammenlægning", re.I)
BOLIG = re.compile(r"\b(?:andels)?bolig(?!forening)|lejlighed|\bandele?n?\b|\bhuse?\b", re.I)
# henvender sig til dem, der allerede bor der
BEBOER = re.compile(r"\b(?:er\s+du|som|når\s+(?:man|du)\s+er|du\s+som|nuværende)\s+(?:allerede\s+)?(?:andelshaver|beboer)|børneventeliste|herboende", re.I)
_FYLD = r"(?:(?:en|et|nogen|med|længere|pt\.?|p\.t\.|eksterne?|interne?|eller|egentlig|traditionel|nummereret|almindelig|aktiv|vente-|offentlig|for\s+tiden)\s+)"
INGEN = re.compile(rf"\b(?:ingen|hverken|ikke|uden)\s+{_FYLD}{{0,5}}{LISTE}|(?:fører|bruger|har|opererer)\s+(?:\S+\s+){{0,2}}ikke\s+(?:\S+\s+){{0,3}}{LISTE}|"
                   rf"\bikke\s+(?:har|bruger|fører|benytter)\s+(?:\S+\s+){{0,2}}{LISTE}", re.I)
LUKKET = re.compile(
    rf"{LISTE}[^.!?]{{0,60}}\b(?:lukket|fyldt|fuld|fuldt)\b|\blukket\s+for\s+(?:optagelse|nye|opskriv|tilgang|tilmeld|yderligere)|"
    r"(?:optager|skriver|modtager|tager|opskriver|optages)\b[^.!?]{0,50}\bikke\b[^.!?]{0,40}\b(?:flere|nye|op\b|interesserede)|"
    rf"ikke\s+(?:\w+\s+){{0,2}}mulig\w*\s+(?:\w+\s+){{0,5}}(?:skriv|skrevet|opskr|optag)|\bmaks\w*\s+er\s+nået|{LISTE}[^.!?]{{0,40}}nedlagt", re.I)
ANBEF = re.compile(
    rf"\bkun\b[^.!?]{{0,40}}andelshavere?\b[^.!?]{{0,90}}(?:opskriv|skrive|optag|indstil|anbefal|få\s)|(?:indstil\w*|anbefal\w*|henvist|opstill\w*)\s+(?:\w+\s+){{0,2}}(?:af|fra)\s+(?:\w+\s+){{0,3}}"
    r"(?:andelshaver|beboer|medlem)|(?:indstilles|anbefales|sponsoreres|sponsoreret)\b|(?:beboer|andelshaver)e?\s+(?:indstiller|anbefaler|sponsorerer|kan\s+(?:indstille|anbefale|skrive))|ikke\s+(?:på\s+venteliste\s+)?ved\s+henvendelse\s+udefra|medmindre\s+(?:man|du)\s+(?:kender|bliver)|kende\s+en\b[^.!?]{0,30}(?:andels|forening)|"
    r"er\s+du\s+andelshaver\b[^.!?]{0,80}ekstern|kun\s+for\s+personer,?\s+der\s+(?:er|bliver)\s+(?:anbefalet|indstillet|henvist)", re.I)
POS = re.compile(
    rf"(?:kan|blive?|bliver|bliv|ønsker|ønskes|vil|mulig\w*|lade)\b[^.!?]{{0,90}}(?:skriv\w*|opskr\w*|optag\w*|tilmeld\w*|komme|registrer\w*|opnoter\w*)[^.!?]{{0,70}}{LISTE}|"
    rf"(?:kan|blive?|ønsker|mulig\w*)\b[^.!?]{{0,40}}{LISTE}[^.!?]{{0,60}}(?:skriv\w*|opskr\w*|optag\w*|tilmeld\w*)|"
    rf"(?:tilmeld|skriv|bliv|registreret|opskriv\w*)\b[^.!?]{{0,50}}{LISTE}|{LISTE}[^.!?]{{0,120}}(?:send\w*|kontaktes?\b|kontakt\s+(?:da|venligst|vores|bestyrelsen|formand|foreningen|administrat)|henvend\w*|via\s+waitly|udfyld\w*)|"
    rf"koster?\b[^.!?]{{0,70}}(?:stå|skrevet|opskr\w*|optag\w*)|(?:gebyr|pris\w*)\s+for\s+(?:opskr|optag)\w*|gratis\s+at\s+(?:stå|blive)|åben\s+(?:ekstern\s+)?{LISTE}", re.I)
MAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", re.U)
ROLLE = re.compile(r"^(?:.*(?:bestyrelse|formand|forperson|venteliste|interesse|kontakt|opskriv|andels|foreningen|sekretar|sekretær)|info|mail|post|hej|kontor|abf?[-_.\w]*|salg|bolig\w*|admin\w*)", re.I)
GEBYR = re.compile(r"(?:kr\.?|dkk)\s*(\d{2,3})(?:[.,]\d\d)?(?![\d.]\d)|(?<![\d.,])(\d{2,3})(?:[.,]\d\d)?\s*(?:,-|kr\b|kroner|dkk)", re.I)

_lock = threading.Lock()

# ---------- pris, størrelse og antal salg ud fra foreningens egen tekst ----------
_TAL = r"(\d{1,3}(?:[.\s]\d{3})+|\d+(?:,\d+)?\s*mio)"
_TIL = r"(?:\s*(?:kr\.?|,-)?\s*(?:-|–|til)\s*(?:kr\.?\s*)?" + _TAL + r")?"
PRIS_T = re.compile(r"(?:salgspris|andelspris|andelsværdi\w*|købspris|købesum|pris(?:en)?|koster|udbudspris)\D{0,25}?" + _TAL + _TIL, re.I)
AFGIFT_T = re.compile(r"(?:boligafgift|boligydelse|månedlig\w*\s+(?:ydelse|udgift|betaling)|husleje)\D{0,25}?(\d{1,2}[.\s]?\d{3})" +
                      r"(?:\s*(?:kr\.?|,-)?\s*(?:-|–|til)\s*(?:kr\.?\s*)?(\d{1,2}[.\s]?\d{3}))?", re.I)
M2_T = re.compile(r"(\d{2,3})(?:[.,]\d+)?\s*(?:m2|m²|kvm|kvadratmeter)\b", re.I)
ENHED_T = re.compile(r"(\d{1,4})\s+(?:andels)?(?:lejligheder|boliger|andele|lejemål|rækkehuse|huse|enheder)\b", re.I)
SALG_T = re.compile(r"(?:mellem\s+)?(\d{1,2})(?:\s*(?:-|–|til|og)\s*(\d{1,2}))?\s+(?:andels)?(?:boliger|lejligheder|andele|huse|salg)\s+"
                    r"(?:bliver\s+solgt\s+|sælges\s+)?(?:pr\.?|om|hvert|i)\s+år(?:et)?|solgt\s+(?:mellem\s+)?(\d{1,2})(?:\s*(?:-|og|til)\s*(\d{1,2}))?\s+"
                    r"(?:andels)?(?:boliger|lejligheder|andele)\s+(?:om|pr\.?|hvert)\s+år", re.I)

VENTETID_T = re.compile(r"ventetid\w*\D{0,40}?(\d{1,2})(?:\s*(?:-|–|til|og)\s*(\d{1,2}))?\s*(år|måneder|mdr)", re.I)


def _kr(t):
    t = t.replace(" ", "")
    if "mio" in t:
        return int(float(t.replace("mio", "").replace(",", ".")) * 1_000_000)
    return int(t.replace(".", ""))


def fakta(tekst):
    """Pris, boligafgift, m², antal boliger og salg om året. Kun tal, der står i en meningsfuld sammenhæng."""
    ud = {}
    priser, afgifter = [], []
    for m in PRIS_T.finditer(tekst):
        før = tekst[max(0, m.start() - 60):m.start()]
        efter = tekst[m.end():m.end() + 25]
        if re.search(r"m2|m²|kvm|andelskrone|pr\.?\s*år|gebyr|venteliste", m.group(0) + efter[:12], re.I) or re.search(r"gebyr|forbedring|indskud|gæld|lån", før, re.I):
            continue
        for g in (m.group(1), m.group(2)):
            if g and 100_000 <= _kr(g) <= 15_000_000:
                priser.append(_kr(g))
    for m in AFGIFT_T.finditer(tekst):
        for g in (m.group(1), m.group(2)):
            if g and 1_000 <= _kr(g) <= 25_000:
                afgifter.append(_kr(g))
    m2 = [int(x) for x in M2_T.findall(tekst) if 20 <= int(x) <= 250]
    enheder = [int(m.group(1)) for m in ENHED_T.finditer(tekst)
               if 4 <= int(m.group(1)) <= 2000 and re.search(r"består|i\s+alt|fordelt|har|rummer|med|af", tekst[max(0, m.start() - 40):m.start()], re.I)]
    salg = []
    for m in SALG_T.finditer(tekst):
        tal = [int(x) for x in m.groups() if x]
        if tal and max(tal) <= 60:
            salg.append(sum(tal) / len(tal))
    if priser:
        ud.update(pris_min=min(priser), pris_max=max(priser))
    if afgifter:
        ud.update(afgift_min=min(afgifter), afgift_max=max(afgifter))
    if m2:
        ud.update(m2_min=min(m2), m2_max=max(m2))
    if enheder:
        ud["enheder"] = max(enheder)
    if salg:
        ud["salg_aar"] = salg[0]
    for m in VENTETID_T.finditer(tekst):
        tal = [int(x) for x in m.groups()[:2] if x]
        aar = sum(tal) / len(tal) / (1 if m.group(3).lower() == "år" else 12)
        if 0 < aar <= 40 and not re.search(r"ingen|ikke", tekst[max(0, m.start() - 25):m.start()], re.I):
            ud["ventetid_aar"] = round(aar, 1)
            break
    return ud


def norm(s):
    s = (s or "").lower()
    for a, b in (("æ", "ae"), ("ø", "oe"), ("å", "aa"), ("ö", "oe")):
        s = s.replace(a, b)
    return re.sub(r"[^a-z0-9]", "", s)


def vaert(url):
    return urlparse(url or "").netloc.lower().removeprefix("www.")


def faelles_mail(mail, navn):
    """Er det en fælles postkasse og ikke en privatpersons?"""
    lokal = mail.split("@")[0]
    if ROLLE.match(lokal):
        return True
    ord_ = [norm(w) for w in re.findall(r"\w{5,}", re.sub(r"andels\w*|forening\w*", " ", navn, flags=re.I))]
    return any(w and w in norm(lokal) for w in ord_)


def laes_side(url, soup):
    links = [(a.get_text(" ", strip=True)[:80], urljoin(url, a["href"].strip())) for a in soup.select("a[href]")]
    links += [("", urljoin(url, f["src"])) for f in soup.select("iframe[src]")]
    formular = False
    for fo in soup.select("form"):
        felter = [f"{i.get('type')} {i.get('name')} {i.get('placeholder')}" for i in fo.select("input,textarea,select") if i.get("type") not in ("hidden", "submit")]
        tekst = " ".join(felter).lower()
        if len(felter) >= 3 and "password" not in tekst and re.search(r"mail", tekst + fo.get_text(" ").lower()):
            formular = True
    titel = soup.title.get_text(" ", strip=True) if soup.title else ""
    return {"url": url, "titel": titel[:120], "links": links, "formular": formular, "tekst": main_text(soup)[:9000]}


def analyse(sider, navn):
    """Samlet vurdering af en forenings sider. Returnerer None, hvis venteliste slet ikke er nævnt."""
    administrator = udfyld = False
    formular = None
    flag, pos_side, online, mail, gebyr, aarlig, naevnt, bevis = defaultdict(int), None, None, None, None, False, None, None
    for s in sider:
        sti = unquote(s["url"])
        if re.search(r"intern|p-?plads|parkering|garage|kælder", sti, re.I) and not re.search("ekstern", sti, re.I):
            continue
        om_liste = bool(re.search(LISTE + r"|opskriv", unquote(s["url"]) + " " + s["titel"], re.I))
        if re.search(LISTE, s["tekst"], re.I) or om_liste:
            naevnt = s["url"] if om_liste or not naevnt else naevnt
        saet = re.split(r"(?<=[.!?:])\s+(?=[A-ZÆØÅ0-9])", s["tekst"])
        for i, t in enumerate(saet):
            kontekst = " ".join(saet[max(0, i - 1):i + 2])
            if not re.search(LISTE + r"|opskr|skriv\w*\s+(?:\w+\s+){0,2}op\b", t, re.I) and not (om_liste and POS.search(t)):
                if not (om_liste and (LUKKET.search(t) or GEBYR.search(t) and re.search("gebyr|kost|årlig", t, re.I))):
                    continue
            if ANDET.search(t) and not BOLIG.search(ANDET.sub("", t)):
                continue
            intern = re.search(r"\bintern", t, re.I) and not re.search(r"ekstern|udefra", t, re.I)
            if intern or BEBOER.search(t) and not re.search(r"ekstern|udefra", t, re.I) and not ANBEF.search(t):
                continue
            afvist = False
            m = INGEN.search(t)
            if m and not (re.search("interesse", t, re.I) and re.search("vente", m.group(0), re.I) and not re.search(r"\beller\b", m.group(0))):
                flag["ingen"] += 1
                afvist = True
            if LUKKET.search(t):
                flag["lukket"] += 1
                afvist = True
            if ANBEF.search(t):
                flag["anbefaling"] += 1
                afvist = True
            if not afvist and POS.search(t):
                flag["pos"] += 1
                m = POS.search(t)
                bevis = bevis or t[max(0, m.start() - 60):m.end() + 100]
                administrator |= bool(re.search(r"administrat|advoka", t, re.I))
                udfyld |= bool(s["formular"] and re.search(r"formular|udfyld|herunder|nedenfor", kontekst, re.I))
                if s["formular"] and udfyld:
                    formular = formular or s["url"]
                pos_side = s["url"] if not pos_side or om_liste else pos_side
            if not afvist:
                for m in MAIL.findall(kontekst):
                    m = m.lower().rstrip(".")
                    if faelles_mail(m, navn) and (not mail or re.match("vente|interesse", m) and not re.match("vente|interesse", mail)):
                        mail = m
                g = GEBYR.search(t)
                if g and gebyr is None and re.search(r"gebyr|kost|pris|betal|opkræv|indbetal", t, re.I) and 25 <= int(g.group(1) or g.group(2)) <= 999:
                    gebyr, aarlig = int(g.group(1) or g.group(2)), bool(re.search(r"årlig|om\s+året|pr\.?\s*år|hvert\s+år", kontekst, re.I))
                elif gebyr is None and re.search(r"\bgratis\b", t, re.I):
                    gebyr = 0
        for tekst, href in s["links"]:
            if UDBYDER.search(href) and not re.search(r"\bintern|garage|parkering|kælder", tekst, re.I):
                bedre = re.search(r"ekstern", tekst, re.I) or "/foreninger/" in href
                if online is None or bedre and not online[1]:
                    online = (href.strip().replace("%20", ""), bool(bedre))
            elif href.startswith("mailto:") and om_liste and not mail:
                m = MAIL.search(unquote(href))
                if m and faelles_mail(m.group(0), navn):
                    mail = m.group(0).lower()
        s["om_liste"] = om_liste
    if not naevnt:
        return None
    if mail and administrator and not re.match(r"vente|interesse", mail) and not re.search(r"adm|advo|bolig", mail.split("@")[1]):
        mail = None  # man skal skrive til administratoren, ikke til bestyrelsen
    for s in sider:  # tilmeldingslink skrevet som ren tekst
        for u in re.findall(r"https?://[^\s<>\"]+", s["tekst"]):
            if not online and flag["pos"] and UDBYDER.search(u):
                online = (u.rstrip(".,)"), False)
    formular = formular or next((s["url"] for s in sider if s.get("om_liste") and s["formular"]), None)
    if flag["lukket"]:
        status = "lukket"
    elif flag["anbefaling"]:
        status = "anbefaling"
    elif flag["ingen"] and not online:
        status = "ingen"
    elif online or flag["pos"]:
        status = "aaben"
    else:
        status = "uklar"
    r = {"status": status, "side": pos_side or naevnt,
         **fakta(" ".join(s["tekst"] for s in sider if s.get("om_liste") or s is sider[0]))}
    if status == "aaben":
        if online:
            r.update(metode="online", link=online[0])
        elif formular:
            r.update(metode="formular", link=formular)
        elif mail and not re.search(r"waitly|flatr|dabea|log(?:ge)?\s?ind|login|portal|blanket|skema", bevis or "", re.I):
            r.update(metode="mail", mail=mail, link=pos_side or naevnt)
        else:
            r.update(metode="side", link=pos_side or naevnt)
        r.update(gebyr=gebyr, aarlig=aarlig)
    if status == "aaben" and not online:
        r["bevis"] = bevis  # sætningen, vurderingen bygger på (kun til kontrol, vises ikke)
    return r


def hent(fx, f):
    """Foreningens sider om venteliste. None = hjemmesiden kunne ikke nås."""
    if not fx.allowed(f["site"]):
        return []
    try:
        url, soup = fx.get(f["site"])
    except requests.RequestException:
        return None
    sider = [laes_side(url, soup)]
    todo = []
    for tekst, href in sider[0]["links"]:
        href = href.split("#")[0]
        if vaert(href) == vaert(url) and href.startswith("http") and LINK.search(tekst + " " + unquote(href)) \
                and href.rstrip("/") != url.rstrip("/") and href not in todo and not re.search(r"\.(?:pdf|docx?|xlsx?)$", href, re.I):
            todo.append(href)
    todo.sort(key=lambda h: 0 if re.search(LISTE + "|opskriv", unquote(h), re.I) else 1)
    for h in todo[:4]:
        try:
            if fx.allowed(h):
                sider.append(laes_side(*fx.get(h)))
        except requests.RequestException:
            continue
    return sider


def waitly_status(w):
    """(status, antal på den åbne liste) ud fra Waitlys oversigt. None = Waitly kender ikke foreningens lister."""
    lister = [x for x in w["lister"] if not ANDET.search(x["navn"])]
    if not w.get("kunde") or not lister:
        return None, None
    # interne lister og relationslister er kun for beboere og folk, en andelshaver indstiller - ikke for alle
    aabne = [x for x in lister if x["aaben"] and not KUN_FOR_NOGLE.search(x["navn"])]
    if w.get("tilmeld_aaben") is False:  # tilmeldingssiden siger lukket
        return "lukket", None
    if aabne and w.get("tilmeld"):
        bedst = next((x for x in aabne if re.search("ekstern", x["navn"], re.I)), aabne[0])
        return "aaben", bedst["aktive"]
    if any(x["aaben"] and re.search("relation", x["navn"], re.I) for x in lister):
        return "anbefaling", None
    if any(re.search("ekstern|interesse", x["navn"], re.I) for x in lister):
        return "lukket", None
    return None, None


def byg():
    """Flet egne fund med Waitlys oversigt og kortets placeringer til data/venteliste.json."""
    laes = lambda n: json.loads((DATA / n).read_text(encoding="utf-8")) if (DATA / n).exists() else []
    sider = laes("venteliste_sider.json") or {}
    foreninger = [f for f in laes("foreninger.json") if f.get("site") and f.get("i_cvr", True)] + laes("ekstra_sider.json")
    kort = {p.get("cvr") or p.get("site"): p for p in laes("foreninger_kort.json")}
    global SALGSPRISER
    SALGSPRISER = defaultdict(list)  # priser fra foreningernes egne salgsopslag
    for b in laes("andelsboliger.json"):
        if b.get("pris") and 100_000 <= b["pris"] <= 15_000_000:
            SALGSPRISER[b.get("cvr") or b.get("site")].append(b["pris"])
    cvr_navn = defaultdict(list)
    for f in laes("foreninger.json"):
        cvr_navn[(norm(re.sub(r"\b(?:a/b|ab|abf|andelsbolig\w*|andelsforening\w*)\b", " ", f["navn"], flags=re.I)))].append(f)
    waitly = [w for w in laes("waitly.json") if w.get("andel")]
    # Waitly viser tit administratorens adresse: en adresse, som flere foreninger deler, er ikke foreningens egen
    deles = defaultdict(int)
    for w in waitly:
        deles[norm(w.get("adresse"))] += 1
    for w in waitly:
        if deles[norm(w.get("adresse"))] > 1:
            w.update(adresse="", lat=None, lng=None, postnr=None)
    w_link, w_vaert, w_navn = {}, defaultdict(list), defaultdict(list)
    kerne = lambda n: norm(re.sub(r"\b(?:a/b|ab|abf|andelsbolig\w*|andelsforening\w*)\b", " ", n, flags=re.I))
    for w in waitly:
        w_link[w["url"]] = w
        if w.get("tilmeld"):
            w_link[w["tilmeld"]] = w
        if w.get("hjemmeside"):
            w_vaert[vaert(w["hjemmeside"])].append(w)
        w_navn[kerne(w["navn"])].append(w)

    ud, brugt = [], set()
    for f in foreninger:
        r = dict(sider.get(f["site"]) or {})
        p = kort.get(f.get("cvr") or f["site"]) or {}
        link = (r.get("link") or "").split("#")[0]
        w = w_link.get(link)
        if not w and len(w_vaert.get(vaert(f["site"]), [])) == 1:
            w = w_vaert[vaert(f["site"])][0]
        if not w:  # samme navn og samme postnr.
            nr = (re.findall(r"\b[1-4]\d{3}\b", p.get("adresse") or "") or [""])[-1]
            kand = [x for x in w_navn.get(kerne(f["navn"]), []) if nr and x.get("postnr") == nr]
            w = kand[0] if len(kand) == 1 else None
        antal = None
        if w and w["url"] not in brugt:
            status, antal = waitly_status(w)
            if status == "aaben" and r.get("status") in ("lukket", "anbefaling"):
                pass  # Waitly viser ikke, om listen er lukket - foreningens egen side gør
            elif status == "aaben":
                r.update(status="aaben", metode="online", link=w["tilmeld"], side=w["url"])
            elif status in ("lukket", "anbefaling") and r.get("status") != "ingen":
                r.update(status=status, side=w["url"])
            if status:
                brugt.add(w["url"])
        if not r.get("status"):
            continue
        ud.append(post(f["navn"], f.get("cvr"), f["site"], r, antal, p, w if w and w["url"] in brugt else None))
    for w in waitly:  # foreninger uden kendt egen hjemmeside
        if w["url"] in brugt:
            continue
        status, antal = waitly_status(w)
        if status != "aaben":
            continue
        kand = cvr_navn.get(kerne(w["navn"]), [])
        cvr = kand[0]["cvr"] if len(kand) == 1 and kerne(w["navn"]) else None
        ud.append(post(w["navn"], cvr, w.get("hjemmeside"), {"status": status, "metode": "online", "link": w["tilmeld"], "side": w["url"]}, antal, {}, w))
    ud.sort(key=lambda x: (x["postnr"] or "9", x["navn"].lower()))
    OUT.write_text(json.dumps({"opdateret": datetime.now().isoformat(timespec="minutes"), "foreninger": ud}, ensure_ascii=False, indent=0), encoding="utf-8")
    taet = defaultdict(int)
    for x in ud:
        taet[x["status"] + ("/" + x["metode"] if x.get("metode") else "")] += 1
    print("Venteliste:", dict(taet))


def post(navn, cvr, site, r, antal, p, w):
    adresse = (p.get("adresse") if p else None) or (w or {}).get("adresse") or ""
    nr = (re.findall(r"\b[1-4]\d{3}\b", adresse) or [(w or {}).get("postnr") or ""])[-1]
    by = (re.search(r"\b[1-4]\d{3}\s+(.+)$", adresse) or [None, ""])[1]
    x = {"navn": navn, "cvr": cvr, "site": site, "adresse": adresse, "postnr": nr, "by": by, "landsdel": landsdel(nr),
         "lat": p.get("lat") or (w or {}).get("lat"), "lng": p.get("lng") or (w or {}).get("lng"),
         "status": r["status"], "side": r.get("side")}
    if r["status"] == "aaben":
        x.update(metode=r["metode"], link=r["link"], mail=r.get("mail"), gebyr=r.get("gebyr"), aarlig=r.get("aarlig"), antal=antal)
        x.update(nøgletal(r, w, SALGSPRISER.get(cvr) or SALGSPRISER.get(site) or [], antal))
    return x


OMSAETNING = 0.07  # andel af boligerne, der typisk sælges om året (ca. 14 års gennemsnitlig bopæl)


def nøgletal(r, w, salgspriser, antal):
    """Pris, boligafgift, størrelse og et skøn over ventetiden. Foreningens egne tal går forud for Waitlys."""
    w = w or {}
    felter = ("pris_min", "pris_max", "afgift_min", "afgift_max", "m2_min", "m2_max", "enheder", "salg_aar", "ventetid_aar")
    ud = {k: r[k] if r.get(k) is not None else w.get(k) for k in felter}
    if ud["pris_min"] is None and salgspriser:
        ud.update(pris_min=min(salgspriser), pris_max=max(salgspriser))
    pris = (w.get("pris") or {}).get("onetime") or {}
    if ud["pris_min"] is None and pris.get("min"):
        ud.update(pris_min=pris["min"], pris_max=pris.get("max") or pris["min"])
    if ud["pris_min"] is None and ud["pris_max"] is not None:
        ud["pris_min"] = ud["pris_max"]
    # ventetid: foreningens eget tal, ellers antal foran dig delt med salg om året
    interne = sum(l["aktive"] or 0 for l in w.get("lister") or [] if re.search("intern|relation|beboer", l["navn"], re.I) and not ANDET.search(l["navn"]))
    if ud["ventetid_aar"] is not None:
        ud["ventetid_kilde"] = "foreningen"
    elif antal is not None and (ud["salg_aar"] or ud["enheder"]):
        salg = ud["salg_aar"] or max(ud["enheder"] * OMSAETNING, 0.5)
        ud["ventetid_aar"] = round((antal + 0.5 * interne) / salg, 1)
        ud["ventetid_kilde"] = "skøn"
    if interne:
        ud["interne"] = interne
    return {k: v for k, v in ud.items() if v is not None}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=10_000)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--byg", action="store_true", help="hent intet, flet kun")
    ap.add_argument("--alle", action="store_true", help="hent alle igen, også dem tjekket i denne uge")
    args = ap.parse_args()
    if not args.byg:
        laes = lambda n: json.loads((DATA / n).read_text(encoding="utf-8")) if (DATA / n).exists() else []
        foreninger = [f for f in laes("foreninger.json") if f.get("site") and f.get("i_cvr", True)] + laes("ekstra_sider.json")
        old = laes("venteliste_sider.json") or {}
        today = date.today()
        aktuel = {f["site"] for f in foreninger}
        old = {k: v for k, v in old.items() if k in aktuel}
        todo = [f for f in foreninger if args.alle or f["site"] not in old or (today - date.fromisoformat(old[f["site"]]["tjekket"])).days >= UGE]
        todo = sorted(todo, key=lambda f: (old.get(f["site"]) or {}).get("tjekket", ""))[:args.max]
        grupper = defaultdict(list)
        for f in todo:
            grupper[group_key(f["site"])].append(f)
        print(f"{len(todo)} hjemmesider undersøges for venteliste")

        def arbejd(fs):
            fx = Fetcher()
            for f in fs:
                try:
                    sider = hent(fx, f)
                except Exception as e:  # én hjemmeside må ikke vælte kørslen
                    print(f"  fejl {f['site']}: {e}")
                    continue
                if sider is None:
                    continue  # kunne ikke nås: behold det gamle og prøv igen i morgen
                with _lock:
                    old[f["site"]] = {**(analyse(sider, f["navn"]) or {}), "tjekket": today.isoformat()}

        with ThreadPoolExecutor(args.workers) as ex:
            list(ex.map(arbejd, grupper.values()))
        SIDER.write_text(json.dumps(old, ensure_ascii=False, indent=0), encoding="utf-8")
    byg()


if __name__ == "__main__":
    main()
