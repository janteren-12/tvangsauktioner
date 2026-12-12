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
let map = null, kortLag = null, punkter = null, kortTilpasset = false;
const FARVE = { "til salg": "#e8590c", salgsside: "#f2a93b", hjemmeside: "#1f5fbf", cvr: "#98a2b3" };
const lag = (p) => (p.status === "til salg" ? "til salg" : p.status === "uklar" || p.status === "ingen" ? "salgsside" : p.site ? "hjemmeside" : "cvr");
const STATUSTEKST = { "til salg": "Bolig til salg", uklar: "Har en salgsside", ingen: "Salgsside: ingen til salg lige nu" };

function popup(p) {
  let h = `<strong>${esc(p.navn)}</strong><br>${esc(p.adresse)}`;
  if (p.ca) h += ' <span class="muted">(omtrentlig placering)</span>';
  if (STATUSTEKST[p.status]) {
    h += `<br><b>${STATUSTEKST[p.status]}</b>`;
    if (p.pris) h += ` · ${fmtKr(p.pris)}`;
    if (p.areal) h += ` · ${p.areal} m²`;
    if (p.url) h += `<br><a href="${esc(p.url)}" target="_blank" rel="noopener">Se salgssiden ↗</a>`;
  }
  if (p.site) h += `<br><a href="${esc(p.site)}" target="_blank" rel="noopener">Foreningens hjemmeside ↗</a>`;
  if (p.cvr) h += `<br><a href="https://datacvr.virk.dk/enhed/virksomhed/${esc(p.cvr)}" target="_blank" rel="noopener">CVR ${esc(p.cvr)} ↗</a>`;
  return h;
}

function renderKort() {
  if (!map || !punkter) return;
  const vis = new Set([...document.querySelectorAll(".legend input:checked")].map((i) => i.dataset.lag));
  const q = $("f-q").value.trim().toLowerCase();
  kortLag.clearLayers();
  const valgt = punkter.filter((p) => vis.has(lag(p)) && (!q || `${p.navn} ${p.adresse}`.toLowerCase().includes(q)));
  // vigtigste øverst: tegn de grå først og 'til salg' sidst
  const orden = { cvr: 0, hjemmeside: 1, salgsside: 2, "til salg": 3 };
  valgt.sort((a, b) => orden[lag(a)] - orden[lag(b)]).forEach((p) => {
    const l = lag(p);
    L.circleMarker([p.lat, p.lng], {
      radius: l === "til salg" ? 9 : l === "salgsside" ? 6 : 5, color: "#fff", weight: 1,
      fillColor: FARVE[l], fillOpacity: 0.9,
    }).bindPopup(popup(p)).bindTooltip(p.navn).addTo(kortLag);
  });
  $("kort-count").textContent = `${valgt.length} foreninger vist`;
  if (q && valgt.length) map.fitBounds(valgt.map((p) => [p.lat, p.lng]), { padding: [30, 30], maxZoom: 15 });
  else if (!kortTilpasset && valgt.length) { map.fitBounds(valgt.map((p) => [p.lat, p.lng]), { padding: [20, 20] }); kortTilpasset = true; }
}

async function showTab(kort) {
  $("view-tabel").hidden = kort;
  $("view-kort").hidden = !kort;
  $("tab-tabel").classList.toggle("on", !kort);
  $("tab-kort").classList.toggle("on", kort);
  document.body.classList.toggle("kortvisning", kort);  // på kortet gælder kun søgefeltet
  history.replaceState(null, "", kort ? "#kort" : location.pathname + location.search);
  if (!kort) return;
  if (!map) {
    map = L.map("map", { preferCanvas: true }).setView([55.6, 12.0], 8);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "&copy; OpenStreetMap-bidragydere" }).addTo(map);
    kortLag = L.layerGroup().addTo(map);
    document.querySelectorAll(".legend input").forEach((i) => i.addEventListener("input", renderKort));
  }
  if (!punkter) {
    $("kort-count").textContent = "Henter foreninger ...";
    try { punkter = await fetch("data/foreninger_kort.json").then((r) => r.json()); }
    catch (e) { $("kort-count").textContent = "Kunne ikke hente kortdata."; return; }
  }
  setTimeout(() => { map.invalidateSize(); renderKort(); }, 50);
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
  $("f-q").addEventListener("input", renderKort);
  $("tab-tabel").onclick = () => showTab(false);
  $("tab-kort").onclick = () => showTab(true);
  if (location.hash === "#kort") showTab(true);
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
