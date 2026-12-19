// Læser data/andelsboliger.json (salgssider på andelsboligforeningernes egne hjemmesider) og viser dem med filtre.
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const fmtNum = (n) => (n == null ? "–" : n.toLocaleString("da-DK"));
const fmtKr = (n) => (n == null ? "–" : n.toLocaleString("da-DK") + " kr.");
const fmtDato = (s) => (s ? new Date(s).toLocaleDateString("da-DK", { day: "numeric", month: "short", year: "numeric" }) : "–");
const today = new Date().toISOString().slice(0, 10);

let all = [];
let lastVisit = null;
try { lastVisit = localStorage.getItem("lastVisitAndelsboliger"); } catch (e) {}

// seneste tidspunkt der skete noget på siden (bolig kom til salg, tekst ændret, eller siden blev fundet)
const sidst = (a) => [a.til_salg_siden, a.aendret, a.foerst_set].filter(Boolean).sort().pop();
const nySidenSidst = (a) => lastVisit && sidst(a) > lastVisit;
const aendretNylig = (a) => a.aendret && a.aendret >= new Date(Date.now() - 14 * 864e5).toISOString().slice(0, 10);

function fillSelect(id, values) {
  const sel = $(id), keep = sel.value;
  sel.querySelectorAll("option:not(:first-child)").forEach((o) => o.remove());
  [...new Set(values.filter(Boolean))].sort((a, b) => a.localeCompare(b, "da")).forEach((v) => {
    const o = document.createElement("option");
    o.value = o.textContent = v;
    sel.appendChild(o);
  });
  sel.value = [...sel.options].some((o) => o.value === keep) ? keep : "";
}

function filtered() {
  const q = $("f-q").value.trim().toLowerCase();
  const st = $("f-status").value, ld = $("f-landsdel").value, by = $("f-by").value;
  const maxPris = parseFloat($("f-pris").value);
  return all.filter((a) => {
    if (!a.paa_sitet) return false;
    if (st === "til salg" && a.status !== "til salg") return false;
    if (st === "aktuelle" && !(a.status === "til salg" || (aendretNylig(a) && a.status !== "ingen"))) return false;
    if (q && !`${a.forening} ${a.titel} ${a.postnr} ${a.by}`.toLowerCase().includes(q)) return false;
    if (ld && a.landsdel !== ld) return false;
    if (by && a.by !== by) return false;
    if (!isNaN(maxPris) && !(a.pris != null && a.pris <= maxPris)) return false;
    if ($("f-sidst").checked && !nySidenSidst(a)) return false;
    return true;
  });
}

function sorted(list) {
  const by = {
    nyest: (a, b) => (sidst(b) || "").localeCompare(sidst(a) || ""),
    by: (a, b) => (a.postnr || "9").localeCompare(b.postnr || "9") || a.forening.localeCompare(b.forening, "da"),
    pris: (a, b) => (a.pris ?? Infinity) - (b.pris ?? Infinity),
  }[$("sort").value];
  return list.sort(by);
}

function status(a) {
  let h = {
    "til salg": '<span class="badge">TIL SALG</span>',
    ingen: '<span class="badge grey">INGEN LIGE NU</span>',
    uklar: '<span class="badge grey">SE SIDEN</span>',
  }[a.status] || "";
  if (aendretNylig(a)) h += '<span class="badge blue" title="Salgssiden har fået ny tekst">ÆNDRET</span>';
  if (nySidenSidst(a)) h += '<span class="badge">NY</span>';
  return h;
}

function render() {
  const list = sorted(filtered());
  $("count").textContent = `${list.length} salgssider`;
  $("rows").innerHTML = list.length ? list.map((a) => `
    <tr>
      <td class="wrap"><a href="${esc(a.url)}" target="_blank" rel="noopener">${esc(a.forening)}</a>
        <div class="muted">${esc(a.titel)} · <a href="${esc(a.site)}" target="_blank" rel="noopener">forside</a></div></td>
      <td>${esc(a.postnr)} ${esc(a.by)}</td>
      <td>${status(a)}</td>
      <td class="r">${fmtKr(a.pris)}</td>
      <td class="r">${fmtNum(a.areal)}</td>
      <td class="r">${fmtNum(a.vaerelser)}</td>
      <td>${fmtDato(sidst(a))}</td>
    </tr>`).join("") : '<tr><td colspan="7" class="empty">Ingen salgssider matcher filtrene. Prøv "Alle salgssider".</td></tr>';
}

