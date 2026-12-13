# Tvangsauktioner Overblik

Samler aktuelle tvangsauktioner fra tvangsauktioner.dk, opdateres automatisk hver dag og kan filtreres.

## Filer
- `scraper.py` – henter tvangsauktioner og gemmer dem i `data/auctions.json`
- `kommuner.py` – henter kommunale ejendomme/grunde til salg fra 25 sjællandske kommuners hjemmesider til `data/kommunale.json` (siden `kommunale.html`). Kommunelisten står øverst i filen.
- `foreninger.py` – finder andelsboligforeningernes egne hjemmesider. Foreningerne kommer fra et CVR-udtræk (branche 682020, aktive, Hovedstaden + Sjælland) hentet som XLSX på datacvr.virk.dk og lagt i `data/cvr/` (ikke i git – indeholder private e-mails). Hjemmesider findes via foreningens e-mail-domæne, gættede domæner (ab-navn.dk osv.) og ProBo-sider (navn.probo.dk, max 300 gæt pr. dag). Resultat: `data/foreninger.json`.
- `andelsboliger.py` – gennemgår de fundne hjemmesider dagligt, finder salgssider og vurderer om der er en bolig til salg; markerer sider hvis tekst ændrer sig. Resultat: `data/andelsboliger.json` (siden `andelsboliger.html`).
- Nyt CVR-udtræk: søg på datacvr.virk.dk (branche 682020, virksomhedsstatus aktive, region/kommune), download XLSX (max 3.000 pr. fil) til `data/cvr/` og kør `python foreninger.py`.
- `index.html`, `app.js`, `style.css` – selve hjemmesiden (læser data-filen)
- `.github/workflows/daily.yml` – daglig automatisk kørsel på GitHub

## Kør selv på din computer
1. Åbn en terminal i mappen og kør én gang: `pip install -r requirements.txt`
2. Hent data: `python scraper.py`, `python kommuner.py`, `python foreninger.py` og `python andelsboliger.py` (første gang tager det ca. 4 min; senere kun nye auktioner)
3. Se siden: `python -m http.server 8000` og åbn http://localhost:8000
   (siden kan ikke åbnes ved dobbeltklik på index.html, fordi browseren blokerer indlæsning af data-filen)

## Regler scraperen overholder
Max ét kald hver 2. sekund, tydelig User-Agent, detaljesider hentes kun for nye auktioner, kun fakta og links gemmes (ingen beskrivelser eller billeder kopieres).
