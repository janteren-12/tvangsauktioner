// "Skriv dig op": ventelister hos andelsboligforeningerne (data/venteliste.json, lavet af venteliste.py).
// Brugerens oplysninger og opskrivninger ligger kun i browserens localStorage. Siden sender aldrig noget selv.
// Bruger $, esc, fmtKr, fmtNum, fmtDato og fillSelect fra andelsboliger.js (kaldes først, når begge filer er indlæst).
const Op = (() => {
  const PR_SIDE = 40, AUTO_ANTAL = 10;
  let lister = null, vis = "aaben", antalVist = PR_SIDE, venter = null, aktuel = null;

  const hent = (n, ellers) => { try { return JSON.parse(localStorage.getItem(n)) ?? ellers; } catch (e) { return ellers; } };
  const gem = (n, v) => { try { localStorage.setItem(n, JSON.stringify(v)); } catch (e) {} };
  let mig = hent("opMig", null), mine = hent("opMine", {}), valgt = new Set(hent("opValgt", [])), koe = hent("opKoe", null);
  let mailVia = hent("opMailVia", "gmail"), lukkede = hent("opLukket", {});

  const id = (f) => f.cvr || f.link || f.site || f.navn;
  const sikker = (u) => (/^https?:\/\//i.test(u || "") ? u : "#");
  const udbyder = (u) => (/waitly/i.test(u) ? "Waitly" : /flatr/i.test(u) ? "Flatr" : /dabea/i.test(u) ? "DABEA" : "online-formular");
  const HVORFOR = {
    lukket: "Ventelisten er lukket eller fyldt",
    anbefaling: "Kræver, at en andelshaver indstiller dig",
    ingen: "Har ingen venteliste – andelshaverne sælger selv",
    uklar: "Nævner venteliste, men ikke hvordan man kommer på den",
  };

  // ---------- nøgletal ----------
  const mio = (n) => (n >= 1e6 ? `${(n / 1e6).toLocaleString("da-DK", { maximumFractionDigits: 2 })} mio.` : `${Math.round(n / 1000).toLocaleString("da-DK")}.000 kr.`);
  const spaend = (a, b, f) => (a == null ? null : b == null || a === b ? f(a) : `${f(a)}–${f(b)}`);
  const budget = () => (mig?.pris ? +mig.pris : null);
  const overBudget = (f) => budget() && f.pris_min && f.pris_min > budget();

  function ventetid(f) {
    const a = f.ventetid_aar;
    if (a == null) return null;
    const tekst = f.ventetid_kilde === "foreningen"
      ? `ca. ${a.toLocaleString("da-DK")} år`
      : a < 1 ? "under 1 år" : a < 3 ? "1–3 år" : a < 6 ? "3–6 år" : a < 10 ? "6–10 år" : "over 10 år";
    const forklar = f.ventetid_kilde === "foreningen"
      ? "Oplyst af foreningen selv"
      : `Skøn: ${fmtNum(f.antal)} aktive på listen${f.interne ? ` plus ${fmtNum(f.interne)} på interne lister, der går forud` : ""}, ` +
        (f.salg_aar ? `ca. ${f.salg_aar.toLocaleString("da-DK")} salg om året (oplyst af foreningen)` : `ca. ${Math.max(f.enheder * 0.07, 0.5).toLocaleString("da-DK", { maximumFractionDigits: 1 })} salg om året ud fra ${fmtNum(f.enheder)} boliger`) +
        ". Mange på listen siger nej tak, så det går ofte hurtigere.";
    return { tekst, forklar, klasse: a < 3 ? "kort" : a < 8 ? "mellem" : "lang", skoen: f.ventetid_kilde !== "foreningen" };
  }

  function fakta(f) {
    const v = ventetid(f), dele = [];
    if (v) dele.push(`<span class="op-tal op-${v.klasse}" title="${esc(v.forklar)}">Ventetid ${v.skoen ? "skønnet " : ""}${esc(v.tekst)}</span>`);
    const pris = spaend(f.pris_min, f.pris_max, mio);
    if (pris) dele.push(`<span class="op-tal${overBudget(f) ? " op-over" : ""}" title="${overBudget(f) ? "Over din højeste pris" : "Pris for en andel"}">${esc(pris)}</span>`);
    const afgift = spaend(f.afgift_min, f.afgift_max, (n) => n.toLocaleString("da-DK"));
    if (afgift) dele.push(`<span class="op-tal" title="Boligafgift om måneden">${esc(afgift)} kr./md.</span>`);
    const m2 = spaend(f.m2_min, f.m2_max, String);
    if (m2) dele.push(`<span class="op-tal">${esc(m2)} m²</span>`);
    if (f.enheder) dele.push(`<span class="op-tal">${fmtNum(f.enheder)} boliger</span>`);
    if (f.antal != null) dele.push(`<span class="op-tal">${fmtNum(f.antal)} på listen</span>`);
    if (f.gebyr === 0) dele.push(`<span class="op-tal">Gratis</span>`);
    else if (f.gebyr) dele.push(`<span class="op-tal">Gebyr ${fmtNum(f.gebyr)} kr.${f.aarlig ? "/år" : ""}</span>`);
    return dele.length ? `<div class="op-fakta">${dele.join("")}</div>` : "";
  }

  function hvordan(f) {
    if (f.status !== "aaben") return HVORFOR[f.status];
    const dele = [{ online: `Tilmelding hos ${udbyder(f.link)}`, formular: "Formular på foreningens side", mail: "Vi skriver mailen for dig", side: "Se på foreningens side, hvordan man gør" }[f.metode]];
    const v = ventetid(f);
    if (v) dele.push(`ventetid ${v.skoen ? "skønnet " : ""}${v.tekst}`);
    if (f.pris_min) dele.push(spaend(f.pris_min, f.pris_max, mio));
    if (f.antal != null) dele.push(`${fmtNum(f.antal)} på listen`);
    return dele.join(" · ");
  }

  // ---------- brugerens oplysninger ----------
  const vi = () => /\sog\s|&|,/.test(mig?.navn || "");
  function oplysninger() {
    if (!mig) return "";
    return [["Navn", mig.navn], ["Adresse", [mig.adresse, mig.postby].filter(Boolean).join(", ")], ["Telefon", mig.telefon], ["E-mail", mig.email],
      ["Fødselsdato", mig.fodselsdato && fmtDato(mig.fodselsdato)], ["Antal personer", mig.personer],
      ["Ønske", [mig.vaerelser && `mindst ${mig.vaerelser} værelser`, mig.pris && `højst ${fmtKr(+mig.pris)}`].filter(Boolean).join(", ")]]
      .filter(([, v]) => v).map(([k, v]) => `${k}: ${v}`).join("\n");
  }

  function visMig(ret) {
    const f = $("op-mig");
    f.hidden = !!mig && !ret;
    $("op-mig-kort").hidden = !mig || !!ret;
    if (mig) {
      for (const [k, v] of Object.entries(mig)) if (f.elements[k]) f.elements[k].value = v;
      $("op-mig-tekst").innerHTML = `<b>${esc(mig.navn)}</b> <span class="muted">${esc([mig.email, mig.telefon, mig.pris && "højst " + mio(+mig.pris)].filter(Boolean).join(" · "))}</span>`;
      $("op-bm").href = bogmaerke();
    }
  }

  async function kopier(tekst, knap) {
    const foer = knap.textContent;
    try { await navigator.clipboard.writeText(tekst); knap.textContent = "Kopieret"; }
    catch (e) { knap.textContent = "Kunne ikke kopiere"; }
    setTimeout(() => { knap.textContent = foer; }, 1200);
  }

  // Bogmærke, der udfylder tilmeldingsformularer (Waitly og foreningernes egne) med brugerens oplysninger.
  // Oplysningerne ligger i selve bogmærket i brugerens egen browser. Det udfylder kun – brugeren trykker selv tilmeld.
  function bogmaerke() {
    const forste = (mig.navn || "").split(/\s+og\s+|\s*&\s*|,\s*/)[0].trim().split(/\s+/);
    const pb = (mig.postby || "").match(/(\d{4})\s*(.*)/) || [];
    const d = { fornavn: forste.slice(0, -1).join(" ") || forste[0], efternavn: forste.length > 1 ? forste.at(-1) : "", navn: forste.join(" "),
      email: mig.email, tlf: (mig.telefon || "").replace(/\s+/g, ""), adr: mig.adresse, postnr: pb[1] || "", by: pb[2] || "",
      fdato: mig.fodselsdato || "", personer: mig.personer || "", om: mig.om || "" };
    const kode = `(function(d){var R=[["email",/e-?mail/],["tlf",/tel|phone|mobil/],["fornavn",/first|fornavn|given/],["efternavn",/last|efternavn|surname|family/],` +
      `["postnr",/zip|postal|post.?n|postcode/],["by",/city|\\bby\\b|town|bynavn/],["adr",/address|adresse|street|vejnavn/],["fdato",/birth|f.dsel/],` +
      `["personer",/persons|personer|husstand|household/],["navn",/name|navn/]],n=0;` +
      `function k(e){var l=e.labels&&e.labels[0]?e.labels[0].textContent:"";return[e.name,e.id,e.placeholder,e.autocomplete,e.getAttribute("aria-label"),l].join(" ").toLowerCase()}` +
      `function s(e,v){if(!v||e.value)return;var p=e.tagName=="TEXTAREA"?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;` +
      `Object.getOwnPropertyDescriptor(p,"value").set.call(e,v);e.dispatchEvent(new Event("input",{bubbles:true}));e.dispatchEvent(new Event("change",{bubbles:true}));` +
      `e.style.outline="3px solid #12805c";n++}` +
      `var D=[document];for(var i=0;i<frames.length;i++){try{D.push(frames[i].document)}catch(x){}}` +
      `D.forEach(function(o){o.querySelectorAll("input,textarea").forEach(function(e){if(/hidden|checkbox|radio|submit|button|password|file/.test(e.type)||e.disabled||e.readOnly)return;` +
      `var t=k(e);if(/company|firma|forening|user|search|s.g|kode/.test(t)&&!/e-?mail/.test(t))return;` +
      `if(e.tagName=="TEXTAREA"){s(e,d.om);return}if(e.type=="email")return s(e,d.email);if(e.type=="tel")return s(e,d.tlf);` +
      `for(var j=0;j<R.length;j++)if(R[j][1].test(t)){s(e,d[R[j][0]]);return}})});` +
      `var b=document.createElement("div");b.textContent=n?"Udfyldt "+n+" felter. Tjek dem, og tryk selv tilmeld.":"Fandt ingen felter. Åbn tilmeldingsformularen først.";` +
      `b.style.cssText="position:fixed;z-index:2147483647;left:50%;top:16px;transform:translateX(-50%);background:#101828;color:#fff;padding:12px 18px;border-radius:8px;font:16px sans-serif";` +
      `document.body.appendChild(b);setTimeout(function(){b.remove()},4000)})(${JSON.stringify(d)})`;
    return "javascript:" + encodeURIComponent(kode);
  }

  // ---------- mail ----------
  const q = (o) => Object.entries(o).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");
  function mailDele(f) {
    return {
      til: f.mail,
      emne: `Opskrivning på venteliste – ${mig.navn}`,
      tekst: [`Hej ${f.navn}`, `${vi() ? "Vi" : "Jeg"} vil gerne skrives op på jeres venteliste.`, oplysninger(), mig.om,
        `Skriv gerne, hvis I mangler oplysninger, eller hvis der skal betales et gebyr.`, `Venlig hilsen\n${mig.navn}`].filter(Boolean).join("\n\n"),
    };
  }
  const mailto = (m) => `mailto:${encodeURIComponent(m.til).replace("%40", "@")}?${q({ subject: m.emne, body: m.tekst.replace(/\n/g, "\r\n") })}`;
  const gmail = (m) => `https://mail.google.com/mail/?${q({ view: "cm", fs: 1, to: m.til, su: m.emne, body: m.tekst })}`;

  function opdaterMailLinks() {
    const m = { til: $("op-til").value, emne: $("op-emne").value, tekst: $("op-tekst").value };
    $("op-aabn").href = mailto(m);
    $("op-gmail").href = gmail(m);
  }

  function aabnMail(f) {
    aktuel = f;
    const m = mailDele(f);
    $("op-mail-titel").textContent = f.navn;
    $("op-til").value = m.til;
    $("op-emne").value = m.emne;
    $("op-tekst").value = m.tekst;
    $("op-mail-note").innerHTML = (f.gebyr ? `Gebyr: ${f.gebyr} kr.${f.aarlig ? " om året" : ""}. ` : "") +
      `<a href="${esc(sikker(f.side))}" target="_blank" rel="noopener">Læs foreningens egne regler</a>, nogle beder om særlige oplysninger.`;
    opdaterMailLinks();
    $("op-mail").showModal();
  }

  // ---------- opskrivning én ad gangen ----------
  function start(f) {
    if (f.metode === "mail") {
      if (!mig) return bedOmMig();
      aabnMail(f);
    } else {
      venter = id(f);  // linket åbner selv siden i en ny fane
      setTimeout(render, 0);
    }
  }
  function bedOmMig(tekst) {
    visMig(true);
    $("op-status").textContent = tekst || "Udfyld navn og e-mail først, så skriver vi mailen for dig.";
    $("op-mig").scrollIntoView({ behavior: "smooth", block: "center" });
    $("op-mig").elements.navn.focus({ preventScroll: true });
  }
  function saetMin(f, ja) {
    if (ja) mine[id(f)] = { navn: f.navn, dato: new Date().toISOString().slice(0, 10), gebyr: f.gebyr || 0, aarlig: !!f.aarlig };
    else delete mine[id(f)];
    valgt.delete(id(f));
    venter = null;
    gem("opMine", mine); gem("opValgt", [...valgt]);
    render();
  }

  // ---------- flere på én gang: vælg, og klik dig igennem en kø ----------
  const efterId = (x) => lister.find((f) => id(f) === x);
  function gemValgt() { gem("opValgt", [...valgt]); }

  function startKoe() {
    if (!mig) return bedOmMig("Udfyld jeres oplysninger først. Så kan de sættes ind med ét klik hos hver forening.");
    koe = { ider: [...valgt].filter(efterId), nr: 0, aabnet: false };
    gem("opKoe", koe);
    renderKoe();
    $("op-koe").scrollIntoView({ behavior: "smooth", block: "nearest" });
  }
  function videre(skrevetOp, lukket) {
    const f = efterId(koe.ider[koe.nr]);
    if (f && lukket) { lukkede[id(f)] = new Date().toISOString().slice(0, 10); gem("opLukket", lukkede); }
    if (f && skrevetOp) mine[id(f)] = { navn: f.navn, dato: new Date().toISOString().slice(0, 10), gebyr: f.gebyr || 0, aarlig: !!f.aarlig };
    if (f) valgt.delete(id(f));
    gem("opMine", mine); gemValgt();
    koe.nr++; koe.aabnet = false;
    if (koe.nr >= koe.ider.length) koe = null;
    gem("opKoe", koe);
    render();
  }

  function renderKoe() {
    const boks = $("op-koe");
    if (koe && !efterId(koe.ider[koe.nr])) koe = null;
    if (!koe) {
      boks.hidden = !valgt.size;
      boks.innerHTML = valgt.size ? `<div class="op-koe-linje"><b>${valgt.size} valgt</b>
        <button type="button" class="primaer" data-k="start">Skriv mig op hos ${valgt.size === 1 ? "den" : `alle ${valgt.size}`}</button>
        <button type="button" data-k="ryd">Ryd valg</button></div>` : "";
      return;
    }
    const f = efterId(koe.ider[koe.nr]), m = f.metode === "mail" ? mailDele(f) : null;
    const felter = [["Navn", mig.navn], ["E-mail", mig.email], ["Telefon", mig.telefon], ["Adresse", mig.adresse], ["Postnr. og by", mig.postby], ["Fødselsdato", mig.fodselsdato && fmtDato(mig.fodselsdato)]]
      .filter(([, v]) => v).map(([k, v]) => `<button type="button" class="op-chip" data-kopi="${esc(v)}" title="Kopiér ${esc(k.toLowerCase())}">${esc(v)}</button>`).join("");
    const aabn = m
      ? `<a class="knap" data-k="aabn" href="${esc(mailVia === "gmail" ? gmail(m) : mailto(m))}" ${mailVia === "gmail" ? 'target="_blank" rel="noopener"' : ""}>Åbn færdig mail${mailVia === "gmail" ? " i Gmail" : ""}</a>
         <button type="button" class="link" data-k="via">${mailVia === "gmail" ? "Brug mit mailprogram" : "Brug Gmail"}</button>`
      : `<a class="knap" data-k="aabn" href="${esc(sikker(f.link))}" target="_blank" rel="noopener">${f.metode === "side" ? "Åbn foreningens side" : `Åbn tilmelding${f.metode === "online" ? " hos " + udbyder(f.link) : ""}`}</a>`;
    boks.hidden = false;
    boks.innerHTML = `<div class="op-koe-linje"><b>${koe.nr + 1} af ${koe.ider.length}: ${esc(f.navn)}</b><span class="muted">${esc(f.adresse || "")}</span></div>
      ${fakta(f)}
      <div class="op-koe-linje">${aabn}</div>
      ${m ? "" : `<div class="op-koe-linje op-hjaelp"><span>Udfyld med bogmærket <b>Udfyld mine oplysninger</b>, eller klik for at kopiere:</span>${felter}</div>`}
      <div class="op-koe-linje">${koe.aabnet ? `<span>${m ? "Har du sendt mailen?" : "Er du skrevet op?"}</span>` : ""}
        <button type="button" class="${koe.aabnet ? "primaer" : ""}" data-k="ja">${m ? "Sendt" : "Skrevet op"} – næste</button>
        ${m ? "" : `<button type="button" data-k="lukket">Listen var lukket</button>`}
        <button type="button" data-k="spring">Spring over</button>
        <button type="button" class="link" data-k="stop">Stop</button></div>`;
  }

  function autoVaelg() {
    const kandidater = synlige().filter((f) => f.status === "aaben" && !mine[id(f)] && !lukkede[id(f)] && !overBudget(f) && f.metode !== "side")
      .sort(sorter.vent).slice(0, AUTO_ANTAL);
    kandidater.forEach((f) => valgt.add(id(f)));
    gemValgt();
    $("op-status").textContent = kandidater.length
      ? `Valgte de ${kandidater.length} med kortest ventetid${budget() ? " inden for dit budget" : ""}. Fjern dem, du ikke vil have, og tryk "Skriv mig op".`
      : "Ingen åbne lister passer til søgningen.";
    render();
  }

  // ---------- liste ----------
  function raekke(f, i) {
    const min = mine[id(f)], aaben = f.status === "aaben" && !lukkede[id(f)];
    let knapper = "";
    if (lukkede[id(f)] && !min) knapper = `<span class="muted">Du så den lukket ${fmtDato(lukkede[id(f)])}</span><button type="button" data-gor="aaben">Prøv igen</button>`;
    else if (min) knapper = `<span class="op-ja">Skrevet op ${fmtDato(min.dato)}</span><button type="button" data-gor="fjern">Fjern</button>`;
    else if (venter === id(f)) knapper = `<span>${f.metode === "mail" ? "Har du sendt mailen?" : `Fik du skrevet dig op${f.metode === "online" ? " hos " + udbyder(f.link) : ""}?`}</span>` +
      `<button type="button" class="primaer" data-gor="ja">Ja</button><button type="button" data-gor="nej">Ikke endnu</button>` +
      (f.metode === "mail" ? "" : `<button type="button" data-gor="lukket">Listen var lukket</button>`) +
      (f.metode === "mail" ? "" : `<a href="${esc(sikker(f.link))}" target="_blank" rel="noopener">Åbn igen</a>`);
    else if (aaben && f.metode === "mail") knapper = `<button type="button" class="primaer" data-gor="start">Skriv mail</button>`;
    // et rigtigt link (ikke window.open), så browserens pop op-blokering aldrig stopper det
    else if (aaben) knapper = `<a class="knap" href="${esc(sikker(f.link))}" target="_blank" rel="noopener" data-gor="start">${f.metode === "side" ? "Se hvordan" : "Skriv mig op"}</a>`;
    const vaelg = aaben && !min ? `<label class="op-vaelg" title="Vælg til opskrivning"><input type="checkbox" data-gor="vaelg" ${valgt.has(id(f)) ? "checked" : ""}><span class="sr">Vælg ${esc(f.navn)}</span></label>` : "";
    const side = sikker(f.site || f.side);
    return `<li data-i="${i}" class="${valgt.has(id(f)) ? "valgt" : ""}">${vaelg}<div class="op-midt"><a class="op-navn" href="${esc(side)}" target="_blank" rel="noopener">${esc(f.navn)}</a>
      <div class="muted">${esc(f.adresse || "Adresse ukendt")}</div>${aaben ? fakta(f) : ""}<div>${esc(aaben ? { online: `Tilmelding hos ${udbyder(f.link)}`, formular: "Formular på foreningens side", mail: "Vi skriver mailen for dig", side: "Se på foreningens side, hvordan man gør" }[f.metode] : lukkede[id(f)] ? "Lukket for nye tilmeldinger, da du så den" : hvordan(f))}</div></div>
      <div class="op-knapper">${knapper}</div></li>`;
  }

  const sorter = {
    vent: (a, b) => (a.ventetid_aar ?? 99) - (b.ventetid_aar ?? 99) || (a.antal ?? 1e9) - (b.antal ?? 1e9),
    pris: (a, b) => (a.pris_min ?? 1e12) - (b.pris_min ?? 1e12),
    faa: (a, b) => (a.antal ?? 1e9) - (b.antal ?? 1e9),
    gebyr: (a, b) => (a.gebyr ?? 1e9) - (b.gebyr ?? 1e9),
    nr: (a, b) => (a.postnr || "9").localeCompare(b.postnr || "9") || a.navn.localeCompare(b.navn, "da"),
  };
  function synlige() {
    const ord = $("op-q").value.trim().toLowerCase().split(/\s+/).filter(Boolean), ld = $("op-landsdel").value, kunBudget = $("op-budget").checked;
    return lister.filter((f) => (!ld || f.landsdel === ld) && ord.every((o) => f.tekst.includes(o)) && !(kunBudget && overBudget(f)));
  }

  function render() {
    if (!lister) return;
    const fundet = synlige();
    const grupper = {
      aaben: fundet.filter((f) => f.status === "aaben" && !mine[id(f)] && !lukkede[id(f)]),
      mine: lister.filter((f) => mine[id(f)]),
      lukket: fundet.filter((f) => (f.status !== "aaben" || lukkede[id(f)]) && !mine[id(f)]),
    };
    document.querySelectorAll("[data-op]").forEach((b) => {
      b.setAttribute("aria-pressed", b.dataset.op === vis);
      b.querySelector("span").textContent = fmtNum(grupper[b.dataset.op].length);
    });
    $("op-budget-boks").hidden = !budget();
    const valgte = grupper[vis].sort(sorter[$("op-sort").value]);
    $("op-liste").innerHTML = valgte.slice(0, antalVist).map((f) => raekke(f, f.i)).join("");
    $("op-flere").hidden = valgte.length <= antalVist;
    const aar = Object.values(mine).reduce((s, m) => s + (m.aarlig ? m.gebyr : 0), 0);
    if (vis === "mine") $("op-status").textContent = valgte.length
      ? `I er skrevet op ${valgte.length} ${valgte.length === 1 ? "sted" : "steder"}${aar ? `. Kendte gebyrer: ${fmtNum(aar)} kr. om året` : ""}.`
      : 'Her samles de steder, I er skrevet op. Start under "Åbne lister".';
    else if (!valgte.length) $("op-status").textContent = "Ingen ventelister passer til søgningen. Prøv en anden by eller Hele området.";
    renderKoe();
  }

  function kobl() {
    visMig(false);
    $("op-mig").addEventListener("submit", (e) => {
      e.preventDefault();
      mig = Object.fromEntries([...new FormData(e.target)].map(([k, v]) => [k, v.trim()]));
      gem("opMig", mig);
      $("op-status").textContent = "Gemt. Træk knappen \"Udfyld mine oplysninger\" op i bogmærkelinjen, så kan du udfylde tilmeldinger med ét klik.";
      visMig(false);
      render();
    });
    $("op-ret").onclick = () => visMig(true);
    $("op-kopi").onclick = (e) => kopier(oplysninger(), e.target);
    $("op-bm").onclick = (e) => { e.preventDefault(); $("op-bm-hjaelp").open = true; };
    $("op-auto").onclick = autoVaelg;
    let vent;
    $("op-q").addEventListener("input", () => { clearTimeout(vent); vent = setTimeout(() => { antalVist = PR_SIDE; $("op-status").textContent = ""; render(); }, 200); });
    ["op-landsdel", "op-sort", "op-budget"].forEach((x) => $(x).addEventListener("input", () => { antalVist = PR_SIDE; render(); }));
    document.querySelectorAll("[data-op]").forEach((b) => { b.onclick = () => { vis = b.dataset.op; antalVist = PR_SIDE; $("op-status").textContent = ""; render(); }; });
    $("op-flere").onclick = () => { antalVist += PR_SIDE; render(); };
    $("op-liste").addEventListener("click", (e) => {
      const b = e.target.closest("[data-gor]");
      if (!b) return;
      const f = lister[b.closest("li").dataset.i];
      if (b.dataset.gor === "vaelg") {
        b.checked ? valgt.add(id(f)) : valgt.delete(id(f));
        gemValgt(); b.closest("li").classList.toggle("valgt", b.checked); renderKoe();
        return;
      }
      ({ start: () => start(f), ja: () => saetMin(f, true), nej: () => { venter = null; render(); },
        lukket: () => { lukkede[id(f)] = new Date().toISOString().slice(0, 10); gem("opLukket", lukkede); venter = null; valgt.delete(id(f)); gemValgt(); render(); },
        aaben: () => { delete lukkede[id(f)]; gem("opLukket", lukkede); render(); }, fjern: () => saetMin(f, false) })[b.dataset.gor]();
    });
    $("op-koe").addEventListener("click", (e) => {
      const c = e.target.closest("[data-kopi]");
      if (c) return kopier(c.dataset.kopi, c);
      const b = e.target.closest("[data-k]");
      if (!b) return;
      ({
        start: startKoe,
        ryd: () => { valgt.clear(); gemValgt(); render(); },
        aabn: () => { koe.aabnet = true; gem("opKoe", koe); setTimeout(renderKoe, 0); },
        via: () => { mailVia = mailVia === "gmail" ? "mail" : "gmail"; gem("opMailVia", mailVia); renderKoe(); },
        ja: () => videre(true),
        spring: () => videre(false),
        lukket: () => videre(false, true),
        stop: () => { koe = null; gem("opKoe", null); render(); },
      })[b.dataset.k]();
    });
    ["op-emne", "op-tekst"].forEach((x) => $(x).addEventListener("input", opdaterMailLinks));
    $("op-luk").onclick = () => $("op-mail").close();
    $("op-mail-kopi").onclick = (e) => kopier($("op-tekst").value, e.target);
    ["op-aabn", "op-gmail", "op-mail-kopi"].forEach((x) => $(x).addEventListener("click", () => { venter = id(aktuel); }));
    $("op-mail").addEventListener("close", render);
  }

  async function hentLister() {
    if (lister) return lister;
    const d = await fetch("data/venteliste.json").then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); });
    lister = d.foreninger;
    lister.forEach((f, i) => { f.i = i; f.tekst = `${f.navn} ${f.adresse} ${f.postnr}`.toLowerCase(); });
    return lister;
  }

  let klar = false;
  async function vis_() {
    if (!klar) { kobl(); klar = true; }
    try { await hentLister(); } catch (e) { $("op-status").textContent = "Kunne ikke hente ventelisterne. Genindlæs siden for at prøve igen."; return; }
    if ($("op-landsdel").options.length < 2) fillSelect("op-landsdel", lister.map((f) => f.landsdel));
    render();
  }

  // fra kortet: hop til foreningen på listen
  async function find(nr) {
    const f = lister[nr];
    vis = "aaben"; $("op-q").value = f.navn.toLowerCase(); $("op-landsdel").value = ""; $("op-budget").checked = false;
    await showTab("op");
  }
  return { vis: vis_, hentLister, hvordan, find };
})();
