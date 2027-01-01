"""Gør kommunale salg forståelige: hvad køber man (jord eller bygning), pænere titel, pris pr. m² og dubletter.

Bruges af kommuner.py hver gang data gemmes, og kan køres alene:
    python kommunal_type.py    # beriger data/kommunale.json igen uden at hente noget
"""
import json
import re
from pathlib import Path

OUT = Path(__file__).parent / "data" / "kommunale.json"

# (nøgle, mønster) - første match vinder. Teksten er titel + beskrivelse + adresse, små bogstaver.
REGLER = [
    ("andet", r"rammeaftale|mæglerbistand|^udleje|udleje til|forpagtning af|til leje\b"),
    ("jord", r"uden byggeret|jordbrug|landbrugsjord|landbrugsareal|plantebælte|regnvand|fællesareal|\bskov\b|naturareal|\beng\b"),
    ("stor", r"storparcel|projektareal|udviklingsmulighed|udvikling(?:en)? af|boligbebyggelse|etagebolig|byggefelt|campus|stor grund"),
    ("erhverv", r"erhverv|industri|business ?park|kontorbyg|kombiterminal|lager"),
    ("bygning", r"parkhus|bygning|ejendommen|\ben ejendom\b|erhvervsejendom|gård\b|gården|bebygget|skolen?\b|villa\b|hus til salg|lejegrunde"),
    ("hus", r"parcelhus|byggegrund|boliggrund|parcelgrund|parceller|udstykning|dobbelt|fritliggende|grund"),
]
JORD = {"hus": "ubebygget", "stor": "ubebygget", "erhverv": "ubebygget", "jord": "ubebygget", "bygning": "bygning"}
KOMMUNE_HALE = re.compile(r"\s*[-–|]\s*[A-ZÆØÅ][\wæøå-]+ Kommune\s*$")


def klassificer(a):
    if a.get("samlet_side"):
        return "oversigt"
    t = " ".join([a.get("titel") or "", a.get("beskrivelse") or "", (a.get("url") or "").rsplit("/", 1)[-1].replace("-", " ")]).lower()
    for noegle, m in REGLER:
        if re.search(m, t):
            return noegle
    areal = a.get("areal") or 0
    return "stor" if areal >= 5000 else "hus" if areal else "bygning"


def titel(a):
    t = KOMMUNE_HALE.sub("", (a.get("titel") or "").strip())
    t = re.sub(r"\s*[-–]\s*SOLGT\s*$", "", t, flags=re.I)
    if len(t) <= 8 and t.isupper() and a.get("beskrivelse"):  # fx "KONTAKT"
        t = a["beskrivelse"].split(". ")[0].strip()
    return t


def pris_m2(a):
    pm = a.get("pris_m2")
    pris = a.get("pris")
    if pm and pm > 5000 and not pris:  # "41.500 kr." er en samlet pris, ikke pr. m²
        return None, pm
    m = re.search(r"(\d{1,3}(?:\.\d{3})*|\d+)\s*kr\.?\s*(?:pr\.?\s*|/\s*)m(?:2|²)", a.get("beskrivelse") or "", re.I)
    if not pm and m:
        pm = int(m.group(1).replace(".", ""))
    return pm, pris


def berig(liste):
    for a in liste:
        a["type"] = klassificer(a)
        a["jord"] = JORD.get(a["type"])
        a["titel_vis"] = titel(a)
        a["pris_m2"], a["pris"] = pris_m2(a)
        a.pop("dublet", None)
    # to forskellige sider med samme overskrift: tilføj beskrivelsen, fx "Byggegrunde i Møllebankerne – Uglebakken"
    ens = {}
    for a in liste:
        ens.setdefault((a["kommune"], a["titel_vis"]), []).append(a)
    for g in ens.values():
        if len(g) > 1 and len({a.get("beskrivelse") for a in g}) == len(g):
            for a in g:
                if a.get("beskrivelse") and len(a["beskrivelse"]) <= 60:
                    a["titel_vis"] += " – " + a["beskrivelse"]
    # dubletter: samme kommune og enten samme areal+pris eller samme titel -> vis kun den med mest tekst
    grupper = {}
    for a in liste:
        if a["type"] == "oversigt" or not a.get("paa_sitet", True):
            continue
        # samme titel tæller kun, hvis arealet også er ens (to grunde kan have samme overskrift)
        noegler = [(a["kommune"], re.sub(r"[^a-zæøå0-9]", "", a["titel_vis"].lower())[:40], a.get("areal"))]
        if a.get("areal"):
            noegler.append((a["kommune"], a["areal"], a.get("pris")))
        for k in noegler:
            grupper.setdefault(k, []).append(a)
    for g in grupper.values():
        if len(g) > 1:
            g.sort(key=lambda a: (-len(a.get("beskrivelse") or ""), a["id"]))
            for a in g[1:]:
                a["dublet"] = True
    return liste


if __name__ == "__main__":
    d = berig(json.loads(OUT.read_text(encoding="utf-8")))
    OUT.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    import collections
    print(collections.Counter(a["type"] for a in d if a.get("paa_sitet") and not a.get("dublet")))
