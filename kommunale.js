// Kommunale salg: hvad kan man købe (jord eller bygning), med filtre og tydelige fakta.
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const tal = (n) => Math.round(n).toLocaleString("da-DK");
const fmtDato = (s) => (s ? new Date(s).toLocaleDateString("da-DK", { day: "numeric", month: "short", year: "numeric" }) : "");
const today = new Date().toISOString().slice(0, 10);
const sikker = (u) => (/^https?:\/\//i.test(u || "") ? u : "");

const TYPER = {
  hus:     { ikon: "🏡", navn: "Grund til eget hus", jord: true,  tekst: "Ubebygget jord, udstykket til ét parcel-, dobbelt- eller rækkehus. Typisk 600–1.500 m²." },
  stor:    { ikon: "🏗️", navn: "Storparcel / projektjord", jord: true, tekst: "Større ubebygget jord til mange boliger. Købes typisk af developere og boligselskaber." },
  erhverv: { ikon: "🏭", navn: "Erhvervsgrund", jord: true, tekst: "Ubebygget jord, hvor der kun må bygges til virksomheder – ikke bolig." },
  jord:    { ikon: "🌾", navn: "Jord uden byggeret", jord: true, tekst: "Jord du kan eje, men ikke bygge bolig på: landbrug, natur, have eller restarealer." },
  bygning: { ikon: "🏠", navn: "Bygning / ejendom", jord: false, tekst: "Der står allerede en bygning på grunden – fx hus, gård, skole eller parkhus." },
};
const EKSTRA = { andet: "Ikke et køb (leje, rammeaftale)", oversigt: "Kommunens oversigtsside" };

let all = [], valgt = "";
let lastVisit = null;
try { lastVisit = localStorage.getItem("lastVisitKommunale"); } catch (e) {}
const udloebet = (a) => a.frist && a.frist < today;
const ny = (a) => a.foerst_set === today || (lastVisit && a.foerst_set > lastVisit);

// Titler af lutter generiske ord ("Ejendomme til salg") er oversigter, ikke et konkret salg
const GENERISK = new Set(("ejendomme ejendom til salg af og udbud aktuelle arealer areal byggegrunde byggegrund grunde grund " +
  "storparceller storparcel parcelhusgrunde parcelhusgrund erhvervsgrunde erhvervsgrund erhvervsejendomme erhvervsejendom " +
  "erhvervsarealer erhvervsareal boliggrunde bygninger mindre kommunale kommunens ledige sælges salgs uden " +
  "byggeret med kontakt se vores t").split(" "));
const generisk = (t) => (t || "").toLowerCase().split(/[^a-zæøå0-9]+/).filter(Boolean).every((w) => GENERISK.has(w));
const oversigt = (a) => a.type === "oversigt" || (generisk(a.titel_vis) && a.pris == null && a.pris_m2 == null && !a.frist && !a.areal);

const samletPris = (a) => a.pris ?? (a.pris_m2 && a.areal ? a.pris_m2 * a.areal : null);
const m2Pris = (a) => a.pris_m2 ?? (a.pris && a.areal ? a.pris / a.areal : null);
function areal(m2) {
  if (!m2) return "";
  return m2 >= 10000 ? `${(m2 / 10000).toLocaleString("da-DK", { maximumFractionDigits: 1 })} ha` : `${tal(m2)} m²`;
}

function basis() {
  const q = $("f-q").value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const ld = $("f-landsdel").value, km = $("f-kommune").value, maks = +$("f-pris").value || 0, min2 = +$("f-m2").value || 0;
  return all.filter((a) => {
    if (!a.paa_sitet || a.dublet) return false;
    if (!$("f-oversigt").checked && oversigt(a)) return false;
    if ($("f-aktiv").checked && (a.status === "solgt" || udloebet(a))) return false;
    if (q.length && !q.every((o) => a.soeg.includes(o))) return false;
    if (ld && a.landsdel !== ld) return false;
    if (km && a.kommune !== km) return false;
    if (maks && !(samletPris(a) != null && samletPris(a) <= maks)) return false;
    if (min2 && !(a.areal >= min2)) return false;
    if ($("f-kendt").checked && samletPris(a) == null && !a.areal) return false;
    if ($("f-nye").checked && !ny(a)) return false;
    return true;
  });
}

function sorter(list) {
  const sidst = (v) => (v == null ? Infinity : v);
  const by = {
    nyest: (a, b) => (b.foerst_set || "").localeCompare(a.foerst_set || "") || a.kommune.localeCompare(b.kommune, "da"),
    pris: (a, b) => sidst(samletPris(a)) - sidst(samletPris(b)),
    m2pris: (a, b) => sidst(m2Pris(a)) - sidst(m2Pris(b)),
    areal: (a, b) => (b.areal || 0) - (a.areal || 0),
    frist: (a, b) => (a.frist || "9").localeCompare(b.frist || "9"),
    kommune: (a, b) => a.kommune.localeCompare(b.kommune, "da") || a.titel_vis.localeCompare(b.titel_vis, "da"),
  }[$("sort").value];
  return list.sort(by);
}

function typeKort(liste) {
  const n = {};
  liste.forEach((a) => (n[a.type] = (n[a.type] || 0) + 1));
  const kort = Object.entries(TYPER).map(([k, t]) => `
    <button type="button" class="ks-type t-${k}" data-type="${k}" aria-pressed="${valgt === k}">
      <span class="ks-ikon" aria-hidden="true">${t.ikon}</span>
      <span class="ks-navn">${t.navn} <b>${n[k] || 0}</b></span>
      <span class="ks-jord">${t.jord ? "Jord" : "Med bygning"}</span>
      <span class="ks-tekst">${t.tekst}</span>
    </button>`);
  const ekstra = Object.keys(EKSTRA).filter((k) => n[k]).map((k) =>
    `<button type="button" class="ks-lille" data-type="${k}" aria-pressed="${valgt === k}">${EKSTRA[k]} (${n[k]})</button>`);
  $("ks-kort").innerHTML = kort.join("") +
    `<div class="ks-ekstra"><button type="button" class="ks-lille" data-type="" aria-pressed="${!valgt}">Alle typer (${liste.length})</button>${ekstra.join("")}</div>`;
}

function frist(a) {
  if (!a.frist) return "";
  const dage = Math.round((new Date(a.frist) - new Date(today)) / 864e5);
  const tekst = dage < 0 ? "udløbet" : dage === 0 ? "i dag" : `om ${dage} dage`;
  return `<span class="op-tal ${dage >= 0 && dage <= 14 ? "ks-haster" : ""}">Budfrist ${fmtDato(a.frist)} · ${tekst}</span>`;
}

function raekke(a) {
  const t = TYPER[a.type], sp = samletPris(a), mp = m2Pris(a);
  const fakta = [];
  if (a.areal) fakta.push(`<span class="op-tal">${areal(a.areal)}</span>`);
  if (sp != null) fakta.push(`<span class="op-tal"><b>${a.pris == null ? "ca. " : ""}${tal(sp)} kr.</b></span>`);
  if (mp != null) fakta.push(`<span class="op-tal">${tal(mp)} kr./m²</span>`);
  if (sp == null && mp == null) fakta.push(`<span class="op-tal muted">Pris: se kommunens side</span>`);
  fakta.push(frist(a));
  const maerker = [ny(a) ? '<span class="badge">NY</span>' : "", a.status === "solgt" ? '<span class="badge grey">SOLGT</span>' : "",
    a.status === "reserveret" ? '<span class="badge grey">RESERVERET</span>' : "",
    a.samlet_side && a.aendret && lastVisit && a.aendret > lastVisit ? '<span class="badge blue">ÆNDRET</span>' : ""].join("");
  const typeTekst = t ? `${t.ikon} ${t.navn} · <i>${t.jord ? "jord" : "med bygning"}</i>` : EKSTRA[a.type] || "";
  return `<li class="ks-r t-${a.type}">
    <div class="op-midt">
      <div class="ks-typelinje">${typeTekst}</div>
      <b class="ks-titel">${esc(a.titel_vis)}</b>${maerker}
      <div class="muted">${esc(a.kommune)} Kommune${a.beskrivelse && !a.titel_vis.includes(a.beskrivelse) ? " · " + esc(a.beskrivelse) : ""}</div>
      <div class="op-fakta">${fakta.join("")}</div>
    </div>
    <div class="op-knapper"><a class="knap" href="${esc(sikker(a.url) || "#")}" target="_blank" rel="noopener">Se hos kommunen</a>
      <span class="muted ks-fundet">Fundet ${fmtDato(a.foerst_set)}</span></div>
  </li>`;
}

function render() {
  const liste = basis();
  typeKort(liste);
  const vis = sorter(valgt ? liste.filter((a) => a.type === valgt) : liste.filter((a) => a.type !== "andet"));
  const navn = valgt ? (TYPER[valgt]?.navn || EKSTRA[valgt]).toLowerCase() : "salg";
  $("count").textContent = `${vis.length} ${vis.length === 1 && !valgt ? "salg" : navn}`;
  $("rows").innerHTML = vis.length ? vis.map(raekke).join("")
    : '<li class="muted ks-tom">Ingen salg passer. Prøv en anden type, fjern prisgrænsen eller slå "Skjul solgte" fra.</li>';
}

function fyld(id, values) {
  [...new Set(values.filter(Boolean))].sort((a, b) => a.localeCompare(b, "da")).forEach((v) => {
    const o = document.createElement("option");
    o.value = o.textContent = v;
    $(id).appendChild(o);
  });
}

async function init() {
  const [data, meta] = await Promise.all([
    fetch("data/kommunale.json").then((r) => r.json()),
    fetch("data/kommunale_meta.json").then((r) => r.json()).catch(() => null),
  ]);
  all = data.map((a) => ({ ...a, type: a.type || (a.samlet_side ? "oversigt" : "bygning"), titel_vis: a.titel_vis || a.titel }));
  all.forEach((a) => (a.soeg = `${a.titel_vis} ${a.beskrivelse} ${a.kommune} ${TYPER[a.type]?.navn || ""}`.toLowerCase()));
  if (meta) {
    $("updated").textContent = "Senest opdateret " + new Date(meta.opdateret).toLocaleString("da-DK", { dateStyle: "medium", timeStyle: "short" }) + ".";
    $("coverage").textContent = `Dækker ${meta.kommuner.length} kommuner: ${meta.kommuner.join(", ")}.` +
      (meta.fejlede && meta.fejlede.length ? ` Kunne ikke hentes ved seneste opdatering (viser tidligere data): ${meta.fejlede.join(", ")}.` : "");
  }
  const live = all.filter((a) => a.paa_sitet);
  fyld("f-landsdel", live.map((a) => a.landsdel));
  fyld("f-kommune", live.map((a) => a.kommune));
  valgt = new URLSearchParams(location.search).get("type") || "";
  document.querySelectorAll(".filters input, .filters select, #sort").forEach((el) => el.addEventListener("input", render));
  $("ks-kort").addEventListener("click", (e) => {
    const b = e.target.closest("[data-type]");
    if (!b) return;
    valgt = valgt === b.dataset.type ? "" : b.dataset.type;
    history.replaceState(null, "", valgt ? `?type=${valgt}` : location.pathname);
    render();
  });
  $("reset").onclick = () => {
    document.querySelectorAll(".filters input").forEach((i) => (i.type === "checkbox" ? (i.checked = i.id === "f-aktiv") : (i.value = "")));
    document.querySelectorAll(".filters select").forEach((s) => (s.value = ""));
    valgt = ""; history.replaceState(null, "", location.pathname);
    render();
  };
  render();
  try { localStorage.setItem("lastVisitKommunale", today); } catch (e) {}
}
init().catch((e) => { $("count").textContent = "Kunne ikke læse data: " + e.message; });
