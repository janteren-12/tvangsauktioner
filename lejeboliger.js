// Almene lejeboliger (data/lejeboliger.json, lavet af lejeboliger.py ud fra DanmarkBolig.dk).
// "Mine" (udlejere man har skrevet sig op hos) ligger kun i browserens localStorage.
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const tal = (n) => (n == null ? "–" : n.toLocaleString("da-DK"));
const spaend = (a, b, f = tal) => (a == null ? "–" : a === b || b == null ? f(a) : `${f(a)}–${f(b)}`);
const sikker = (u) => (/^https?:\/\//i.test(u || "") ? u : null);
const vaert = (u) => { try { return new URL(u).hostname.replace(/^www\./, ""); } catch (e) { return ""; } };
const TYPENAVN = { familie: "Familiebolig", ungdom: "Ungdomsbolig", aeldre: "Ældrebolig", senior: "Seniorbolig", andet: "Andet" };
const PR_SIDE = 40;

let priv = [], afd = [], typer = [], navne = [], vis = "afd", antalVist = PR_SIDE, map, klynger, synlige = [];
const hentLS = (n, d) => { try { return JSON.parse(localStorage.getItem(n)) ?? d; } catch (e) { return d; } };
let mine = hentLS("lejeMine", {});

function omraade(nr) {
  const n = +nr;
  if (n <= 2000) return "kbh";
  return [2100, 2150, 2200, 2300, 2400, 2450, 2500, 2700, 2720].includes(n) ? "kbh" : "omegn";
}

// ---------- filtrering: en afdeling vises, hvis mindst én af dens lejlighedstyper passer ----------
function filtre() {
  return {
    ord: $("lb-q").value.trim().toLowerCase().split(/\s+/).filter(Boolean),
    type: $("lb-type").value, leje: +$("lb-leje").value || null, vaer: +$("lb-vaer").value || null,
    m2: +$("lb-m2").value || null, omr: $("lb-omr").value, ledig: $("lb-ledig").checked,
  };
}
function passer(t, f) {
  return (!f.type || navne[t[1]] === f.type) && (!f.leje || (t[4] ?? 1e9) <= f.leje) && (!f.vaer || (t[2] ?? 0) >= f.vaer)
    && (!f.m2 || (t[3] ?? 0) >= f.m2) && (!f.ledig || t[7] > 0);
}
function beregn() {
  const f = filtre();
  const res = [];
  for (const a of afd) {
    if (f.omr && a.omr !== f.omr) continue;
    if (f.ord.length && !f.ord.every((o) => a.tekst.includes(o))) continue;
    const ts = a.typer.filter((t) => passer(t, f));
    if (!ts.length) continue;
    const leje = ts.map((t) => t[4]).filter((x) => x != null), m2 = ts.map((t) => t[3]).filter(Boolean), v = ts.map((t) => t[2]).filter(Boolean);
    res.push({ a, ts, lejeMin: leje.length ? Math.min(...leje) : null, lejeMax: Math.max(...ts.map((t) => t[5] ?? t[4] ?? 0)) || null,
      m2Min: m2.length ? Math.min(...m2) : null, m2Max: m2.length ? Math.max(...m2) : null, vMin: v.length ? Math.min(...v) : null, vMax: v.length ? Math.max(...v) : null,
      antal: ts.reduce((s, t) => s + (t[6] || 0), 0), ledige: ts.reduce((s, t) => s + (t[7] || 0), 0),
      m2pris: Math.min(...ts.filter((t) => t[4] && t[3]).map((t) => t[4] / t[3]), 1e9), lukket: ts.every((t) => t[8]) });
  }
  const sort = {
    leje: (x, y) => (x.lejeMin ?? 1e9) - (y.lejeMin ?? 1e9),
    antal: (x, y) => y.antal - x.antal,
    m2pris: (x, y) => x.m2pris - y.m2pris,
    nr: (x, y) => x.a.postnr.localeCompare(y.a.postnr) || x.a.vej.localeCompare(y.a.vej, "da"),
  }[$("lb-sort").value];
  return res.sort((x, y) => (y.ledige > 0) - (x.ledige > 0) || sort(x, y));
}

// ---------- visning ----------
function knapper(r) {
  const a = r.a, link = sikker(a.opskriv) || sikker(a.web), dbu = `https://danmarkbolig.dk/da/lejlighedtype/${r.ts[0][9]}/x/`;
  const udl = a.udlejer || "udlejer";
  return `<div class="op-knapper">` +
    (link ? `<a class="knap" href="${esc(link)}" target="_blank" rel="noopener">Skriv mig op hos ${esc(udl)}</a>` : "") +
    `<a class="knap lys" href="${esc(dbu)}" target="_blank" rel="noopener">Se på DanmarkBolig</a></div>`;
}
function fakta(r) {
  const d = [];
  if (r.ledige) d.push(`<span class="op-tal op-kort">${tal(r.ledige)} ledig${r.ledige > 1 ? "e" : ""} nu</span>`);
  d.push(`<span class="op-tal">${spaend(r.lejeMin, r.lejeMax)} kr./md.</span>`);
  if (r.a.forbrug) d.push(`<span class="op-tal" title="Forbrug (varme, vand mv.) for en af boligerne">+ ca. ${tal(r.a.forbrug)} kr. forbrug</span>`);
  if (r.vMin) d.push(`<span class="op-tal">${spaend(r.vMin, r.vMax)} vær.</span>`);
  if (r.m2Min) d.push(`<span class="op-tal">${spaend(r.m2Min, r.m2Max)} m²</span>`);
  d.push(`<span class="op-tal">${tal(r.antal)} boliger</span>`);
  if (r.a.indskud) d.push(`<span class="op-tal" title="Indskud for en af boligerne">Indskud ca. ${tal(r.a.indskud)} kr.</span>`);
  if (r.lukket) d.push(`<span class="op-tal op-lang">Lukket for opskrivning</span>`);
  return `<div class="op-fakta">${d.join("")}</div>`;
}
function navnFor(a) { return a.afdeling || a.vej; }

function renderAfd(res) {
  $("lb-antal").textContent = `${tal(res.length)} afdelinger${res.length ? ` · ${tal(res.reduce((s, r) => s + r.antal, 0))} boliger` : ""}`;
  $("lb-liste").innerHTML = res.slice(0, antalVist).map((r, i) => `<div class="k-raekke lb-r" data-i="${i}">
      <div class="k-navn">${esc(navnFor(r.a))}</div>
      <div class="muted">${esc(r.a.adresse || `${r.a.vej}, ${r.a.postnr} ${r.a.by}`)}${r.a.udlejer ? " · " + esc(r.a.udlejer) : ""}</div>
      ${fakta(r)}${knapper(r)}</div>`).join("") +
    (res.length > antalVist ? `<button id="lb-flere" type="button">Vis flere (${tal(res.length - antalVist)} mere)</button>` : "");
  if (res.length > antalVist) $("lb-flere").onclick = () => { antalVist += PR_SIDE; render(); };
  if (!map) return;
  klynger.clearLayers();
  klynger.addLayers(res.filter((r) => r.a.lat && r.a.lng).map((r) => L.circleMarker([r.a.lat, r.a.lng], {
    radius: r.ledige ? 8 : 6, color: "#fff", weight: 1.5, fillColor: r.ledige ? "#12805c" : "#1f5fbf", fillOpacity: .9,
  }).bindPopup(() => `<b>${esc(navnFor(r.a))}</b><div>${esc(r.a.adresse || r.a.vej + ", " + r.a.postnr + " " + r.a.by)}</div>
      <div class="muted">${esc(r.a.udlejer || "")}</div>${fakta(r)}${knapper(r)}`, { maxWidth: 320 })));
}

function udlejere(res) {
  const g = new Map();
  for (const r of res) {
    const navn = r.a.udlejer || "Udlejer ikke hentet endnu";
    const x = g.get(navn) || { navn, kendt: !!r.a.udlejer, afd: 0, antal: 0, ledige: 0, lejeMin: null, links: new Map(), byer: new Set() };
    x.afd++; x.antal += r.antal; x.ledige += r.ledige; x.byer.add(r.a.by);
    if (r.lejeMin != null) x.lejeMin = x.lejeMin == null ? r.lejeMin : Math.min(x.lejeMin, r.lejeMin);
    const l = sikker(r.a.opskriv) || sikker(r.a.web);
    if (l) x.links.set(vaert(l), (x.links.get(vaert(l)) || 0) + 1);
    if (!x.web && sikker(r.a.web)) x.web = r.a.web;
    if (!x.eks && sikker(r.a.opskriv)) x.eks = r.a.opskriv;
    g.set(navn, x);
  }
  return [...g.values()].sort((a, b) => b.kendt - a.kendt || b.ledige - a.ledige || b.antal - a.antal);
}
function udlRaekke(x) {
  const site = x.web || (x.links.size ? "https://" + [...x.links.entries()].sort((a, b) => b[1] - a[1])[0][0] : null);
  const min = mine[x.navn];
  return `<li><div class="op-midt"><b>${esc(x.navn)}</b>
      <div class="muted">${[...x.byer].slice(0, 6).map(esc).join(", ")}${x.byer.size > 6 ? " m.fl." : ""}</div>
      <div class="op-fakta"><span class="op-tal">${tal(x.afd)} afdelinger der passer</span><span class="op-tal">${tal(x.antal)} boliger</span>
      ${x.lejeMin != null ? `<span class="op-tal">fra ${tal(x.lejeMin)} kr./md.</span>` : ""}${x.ledige ? `<span class="op-tal op-kort">${tal(x.ledige)} ledige nu</span>` : ""}</div>
      <div class="muted">Hos de fleste udlejere skriver du dig op én gang og vælger så afdelinger. Tjek gebyret på deres side.</div></div>
    <div class="op-knapper">${!x.kendt ? "" : min ? `<span class="op-ja">Skrevet op ${new Date(min).toLocaleDateString("da-DK")}</span><button type="button" data-fjern="${esc(x.navn)}">Fjern</button>`
      : `${site ? `<a class="knap" href="${esc(sikker(x.eks) || site)}" target="_blank" rel="noopener">Gå til opskrivning</a>` : ""}<button type="button" data-min="${esc(x.navn)}">Jeg er skrevet op</button>`}</div></li>`;
}

function privat() {
  const f = filtre();
  return priv.filter((b) => (!f.omr || omraade(b.postnr) === f.omr) && (!f.ord.length || f.ord.every((o) => b.tekst.includes(o)))
    && (!f.leje || (b.leje ?? 1e9) <= f.leje) && (!f.vaer || (b.vaerelser ?? 0) >= f.vaer) && (!f.m2 || (b.m2 ?? 0) >= f.m2)
    && (f.type !== "ungdom" || /studie|ungdom/i.test(b.type + " " + b.maerke)) && (f.type !== "familie" || !/studie|ungdom/i.test(b.type + " " + b.maerke)))
    .sort((a, b) => (a.leje ?? 1e9) - (b.leje ?? 1e9));
}
function privRaekke(b) {
  const d = [`<span class="op-tal">${tal(b.leje)} kr./md.</span>`];
  if (b.vaerelser) d.push(`<span class="op-tal">${b.vaerelser} vær.</span>`);
  if (b.m2) d.push(`<span class="op-tal">${b.m2} m²</span>`);
  if (b.ledig_fra) d.push(`<span class="op-tal op-kort">Ledig ${esc(b.ledig_fra)}</span>`);
  if (b.maerke && b.maerke !== b.type) d.push(`<span class="op-tal">${esc(b.maerke)}</span>`);
  return `<li><div class="op-midt"><b>${esc(b.adresse)}</b><div class="muted">${esc(b.postnr)} ${esc(b.by)} · ${esc(b.type || "Lejebolig")} · ${esc(b.udlejer)}</div>
    <div class="op-fakta">${d.join("")}</div></div><div class="op-knapper"><a class="knap" href="${esc(sikker(b.url) || "#")}" target="_blank" rel="noopener">Se og søg hos ${esc(b.udlejer)}</a></div></li>`;
}

function render() {
  const res = beregn(), pv = privat();
  synlige = res;
  const udl = udlejere(res);
  document.querySelectorAll("[data-lb]").forEach((b) => {
    b.setAttribute("aria-pressed", b.dataset.lb === vis);
    b.querySelector("span").textContent = tal({ afd: res.length, udl: udl.length, priv: pv.length, mine: Object.keys(mine).length }[b.dataset.lb]);
  });
  $("lb-afd").hidden = vis !== "afd"; $("lb-udl").hidden = vis !== "udl"; $("lb-mine").hidden = vis !== "mine"; $("lb-priv").hidden = vis !== "priv";
  if (vis === "priv") $("lb-priv-liste").innerHTML = pv.length ? pv.map(privRaekke).join("") : `<li class="muted">Ingen ledige private lejeboliger passer til søgningen.</li>`;
  $("lb-status").textContent = !res.length ? "Ingen afdelinger passer. Prøv højere husleje, færre værelser eller hele området." : "";
  if (vis === "afd") { renderAfd(res); map && map.invalidateSize(); }
  if (vis === "udl") $("lb-udl-liste").innerHTML = udl.map(udlRaekke).join("");
  if (vis === "mine") {
    const alle = udlejere(afd.map((a) => ({ a, ts: a.typer, antal: 0, ledige: 0, lejeMin: null })));
    const m = alle.filter((x) => mine[x.navn]);
    $("lb-mine-liste").innerHTML = m.length ? m.map(udlRaekke).join("") : `<li class="muted">Her samles de udlejere, du har skrevet dig op hos. Tryk "Jeg er skrevet op" under "Hvor skriver jeg mig op?".</li>`;
  }
}

function startKort() {
  map = L.map("lb-map", { renderer: L.canvas({ tolerance: 6 }) }).setView([55.68, 12.4], 9);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "&copy; OpenStreetMap-bidragydere" }).addTo(map);
  klynger = L.markerClusterGroup({
    chunkedLoading: true, showCoverageOnHover: false, maxClusterRadius: (z) => (z >= 14 ? 25 : 50),
    iconCreateFunction: (c) => {
      const n = c.getChildCount(), str = n < 10 ? 32 : n < 100 ? 38 : 46;
      return L.divIcon({ className: "klynge", html: `<span>${n}</span>`, iconSize: [str, str] });
    },
  });
  map.addLayer(klynger);
}

