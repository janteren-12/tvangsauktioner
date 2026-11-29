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