// ---------- kort over foreningerne (data/foreninger_kort.json, lavet af geo.py) ----------
let map = null, klynger = null, salgLag = null, punkter = null;
let kortVis = "site";      // "salg" | "site" | "alle"
let kortValgte = [];       // punkter der passer til søgning + valg
let aktiv = null;          // det punkt brugeren har klikket på
let listeLaast = false;    // listen står stille, når kortet flyttes af et klik i listen
const LISTE_MAX = 100;
const SJAELLAND = [[54.62, 11.0], [56.12, 12.65]];  // startudsnit; Bornholm ses med "Vis hele området"
const FARVE = { "til salg": "#e8590c", salgsside: "#b7791f", hjemmeside: "#1f5fbf", cvr: "#98a2b3" };
const ORDEN = { "til salg": 0, salgsside: 1, hjemmeside: 2, cvr: 3 };
const LAGTEKST = { "til salg": "Bolig til salg", salgsside: "Har en salgsside", hjemmeside: "Har en hjemmeside", cvr: "Ingen hjemmeside fundet" };
const lag = (p) => (p.status === "til salg" ? "til salg" : p.status === "uklar" || p.status === "ingen" ? "salgsside" : p.site ? "hjemmeside" : "cvr");
const tilladt = { salg: (p) => lag(p) === "til salg", op: (p) => !!p.op, site: (p) => lag(p) !== "cvr", alle: () => true };
const kortPris = (n) => (n == null ? "Til salg" : n >= 1e6 ? (n / 1e6).toLocaleString("da-DK", { maximumFractionDigits: 2 }) + " mio." : Math.round(n / 1000) + " t.kr.");
const statusTekst = (p) => (p.status === "ingen" ? "Ingen til salg lige nu" : LAGTEKST[lag(p)]);
const fakta = (p) => (lag(p) === "til salg" ? [p.pris && fmtKr(p.pris), p.areal && `${p.areal} m²`].filter(Boolean).join(" · ") : "");

function popup(p) {
  const link = (url, tekst, klasse = "") => `<a class="${klasse}" href="${esc(url)}" target="_blank" rel="noopener">${tekst}</a>`;
  let h = `<strong>${esc(p.navn)}</strong><div>${esc(p.adresse)}${p.ca ? ' <span class="muted">(omtrentlig placering)</span>' : ""}</div>` +
    `<div class="pop-status"><span class="dot" style="background:${FARVE[lag(p)]}"></span> ${statusTekst(p)}</div>`;
  if (fakta(p)) h += `<div class="pop-fakta">${fakta(p)}</div>`;
  if (p.op) h += `<div>Åben venteliste: ${esc(Op.hvordan(p.op))}</div>`;
  h += '<div class="pop-links">';
  if (p.op) h += `<button type="button" class="knap" onclick="Op.find(${p.op.i})">Skriv dig op</button>`;
  if (p.url) h += link(p.url, lag(p) === "til salg" ? "Se boligen" : "Se salgssiden", lag(p) === "til salg" || !p.op ? "knap" : "");
  if (p.site) h += link(p.site, "Foreningens hjemmeside", p.url || p.op ? "" : "knap");
  if (p.cvr) h += link(`https://datacvr.virk.dk/enhed/virksomhed/${p.cvr}`, "Se i CVR");
  return h + "</div>";
}

function lavMarkoer(p) {
  const l = lag(p);
  const m = l === "til salg"
    ? L.marker([p.lat, p.lng], { icon: L.divIcon({ className: "pin", html: `<span>${kortPris(p.pris)}</span>`, iconSize: null }), zIndexOffset: 1000, alt: `${p.navn}: til salg` })
    : L.circleMarker([p.lat, p.lng], { radius: 8, color: "#fff", weight: 2, fillColor: FARVE[l], fillOpacity: 1 });
  m.bindPopup(() => popup(p), { maxWidth: 280, minWidth: 200 }).bindTooltip(esc(p.navn), { direction: "top", offset: [0, l === "til salg" ? -30 : -8] });
  m.on("popupopen", () => { aktiv = p; markerAktiv(); });
  m.on("popupclose", () => { if (aktiv === p) { aktiv = null; markerAktiv(); } });
  return m;
}

const markerAktiv = () => document.querySelectorAll("#k-liste button").forEach((b) => b.classList.toggle("on", punkter[b.dataset.i] === aktiv));

function visHele() {
  if (kortValgte.length) map.fitBounds(kortValgte.map((p) => [p.lat, p.lng]), { padding: [40, 40], maxZoom: 15 });
}