async function start() {
  const [d, p] = await Promise.all([fetch("data/lejeboliger.json").then((r) => r.json()),
    fetch("data/private_lejeboliger.json").then((r) => (r.ok ? r.json() : { boliger: [] })).catch(() => ({ boliger: [] }))]);
  priv = p.boliger;
  priv.forEach((b) => { b.tekst = [b.adresse, b.postnr, b.by, b.udlejer, b.type].join(" ").toLowerCase(); });
  navne = d.typer_navne; afd = d.afdelinger; typer = d.typer;
  afd.forEach((a) => { a.typer = []; a.omr = omraade(a.postnr); a.tekst = [a.vej, a.postnr, a.by, a.udlejer, a.afdeling, a.adresse].join(" ").toLowerCase(); });
  for (const t of typer) afd[t[0]].typer.push(t);
  $("lb-opd").textContent = `Senest opdateret ${new Date(d.opdateret).toLocaleDateString("da-DK", { day: "numeric", month: "short", year: "numeric" })}.`;
  startKort();
  let vent;
  const igen = () => { clearTimeout(vent); vent = setTimeout(() => { antalVist = PR_SIDE; render(); }, 200); };
  document.querySelectorAll(".lb-filtre input, .lb-filtre select, #lb-sort").forEach((el) => el.addEventListener("input", igen));
  document.querySelectorAll("[data-lb]").forEach((b) => { b.onclick = () => { vis = b.dataset.lb; render(); }; });
  $("lb-liste").addEventListener("click", (e) => {
    const r = e.target.closest(".lb-r");
    if (!r || e.target.closest("a")) return;
    const x = synlige[r.dataset.i];
    if (x.a.lat) map.setView([x.a.lat, x.a.lng], 15);
  });
  for (const id of ["lb-udl-liste", "lb-mine-liste"]) $(id).addEventListener("click", (e) => {
    const b = e.target.closest("[data-min],[data-fjern]");
    if (!b) return;
    if (b.dataset.min) mine[b.dataset.min] = new Date().toISOString().slice(0, 10); else delete mine[b.dataset.fjern];
    try { localStorage.setItem("lejeMine", JSON.stringify(mine)); } catch (err) {}
    render();
  });
  render();
}
start().catch(() => { $("lb-status").textContent = "Kunne ikke hente boligerne. Genindlæs siden for at prøve igen."; });