function renderKort(tilpas) {
  if (!map || !punkter) return;
  const ord = $("k-q").value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const fundet = punkter.filter((p) => ord.every((o) => p.tekst.includes(o)));
  document.querySelectorAll(".valg [data-vis]").forEach((b) => {
    b.setAttribute("aria-pressed", b.dataset.vis === kortVis);
    b.querySelector("span").textContent = fmtNum(fundet.filter(tilladt[b.dataset.vis]).length);
  });
  kortValgte = fundet.filter(tilladt[kortVis]);
  map.closePopup();
  klynger.clearLayers();
  salgLag.clearLayers();
  // boliger til salg bliver aldrig gemt i en klynge
  kortValgte.filter((p) => lag(p) === "til salg").forEach((p) => p.m.addTo(salgLag));
  klynger.addLayers(kortValgte.filter((p) => lag(p) !== "til salg").map((p) => p.m));
  listeLaast = false;
  if (tilpas) visHele();
  renderListe();
}

function renderListe() {
  if (!map || !punkter || listeLaast) return;
  const udsnit = map.getBounds();
  const her = kortValgte.filter((p) => udsnit.contains([p.lat, p.lng]))
    .sort((a, b) => ORDEN[lag(a)] - ORDEN[lag(b)] || a.navn.localeCompare(b.navn, "da"));
  const andre = kortValgte.length - her.length;
  $("k-antal").textContent = !kortValgte.length ? "Ingen resultater"
    : `${fmtNum(her.length)} ${her.length === 1 ? "forening" : "foreninger"} i udsnittet`;
  $("k-liste").innerHTML = her.slice(0, LISTE_MAX).map((p) => `
    <button type="button" data-i="${p.i}"><span class="dot" style="background:${FARVE[lag(p)]}"></span>
      <span><b>${esc(p.navn)}</b><small>${esc(p.adresse)}</small>
      <small class="${lag(p) === "til salg" ? "salg" : ""}">${statusTekst(p)}${fakta(p) ? " · " + fakta(p) : ""}${p.op ? " · åben venteliste" : ""}</small></span></button>`).join("")
    + (her.length > LISTE_MAX ? `<p class="muted">Viser de første ${LISTE_MAX}. Zoom ind for at se resten.</p>` : "")
    + (!kortValgte.length ? `<p class="muted">Prøv en anden by eller et postnummer${kortVis === "alle" ? "" : ', eller vælg "Alle foreninger"'}.</p>`
      : !her.length ? `<p class="muted">Der er ${fmtNum(andre)} uden for udsnittet. Tryk "Vis hele området".</p>` : "");
  $("k-liste").scrollTop = 0;
  markerAktiv();
}

function gaaTil(p) {
  listeLaast = true;  // behold listen, så man kan klikke videre til den næste
  $("k-antal").textContent = $("k-antal").textContent.replace("i udsnittet", "på listen");
  if (matchMedia("(max-width: 800px)").matches) $("map").scrollIntoView({ block: "center" });
  if (lag(p) === "til salg") {
    map.setView([p.lat, p.lng], Math.max(map.getZoom(), 15));
    p.m.openPopup();
  } else klynger.zoomToShowLayer(p.m, () => p.m.openPopup());
}

function startKort() {
  map = L.map("map", { renderer: L.canvas({ tolerance: 6 }), zoomControl: false }).setView([55.6, 12.0], 8);
  L.control.zoom({ zoomInTitle: "Zoom ind", zoomOutTitle: "Zoom ud" }).addTo(map);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "&copy; OpenStreetMap-bidragydere" }).addTo(map);
  klynger = L.markerClusterGroup({
    maxClusterRadius: (z) => (z >= 14 ? 25 : 50), showCoverageOnHover: false,
    iconCreateFunction: (c) => {
      const n = c.getChildCount(), str = n < 10 ? 32 : n < 100 ? 38 : 46;
      return L.divIcon({ className: "klynge", html: `<span>${n}</span>`, iconSize: [str, str] });
    },
  }).addTo(map);
  salgLag = L.layerGroup().addTo(map);
  map.on("moveend", renderListe);
  // flytter brugeren selv kortet, følger listen med igen
  ["pointerdown", "wheel", "keydown"].forEach((e) => $("map").addEventListener(e, () => { listeLaast = false; }, { capture: true, passive: true }));

  document.querySelectorAll(".valg [data-vis]").forEach((b) => { b.onclick = () => { kortVis = b.dataset.vis; renderKort(false); }; });
  let vent;
  $("k-q").addEventListener("input", () => { clearTimeout(vent); vent = setTimeout(() => renderKort(true), 250); });
  $("k-hele").onclick = () => { listeLaast = false; visHele(); };
  $("k-liste").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) gaaTil(punkter[b.dataset.i]); });
  let mig = null;
  $("k-mig").onclick = () => { $("k-mig").textContent = "Finder dig ..."; map.locate({ timeout: 10000 }); };
  map.on("locationfound", (e) => {
    $("k-mig").textContent = "Nær mig";
    listeLaast = false;
    if (mig) mig.remove();
    mig = L.marker(e.latlng, { icon: L.divIcon({ className: "mig", iconSize: [18, 18] }), interactive: false }).addTo(map);
    map.setView(e.latlng, 14);
  });
  map.on("locationerror", () => {
    $("k-mig").textContent = "Nær mig";
    $("k-antal").textContent = "Vi kunne ikke finde din placering. Tillad placering i browseren, eller søg på dit postnummer.";
  });
}

// faner: "tabel" (til salg), "op" (ventelister) og "kort"
async function showTab(fane) {
  for (const f of ["tabel", "op", "kort"]) {
    $("view-" + f).hidden = f !== fane;
    $("tab-" + f).classList.toggle("on", f === fane);
  }
  document.body.classList.toggle("kortvisning", fane !== "tabel");  // kort og ventelister har deres egen søgning
  history.replaceState(null, "", { kort: "#kort", op: "#opskrivning" }[fane] || location.pathname + location.search);
  if (fane === "op") return Op.vis();
  if (fane !== "kort") return;
  if (!map) startKort();
  map.invalidateSize();
  if (punkter) return;
  $("k-antal").textContent = "Henter foreninger ...";
  try {
    const [data, lister] = await Promise.all([fetch("data/foreninger_kort.json").then((r) => r.json()), Op.hentLister().catch(() => [])]);
    // åbne ventelister: kobl på foreningens punkt, eller giv den sit eget
    const paa = new Map(data.flatMap((p) => [p.cvr, p.site].filter(Boolean).map((k) => [k, p])));
    lister.filter((f) => f.status === "aaben").forEach((f) => {
      const p = paa.get(f.cvr) || paa.get(f.site);
      if (p) p.op = f;
      else if (f.lat && f.lng) data.push({ navn: f.navn, cvr: f.cvr, adresse: f.adresse, lat: f.lat, lng: f.lng, site: f.site, status: f.site ? "hjemmeside" : "", op: f });
    });
    data.forEach((p, i) => { p.i = i; p.tekst = `${p.navn} ${p.adresse}`.toLowerCase(); p.m = lavMarkoer(p); });
    punkter = data;
  } catch (e) { $("k-antal").textContent = "Kunne ikke hente kortdata. Genindlæs siden for at prøve igen."; return; }
  renderKort(false);
  map.fitBounds(SJAELLAND);
}

async function init() {
  const [data, meta] = await Promise.all([
    fetch("data/andelsboliger.json").then((r) => r.json()),
    fetch("data/andelsboliger_meta.json").then((r) => r.json()).catch(() => null),
  ]);
  all = data;
  if (meta) {
    $("updated").textContent = "Senest opdateret " + new Date(meta.opdateret).toLocaleString("da-DK", { dateStyle: "medium", timeStyle: "short" }) + ".";
    $("coverage").textContent = `${fmtNum(meta.foreninger)} andelsboligforeninger i CVR (Hovedstaden og Sjælland) · ` +
      `${fmtNum(meta.med_hjemmeside)} med fundet hjemmeside · ${fmtNum(meta.med_salgsside)} med en salgsside · ` +
      `${fmtNum(meta.til_salg)} sider med bolig til salg lige nu. Flere hjemmesider findes løbende.`;
  }
  const live = all.filter((a) => a.paa_sitet);
  fillSelect("f-landsdel", live.map((a) => a.landsdel));
  const fillBy = () => fillSelect("f-by", live.filter((a) => !$("f-landsdel").value || a.landsdel === $("f-landsdel").value).map((a) => a.by));
  fillBy();
  $("f-landsdel").addEventListener("input", fillBy);
  document.querySelectorAll(".filters input, .filters select, #sort").forEach((el) => el.addEventListener("input", render));
  ["tabel", "op", "kort"].forEach((f) => { $("tab-" + f).onclick = () => showTab(f); });
  if (location.hash === "#kort") showTab("kort");
  if (location.hash === "#opskrivning") showTab("op");
  $("reset").onclick = () => {
    document.querySelectorAll(".filters input").forEach((i) => (i.type === "checkbox" ? (i.checked = false) : (i.value = "")));
    document.querySelectorAll(".filters select").forEach((s) => (s.value = s.options[0].value));
    fillBy();
    render();
  };
  render();
  try { localStorage.setItem("lastVisitAndelsboliger", today); } catch (e) {}
}
init().catch((e) => { $("count").textContent = "Kunne ikke læse data: " + e.message; });
