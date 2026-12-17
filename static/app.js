"use strict";
// Wetgeving — frontend zonder build-stap.
// Routes: #/ (home, ?q=&tab=themas)   #/thema/{id}   #/r/BWB…?label=|datum=&pad=|art=   #/r/BWB…/historie?pad=   #/status

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const main = $("#main");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const nl = (iso) => {
  if (!iso) return "";
  if (iso.startsWith("9999")) return "heden";
  const [y, m, d] = iso.slice(0, 10).split("-");
  return `${d}-${m}-${y}`;
};
const periode = (van, tot) => (!tot || tot.startsWith("9999") ? `vanaf ${nl(van)}` : `${nl(van)} t/m ${nl(tot)}`);
const nlTime = (iso) => (iso ? `${nl(iso)} ${iso.slice(11, 16)}` : "—");
const STAAT = { geldend: "Geldend", historisch: "Historisch", toekomstig: "Toekomstig" };
const HIDDEN = new Set(["intitule", "citeertitel"]);
const UNIT_NAME = { aanhef: "Aanhef", wetsluiting: "Slotformulier", "regeling-sluiting": "Slotformulier", bijlage: "Bijlage", "officiele-inhoudsopgave": "Inhoudsopgave" };
const ICON_SEARCH = `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>`;
const ICON_CHEV = `<svg class="chev" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="m6 4 4 4-4 4"/></svg>`;
const ICON_CLOCK = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>`;
const ICON_LIST = `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h10"/></svg>`;
const today = () => statusCache?.vandaag || new Intl.DateTimeFormat("sv-SE", { timeZone: "Europe/Amsterdam" }).format(new Date());

const narrow = () => matchMedia("(max-width: 560px)").matches;

async function api(path) {
  if (ST) return staticApi(path);
  const r = await fetch(path, { headers: { Accept: "application/json" } });
  if (!r.ok) {
    let msg = `Fout ${r.status}`;
    try { msg = (await r.json()).detail || msg; } catch (_) {}
    throw new Error(msg);
  }
  return r.json();
}

// ================================================================== statische modus
// Op GitHub/Cloudflare Pages is er geen server: dezelfde /api/-aanvragen worden hier
// beantwoord uit vooraf gebouwde bestanden (zie app/static_build.py).
const ST = window.WG_STATIC || null;
const todayISO = () => new Intl.DateTimeFormat("sv-SE", { timeZone: "Europe/Amsterdam" }).format(new Date());
const staatOf = (van, tot, t = todayISO()) => (van > t ? "toekomstig" : tot < t ? "historisch" : "geldend");
const withStaat = (v) => (v ? { ...v, staat: staatOf(v.geldig_van, v.geldig_tot) } : v);
const sCache = new Map();

async function sFetch(rel, { fresh = false, keep = true } = {}) {
  if (ST.plain) rel = rel.replace(/\.gz$/, "");  // hosting zonder .gz (bv. de demo): zelfde data, ongecomprimeerd
  const url = ST.base + rel + (fresh ? `?t=${Date.now()}` : `?b=${encodeURIComponent(ST.build)}`);
  if (!fresh && sCache.has(url)) return sCache.get(url);
  const p = (async () => {
    const r = await fetch(url, { cache: fresh ? "no-store" : "default" });
    if (!r.ok) throw new Error(r.status === 404 ? "Niet gevonden" : `Fout ${r.status}`);
    const buf = new Uint8Array(await r.arrayBuffer());
    const text = buf[0] === 0x1f && buf[1] === 0x8b
      ? await new Response(new Blob([buf]).stream().pipeThrough(new DecompressionStream("gzip"))).text()
      : new TextDecoder().decode(buf);
    return JSON.parse(text);
  })();
  if (!fresh && keep) { sCache.set(url, p); p.catch(() => sCache.delete(url)); }
  return p;
}
let sMetaP = null;
function sMeta(fresh = false) {
  if (fresh || !sMetaP) sMetaP = sFetch("meta.json", { fresh: true }).catch((e) => { sMetaP = null; throw e; });
  return sMetaP;
}
const sVersies = (bwb) => sFetch(`r/${bwb}/versies.json`);
const CRC = (() => { const t = []; for (let n = 0; n < 256; n++) { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; t[n] = c >>> 0; } return t; })();
function crc32(str) {
  const bytes = new TextEncoder().encode(str); let c = 0xffffffff;
  for (const b of bytes) c = CRC[(c ^ b) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}
const isLokaal = (bwb) => /^CVDR\d+$/.test(bwb || "");
const bronSite = (bwb) => (isLokaal(bwb) ? "lokaleregelgeving.overheid.nl" : "wetten.overheid.nl");
const wettenUrl = (bwb, label, path, jci) => {
  if (isLokaal(bwb)) return `https://lokaleregelgeving.overheid.nl/${bwb}/${label.split("_")[1]}`;
  if (jci) return `https://wetten.overheid.nl/${jci}`;
  const [d, n] = label.split("_");
  return `https://wetten.overheid.nl/${bwb}/${d}/${n}${path && !path.includes("#") ? path : ""}`;
};

function pickVersion(vs, d) {
  return vs.filter((v) => v.actueel && !v.deleted && v.status === "ok" && v.geldig_van <= d && v.geldig_tot >= d)
    .sort((a, b) => b.geldig_van.localeCompare(a.geldig_van))[0] || null;
}
async function sRegeling(bwb, label, datum) {
  const vs = await sVersies(bwb);
  if (!label) {
    const v = pickVersion(vs, datum || todayISO());
    if (!v) {
      const w = (await sMeta()).regelingen.find((x) => x.bwb_id === bwb) || { bwb_id: bwb };
      return { regeling: { bwb_id: bwb, citeertitel: w.naam, afkorting: w.afkorting }, versie: null, nodes: [],
               melding: `Geen geldende versie op ${nl(datum || todayISO())}.` };
    }
    label = v.label;
  }
  const r = await sFetch(`r/${bwb}/v/${label}.json.gz`, { keep: false });
  r.versie = withStaat(r.versie);
  r.toekomstige_versie = withStaat(r.toekomstige_versie);
  if (r.toekomstige_versie && r.toekomstige_versie.staat !== "toekomstig") { r.toekomstige_versie = null; r.toekomstig_nieuw = []; r.nodes.forEach((n) => (n.toekomst = null)); }
  return r;
}
async function sHistorie(bwb, pad) {
  const w = (await sMeta()).regelingen.find((x) => x.bwb_id === bwb);
  const k = w?.hist_shards || 1;
  const sh = await sFetch(`r/${bwb}/h/${crc32(pad) % k}.json.gz`);
  return { pad, perioden: (sh[pad] || []).map((p) => ({ ...p, staat: staatOf(p.geldig_van, p.geldig_tot) })) };
}
async function sResolve(jci) {
  const m = jci.match(/c:(BWB[RV]\d{7})/);
  if (!m) throw new Error("Geen BWB-id in verwijzing");
  const bwb = m[1];
  const params = Object.fromEntries(jci.split("&").slice(1).map((x) => x.split("=")));
  const w = (await sMeta()).regelingen.find((x) => x.bwb_id === bwb && x.aanwezig);
  if (!w) return { bwb_id: bwb, pad: null, aanwezig: false };
  if (!params.artikel) return { bwb_id: bwb, pad: null, aanwezig: true };
  const r = await sRegeling(bwb, null, params.g);
  let paths = (r.nodes || []).filter((n) => n.type === "artikel" && n.nr === params.artikel).map((n) => n.path);
  for (const key of ["boek", "hoofdstuk", "titeldeel", "afdeling", "paragraaf"]) {
    if (params[key] && paths.length > 1) {
      const f = paths.filter((p) => p.includes(key.charAt(0).toUpperCase() + key.slice(1) + params[key]));
      if (f.length) paths = f;
    }
  }
  return { bwb_id: bwb, pad: paths[0] || null, aanwezig: true };
}

// --- zoeken in de browser
const fold = (s) => s.replace(/[^\u0000-\u007f]/g, (c) => c.normalize("NFD")[0]).toLowerCase();
const reEsc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
function parseQuery(q) {
  const terms = [], re = /"([^"]+)"|(\S+)/g;
  let m;
  while ((m = re.exec(q))) {
    if (m[1]) { const t = fold(m[1]).trim().replace(/\s+/g, " "); if (t) terms.push({ t, phrase: true }); }
    else {
      const prefix = m[2].endsWith("*");
      const t = fold(m[2].replace(/\*+$/, "")).replace(/[^\p{L}\p{N}\-.:/]/gu, "");
      if (t) terms.push({ t, prefix });
    }
  }
  return terms.map((x) => ({ ...x, re: new RegExp(`(?<![\\p{L}\\p{N}])${x.t.split(" ").map(reEsc).join("\\s+")}${x.prefix ? "" : "(?![\\p{L}\\p{N}])"}`, "gu") }));
}
function snippet(text, terms) {
  const flat = text.replace(/\s+/g, " "), low = fold(flat);
  let first = -1;
  for (const t of terms) { t.re.lastIndex = 0; const m = t.re.exec(low); if (m && (first < 0 || m.index < first)) first = m.index; }
  let a = Math.max(0, first - 90), b = Math.min(flat.length, Math.max(first, 0) + 170);
  if (a > 0) { const sp = flat.indexOf(" ", a); if (sp > 0 && sp < first) a = sp + 1; }
  if (b < flat.length) { const sp = flat.lastIndexOf(" ", b); if (sp > first) b = sp; }
  const win = flat.slice(a, b), wl = low.slice(a, b), marks = [];
  for (const t of terms) { t.re.lastIndex = 0; let m; while ((m = t.re.exec(wl))) { marks.push([m.index, m.index + m[0].length]); if (!m[0].length) t.re.lastIndex++; } }
  marks.sort((x, y) => x[0] - y[0]);
  let out = "", pos = 0;
  for (const [x, y] of marks) { if (x < pos) continue; out += win.slice(pos, x) + "[[" + win.slice(x, y) + "]]"; pos = y; }
  out += win.slice(pos);
  return (a > 0 ? "… " : "") + out + (b < flat.length ? " …" : "");
}
const htmlPlain = new Map();
function plainOf(html) {
  const d = new DOMParser().parseFromString(html.replace(/</g, " <"), "text/html");
  return d.body.textContent.replace(/\s+/g, " ").trim();
}
async function searchItems(bwb, datum) {
  const t = todayISO();
  if (!datum || datum === t) {
    try { const z = await sFetch(`r/${bwb}/zoek.json.gz`); return z.items.map((i) => ({ ...i, versie: z.versie, geldig_van: z.geldig_van, geldig_tot: z.geldig_tot })); }
    catch (_) { /* geen zoekpakket: val terug op de versie zelf */ }
  }
  const r = await sRegeling(bwb, null, datum || t);
  if (!r.versie) return [];
  const key = `${bwb}|${r.versie.label}`;
  if (!htmlPlain.has(key)) htmlPlain.set(key, r.nodes.map((n) => ({ ...n, html: undefined, plain: plainOf(n.html || "") })));
  return htmlPlain.get(key).map((i) => ({ ...i, versie: r.versie.label, geldig_van: r.versie.geldig_van, geldig_tot: r.versie.geldig_tot }));
}
async function sZoek(params) {
  const q = (params.get("q") || "").trim(), datum = params.get("datum") || "", regeling = params.get("regeling");
  const vervallen = params.get("vervallen") === "true", limit = +(params.get("limit") || 30), offset = +(params.get("offset") || 0);
  const meta = await sMeta();
  const regs = !regeling && offset === 0 && q.length >= 2
    ? meta.regelingen.filter((w) => w.aanwezig && (`${w.naam} ${w.afkorting || ""}`.toLowerCase().includes(q.toLowerCase()) || w.bwb_id === q)).slice(0, 8)
        .map((w) => ({ bwb_id: w.bwb_id, titel: w.naam, citeertitel: w.naam, soort: w.soort, datum_intrekking: w.datum_intrekking }))
    : [];
  const terms = parseQuery(q);
  const peil = datum || todayISO();
  if (!terms.length) return { regelingen: regs, resultaten: [], peildatum: peil };
  const apv = params.get("apv") || APV_DEFAULT;  // alleen de gekozen gemeente-APV, niet alle 27
  const targets = regeling ? [regeling] : meta.regelingen.filter((w) => w.aanwezig && (!isApv(w) || w.bwb_id === apv)).map((w) => w.bwb_id);
  const packs = await Promise.all(targets.map((b) => searchItems(b, datum).then((items) => [b, items], () => [b, []])));
  const hits = [];
  for (const [bwb, items] of packs) {
    const w = meta.regelingen.find((x) => x.bwb_id === bwb) || {};
    items.forEach((it, ord) => {
      if (!it.plain || HIDDEN.has(it.type) || (!vervallen && it.status === "vervallen")) return;
      const low = fold(it.plain);
      let score = 0;
      for (const t of terms) {
        t.re.lastIndex = 0;
        let c = 0; while (t.re.exec(low) && c < 20) c++;
        if (!c) return;
        score += c + (it.kop && fold(it.kop).includes(t.t) ? 5 : 0);
      }
      hits.push({ score, prio: w.prioriteit ?? 99, ord, it, bwb, w });
    });
  }
  hits.sort((a, b) => b.score - a.score || a.prio - b.prio || a.ord - b.ord);
  const page = hits.slice(offset, offset + limit).map(({ it, bwb, w }) => ({
    path: it.path, kind: it.kind, type: it.type, label: it.label, kop: it.kop, nr: it.nr, status: it.status,
    inwerking: it.inwerking, jci: it.jci, bwb_id: bwb, versie: it.versie, geldig_van: it.geldig_van, geldig_tot: it.geldig_tot,
    regeling_titel: w.naam, soort: w.soort, fragment: snippet(it.plain, terms), anchor: it.path.replace(/^\//, "").replace(/\//g, "_"),
    wetten_url: wettenUrl(bwb, it.versie, it.path, it.jci),
  }));
  return { regelingen: regs, resultaten: page, meer: hits.length > offset + limit, peildatum: peil };
}

async function sStatus() {
  const meta = await sMeta(true);
  const s = { ...meta.status, vandaag: todayISO(), bezig: null, volgende_sync: null, statisch: true, gebouwd: meta.gebouwd };
  s.waarschuwingen = (s.waarschuwingen || []).filter((w) => !w.text.startsWith("Gegevens mogelijk verouderd"));
  const age = (Date.now() - Date.parse(meta.gebouwd)) / 36e5;
  if (age > (meta.stale_after_hours || 30)) {
    s.waarschuwingen.unshift({ level: "error", text: `Niet bijgewerkt sinds ${nlTime(meta.gebouwd)}. De nachtelijke update op GitHub is mogelijk mislukt.` });
  }
  return s;
}

async function staticApi(path) {
  const [p, q] = path.split("?");
  const params = new URLSearchParams(q || "");
  let m;
  if (p === "/api/status") return sStatus();
  if (p === "/api/regelingen") return (await sMeta()).regelingen;
  if ((m = p.match(/^\/api\/regeling\/(BWB[RV]\d{7}|CVDR\d+)\/versies$/))) return (await sVersies(m[1])).map(withStaat);
  if ((m = p.match(/^\/api\/regeling\/(BWB[RV]\d{7}|CVDR\d+)\/historie$/))) return sHistorie(m[1], params.get("pad"));
  if ((m = p.match(/^\/api\/regeling\/(BWB[RV]\d{7}|CVDR\d+)$/))) return sRegeling(m[1], params.get("label"), params.get("datum"));
  if (p === "/api/zoek") return sZoek(params);
  if (p === "/api/resolve") return sResolve(params.get("jci"));
  if (p === "/api/themas") return sFetch("themas.json");
  if ((m = p.match(/^\/api\/thema\/([a-z0-9-]+)$/))) return sFetch(`t/${m[1]}.json.gz`);
  throw new Error("Niet beschikbaar in deze versie van de app");
}

function parseHash() {
  const raw = location.hash.slice(1) || "/";
  const [path, qs] = raw.split("?");
  return { parts: path.split("/").filter(Boolean), params: new URLSearchParams(qs || "") };
}
function qs(params) {
  return new URLSearchParams(Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== "")).toString();
}
function go(path, params) { const q = params ? qs(params) : ""; location.hash = path + (q ? "?" + q : ""); }
function setHashQuiet(path, params) { const q = qs(params); history.replaceState(null, "", "#" + path + (q ? "?" + q : "")); }
const badge = (cls, text) => `<span class="badge ${cls}">${esc(text)}</span>`;
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
// Geen pop-ups: meldingen verschijnen alleen waar je al kijkt (in de zoeklijst of op de knop zelf)
function note(text) {
  const drop = $("#drop");
  if (drop) { drop.innerHTML = `<div class="note">${esc(text)}</div>`; drop.hidden = false; }
}
const fragment = (s) => esc(s).replace(/\[\[/g, "<mark>").replace(/\]\]/g, "</mark>");

// ------------------------------------------------------------------ status
let statusCache = null, statusTimer = null, wasBusy = false;
// Op mobiel verbergt de CSS de tekst en blijft alleen het bolletje over; het aria-label
// houdt de status voorleesbaar.
function setPill(pill, kind, text, title) {
  pill.className = `statuspill ${kind}`;
  pill.innerHTML = `<i aria-hidden="true"></i><span class="pill-txt">${esc(text)}</span>`;
  pill.setAttribute("aria-label", text);
  pill.title = title;
}
async function loadStatus() {
  clearTimeout(statusTimer);
  const pill = $("#statuspill");
  try { statusCache = await api("/api/status"); } catch (e) {
    setPill(pill, "error", "Offline", "Server niet bereikbaar");
    statusTimer = setTimeout(loadStatus, 30000);
    return;
  }
  const s = statusCache, w = s.waarschuwingen;
  if (s.bezig) {
    const p = s.bezig.totaal ? ` ${s.bezig.klaar}/${s.bezig.totaal}` : "";
    setPill(pill, "busy", `Bijwerken${p}`, `Wetten worden opgehaald sinds ${nlTime(s.bezig.gestart)}`);
  } else {
    const lvl = w.some((x) => x.level === "error") ? "error" : w.some((x) => x.level === "warning") ? "warning" : "ok";
    setPill(pill, lvl, lvl === "ok" ? "Up-to-date" : lvl === "warning" ? "Let op" : "Probleem",
      s.laatste_geslaagde_sync ? `Bijgewerkt ${nlTime(s.laatste_geslaagde_sync.finished)}` : "Nog niet bijgewerkt");
  }
  if (wasBusy && !s.bezig) regCache.clear();
  if ((wasBusy && !s.bezig) || (s.bezig && $("#grid"))) onSyncDone();
  wasBusy = !!s.bezig;
  statusTimer = setTimeout(loadStatus, s.bezig ? 4000 : 5 * 60 * 1000);
}
let onSyncDone = () => {};

// ------------------------------------------------------------------ recente wetboeken (tabbladen)
// Bewaard in deze browser (localStorage); werkt per apparaat.
const RECENT_KEY = "wetgeving.recent.v1", RECENT_MAX = 6;
function loadRecent() { try { return JSON.parse(localStorage.getItem(RECENT_KEY)) || []; } catch (_) { return []; } }
function saveRecent(list) { try { localStorage.setItem(RECENT_KEY, JSON.stringify(list)); } catch (_) {} }
function touchRecent(entry) {
  let list = loadRecent();
  if (isApvId(entry.bwb)) list = list.filter((x) => x.bwb === entry.bwb || !isApvId(x.bwb));  // één APV-tabblad
  const i = list.findIndex((x) => x.bwb === entry.bwb);
  if (i >= 0) list[i] = { ...list[i], ...entry, t: Date.now() };
  else {
    list.push({ ...entry, t: Date.now() });
    if (list.length > RECENT_MAX) list.splice(list.indexOf(list.reduce((a, b) => (a.t < b.t ? a : b))), 1);
  }
  saveRecent(list);
  renderTabs();
}
function closeRecent(bwb) { saveRecent(loadRecent().filter((x) => x.bwb !== bwb)); renderTabs(); }
const recentHref = (x) => `#/r/${x.bwb}?${qs({ label: x.label, pad: x.pad })}`;
const recentSub = (x) => (x.nr ? `art. ${x.nr}` : x.plek || "");
let currentBwb = null;
function renderTabs() {
  const list = loadRecent();
  const el = $("#tabs");
  const inner = (x) => `<a href="${recentHref(x)}" title="${esc(x.naam)}${recentSub(x) ? ", " + esc(recentSub(x)) : ""}"><b>${esc(x.afk || x.naam)}</b>${recentSub(x) ? `<span>${esc(recentSub(x))}</span>` : ""}</a>
      <button class="tab-x" type="button" aria-label="Sluit ${esc(x.afk || x.naam)}" data-close="${esc(x.bwb)}">×</button>`;
  const tabs = [...el.children];
  const prevActive = el.querySelector(".tab.active")?.dataset.bwb;
  if (tabs.length === list.length && tabs.every((t, i) => t.dataset.bwb === list[i].bwb)) {
    // Zelfde tabbladen: alleen bijwerken wat veranderd is. Het element vervangen terwijl je tikt
    // (de plek in het tabje wordt bijgewerkt na het scrollen) liet de tik op mobiel verloren gaan.
    list.forEach((x, i) => {
      const t = tabs[i], a = t.querySelector("a"), html = inner(x);
      t.classList.toggle("active", x.bwb === currentBwb);
      if (t.dataset.html !== html) {
        const tmp = document.createElement("div"); tmp.innerHTML = html;
        const na = tmp.querySelector("a");
        a.href = na.getAttribute("href"); a.title = na.title;
        if (a.innerHTML !== na.innerHTML) a.innerHTML = na.innerHTML;
        t.dataset.html = html;
      }
    });
  } else {
    el.innerHTML = list.map((x) => `<div class="tab${x.bwb === currentBwb ? " active" : ""}" data-bwb="${esc(x.bwb)}">${inner(x)}</div>`).join("");
    [...el.children].forEach((t, i) => { t.dataset.html = inner(list[i]); });
  }
  el.hidden = !list.length;
  const act = el.querySelector(".tab.active");
  if (act && act.dataset.bwb !== prevActive) act.scrollIntoView({ inline: "nearest", block: "nearest" });
}
$("#tabs").addEventListener("click", (e) => {
  const x = e.target.closest("[data-close]");
  if (!x) return;
  e.preventDefault();
  const wasCurrent = x.dataset.close === currentBwb;
  closeRecent(x.dataset.close);
  if (wasCurrent) { const rest = loadRecent(); location.hash = rest.length ? recentHref(rest[rest.length - 1]) : "#/"; }
});

// Laatst geopende wetboeken in het geheugen: wisselen tussen tabbladen is dan direct
const regCache = new Map();
async function getRegeling(bwb, q) {
  const key = `${bwb}?${q}`;
  if (regCache.has(key)) { const v = regCache.get(key); regCache.delete(key); regCache.set(key, v); return v; }
  const r = await api(`/api/regeling/${bwb}?${q}`);
  regCache.set(key, r);
  while (regCache.size > 4) regCache.delete(regCache.keys().next().value);
  return r;
}

// ------------------------------------------------------------------ home
let wetten = null;
async function getWetten(force) {
  if (!wetten || force) { wetten = await api("/api/regelingen"); colorIdx = null; }
  return wetten;
}

// ------------------------------------------------------------------ APV per gemeente
// Alle gemeenten van de eenheid hebben een eigen APV. Op de homepage staat één APV-kaart: die van
// de gekozen gemeente (per apparaat bewaard, standaard Den Haag). Wisselen doe je op de APV-pagina.
const APV_KEY = "wetgeving.apv.v1", APV_DEFAULT = "CVDR11313";
const isApv = (w) => w?.groep === "apv";
const isApvId = (bwb) => isApv((wetten || []).find((w) => w.bwb_id === bwb));
const apvs = () => (wetten || []).filter(isApv).sort((a, b) => a.gemeente.localeCompare(b.gemeente, "nl"));
// Nog niets gekozen = null: de gebruiker kiest de eerste keer zelf een gemeente (#/apv)
function apvChosen() {
  let id = null; try { id = localStorage.getItem(APV_KEY); } catch (_) {}
  return apvs().some((w) => w.bwb_id === id) ? id : null;
}
function setApv(id) { try { localStorage.setItem(APV_KEY, id); } catch (_) {} }
// Lijst met alleen de gekozen APV, op de vaste plek van de APV
function withOneApv(list) {
  const ch = list.find((w) => w.bwb_id === (apvChosen() || APV_DEFAULT));
  let done = false;
  return list.flatMap((w) => (!isApv(w) ? [w] : done ? [] : ((done = true), [ch || w])));
}
// "apv", "apv delft", "2:48 apv den haag", of alleen de gemeente ("delft"). Zonder gemeente telt
// alleen de gekozen APV mee, zodat "2:48 apv" naar jouw gemeente gaat.
function apvScore(w, rest) {
  const r = fold(rest).replace(/\s+/g, " ").trim();
  const m = r.match(/^(apv|a\.p\.v\.?|algemene plaatselijke verordening)(?:\s+|$)(.*)$/);
  const gq = (m ? m[2] : r).replace(/^(van|voor)\s+/, "").replace(/^(de\s+)?gemeente\s+/, "").trim();
  const mine = w.bwb_id === apvChosen();
  if (!gq) return m && mine ? 3 : 0;
  const g = fold(w.gemeente), gw = g.split(/[^a-z0-9]+/).filter(Boolean);
  const hit = g.replace(/[^a-z0-9]/g, "").startsWith(gq.replace(/[^a-z0-9]/g, ""))
    || gq.split(/[^a-z0-9]+/).filter(Boolean).every((t) => gw.some((x) => x.startsWith(t)));
  if (hit) return m ? 3 : 1.5;
  return mine && !m ? wetScore(w, rest) : 0;
}
const citeScore = (w, rest) => (isApv(w) ? apvScore(w, rest) : wetScore(w, rest));

function cardHtml(w) {
  const meta = [];
  if (!w.aanwezig) meta.push(badge("b-historisch", "Wordt opgehaald"));
  else {
    if (w.artikelen) meta.push(`<span>${w.artikelen} artikelen</span>`);
    if (w.volgende_wijziging) meta.push(badge("b-toekomstig", "Wijzigt per " + nl(w.volgende_wijziging)));
    if (w.datum_intrekking) meta.push(badge("b-vervallen", "Ingetrokken"));
  }
  const afk = w.afkorting || w.naam;
  const inner = `<span class="afk" title="${esc(afk)}">${esc(afk)}</span>
    ${w.afkorting ? `<span class="name">${esc(w.naam)}</span>` : ""}
    ${w.omschrijving ? `<span class="desc">${esc(w.omschrijving)}</span>` : ""}
    <span class="meta">${meta.join("")}</span>`;
  return w.aanwezig ? `<a class="card" href="#/r/${w.bwb_id}">${inner}</a>` : `<div class="card pending" aria-disabled="true">${inner}</div>`;
}

function apvCardHtml(w) {
  const n = apvs().length;
  if (!apvChosen()) {  // eerste keer: naar de gemeentekeuze
    return `<a class="card" href="#/apv"><span class="afk">APV</span><span class="name">Kies eerst je gemeente</span>
      <span class="desc">Elke gemeente in de eenheid heeft een eigen APV. Kies er één; je keuze wordt op dit apparaat onthouden.</span>
      <span class="meta"><span>${n} gemeenten</span></span></a>`;
  }
  return cardHtml({ ...w, afkorting: "APV", naam: w.naam,
    omschrijving: `Openbare orde, overlast en evenementen in ${w.gemeente}.${n > 1 ? ` Wisselen kan bovenaan de APV.` : ""}` });
}

function matchWet(w, q) {
  const hay = `${w.afkorting || ""} ${w.naam || ""} ${w.omschrijving || ""}`.toLowerCase();
  const words = hay.split(/[^a-z0-9à-ÿ]+/);
  if (/^bwb[rv]\d+$/i.test(q.trim())) return w.bwb_id.toLowerCase().startsWith(q.trim().toLowerCase());
  // korte termen alleen aan het begin van een woord ("sr" vindt Sr, niet bestuursrecht)
  return q.toLowerCase().split(/\s+/).filter(Boolean).every((t) => t.length >= 4 ? hay.includes(t) : words.some((x) => x.startsWith(t)));
}

// "art 310 sr", "310 Sr", "25 ambt", "Sv 55b", "7:1 wvg" → { wet, nr }
// Het wetboek mag afgekort of half getypt zijn: eerst exacte afkorting, dan het begin van de
// afkorting, dan het begin van woorden uit de naam. Bij twijfel het wetboek dat het hoogst in de lijst staat.
const NR_RE = /^[0-9][0-9a-z:.\/]*$/i;
function wetScore(w, rest) {
  const r = fold(rest).replace(/\s+/g, " ").trim();
  if (!r) return 0;
  const afk = fold(w.afkorting || "");
  if (afk === r) return 3;
  if (afk.replace(/\s+/g, "").startsWith(r.replace(/\s+/g, ""))) return 2;
  const words = fold(`${w.afkorting || ""} ${w.naam || ""}`).split(/[^a-z0-9]+/).filter(Boolean);
  return r.split(" ").every((t) => words.some((x) => x.startsWith(t))) ? 1 : 0;
}
function parseCitation(q, list) {
  const s = q.trim().replace(/^art(ikel|\.)?\s*/i, "");
  const parts = s.split(/\s+/);
  if (parts.length < 2) return null;
  const tries = [];
  if (NR_RE.test(parts[0])) tries.push([parts[0], parts.slice(1).join(" ").replace(/^(van\s+(de|het)\s+)/i, "")]);
  if (NR_RE.test(parts[parts.length - 1])) tries.push([parts[parts.length - 1], parts.slice(0, -1).join(" ").replace(/\s*art(ikel|\.)?$/i, "")]);
  let best = null;
  for (const [nr, rest] of tries) {
    for (const w of list) {
      if (!w.aanwezig) continue;
      const sc = citeScore(w, rest);
      if (sc && (!best || sc > best.sc)) best = { wet: w, nr, sc };
    }
  }
  return best && { wet: best.wet, nr: best.nr };
}

async function viewHome(params) {
  document.title = "Wetgeving";
  const q0 = params.get("q") || "";
  let tab = params.get("tab") === "themas" ? "themas" : params.get("tab") === "wetboeken" ? "wetboeken" : homeTab();
  main.innerHTML = `<section class="hero">
      <h1 class="sr">Zoek in de wet</h1>
      <div class="bigsearch" id="bigsearch">${ICON_SEARCH}<label class="sr" for="hq">Zoek een wetboek, artikel of zin</label>
        <input id="hq" type="search" value="${esc(q0)}" placeholder="${narrow() ? "Zoek wetboek, artikel of zin" : "Zoek een wetboek, artikel of zin, bv. 310 Sr"}" autocomplete="off" enterkeyhint="search"
          role="combobox" aria-expanded="false" aria-controls="hdrop" aria-autocomplete="list">
        <button type="button" class="so-btn" id="sobtn" aria-label="Zoekopties" aria-haspopup="true" aria-expanded="false" aria-controls="sopop">
          <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><circle cx="12" cy="5" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="12" cy="19" r="1.8"/></svg></button>
        <div class="so-pop" id="sopop" role="group" aria-label="Zoekopties" hidden>
          <label>Geldend op <input type="date" id="hd" value="${esc(params.get("datum") || "")}"></label>
          <label><input type="checkbox" id="hv" ${params.get("vervallen") ? "checked" : ""}> Ook vervallen artikelen</label>
        </div>
        <div class="hdrop" id="hdrop" role="listbox" aria-label="Zoekresultaten" hidden><div id="jump"></div><div id="hits"></div></div></div>
    </section>
    <div id="recent"></div>
    <div class="section-h home-switch">
      <div class="seg seg-lg" role="tablist" aria-label="Overzicht">
        <button type="button" role="tab" data-tab="wetboeken" aria-selected="${tab === "wetboeken"}" aria-pressed="${tab === "wetboeken"}">Wetboeken</button>
        <button type="button" role="tab" data-tab="themas" aria-selected="${tab === "themas"}" aria-pressed="${tab === "themas"}">Thema’s</button>
      </div>
      <p id="gridp"></p></div>
    <h2 class="sr" id="gridh"></h2>
    <div class="grid" id="grid"><p class="loading">Laden…</p></div>`;
  const input = $("#hq");
  // Zoekbalk blijft bovenaan staan; zodra hij boven de inhoud zweeft (.stuck) krijgt hij een duidelijkere schaduw
  const hero = $(".hero");
  let heroTick = false;
  const heroStuck = () => {
    heroTick = false;
    if (!hero.isConnected) { window.removeEventListener("scroll", onHeroScroll); return; }
    hero.classList.toggle("stuck", window.scrollY > 0 && hero.getBoundingClientRect().top <= $(".nav").getBoundingClientRect().bottom + 11);
  };
  const onHeroScroll = () => { if (!heroTick) { heroTick = true; requestAnimationFrame(heroStuck); } };
  window.addEventListener("scroll", onHeroScroll, { passive: true });
  heroStuck();
  let list = [], themaList = [];
  try { list = await getWetten(true); } catch (e) { $("#grid").innerHTML = `<p class="err-box">${esc(e.message)}</p>`; }
  getThemas().then((t) => { themaList = t; renderJump(input.value.trim()); if (tab === "themas") renderGrid(); markTarget(); })
    .catch((e) => { if (tab === "themas") $("#grid").innerHTML = `<p class="err-box">${esc(e.message)}</p>`; });
  $$(".home-switch [data-tab]").forEach((b) => b.addEventListener("click", () => {
    tab = b.dataset.tab; saveHomeTab(tab);
    $$(".home-switch [data-tab]").forEach((x) => { x.setAttribute("aria-pressed", x === b); x.setAttribute("aria-selected", x === b); });
    setHashQuiet("/", { q: input.value.trim(), datum: $("#hd").value, vervallen: $("#hv").checked ? "1" : "", tab: tab === "themas" ? "themas" : "" });
    renderGrid();
    markTarget();
  }));

  const renderRecent = (q) => {
    const rec = loadRecent().slice().sort((a, b) => b.t - a.t);
    $("#recent").innerHTML = !q && rec.length ? `<div class="section-h"><h2>Verder lezen</h2></div>
      <div class="resume">${rec.map((x) => `<a class="resume-card" href="${recentHref(x)}"><b>${esc(x.afk || x.naam)}</b>
        <span>${esc(recentSub(x) || "Begin")}</span><small>${esc(x.naam)}</small></a>`).join("")}</div>` : "";
  };
  // De pagina zelf filtert niet mee: zoeken gebeurt alleen in de zwevende resultatenlijst
  const renderGrid = () => {
    renderRecent("");
    $("#grid").classList.toggle("tgrid", tab === "themas");
    if (tab === "themas") {
      $("#gridh").textContent = "Thema’s";
      $("#gridp").textContent = "Artikelen per onderwerp, uit alle wetboeken";
      $("#grid").innerHTML = themaList.length ? themaList.map(themaCardHtml).join("") : `<p class="loading">Laden…</p>`;
      return;
    }
    $("#gridh").textContent = "Wetboeken";
    $("#gridp").textContent = "Meest gebruikt bij de politie eerst";
    $("#grid").innerHTML = withOneApv(list).map((w) => (isApv(w) ? apvCardHtml(w) : cardHtml(w))).join("");
  };


  let seq = 0;
  const searchArticles = async (q, offset = 0) => {
    const box = $("#hits");
    if (!box || !input.isConnected) return;
    if (q.length < 3) { box.innerHTML = ""; return; }
    const my = ++seq;
    const datum = $("#hd").value, vervallen = $("#hv").checked;
    let r;
    try { r = await api(`/api/zoek?${qs({ q, datum, vervallen: vervallen ? "true" : "", offset, apv: apvChosen() || "-" })}`); } catch (e) {
      box.innerHTML = `<p class="err-box">${esc(e.message)}</p>`; return;
    }
    if (my !== seq || !input.isConnected) return;
    const items = r.resultaten.map((h) => `<li class="hit"><a href="#/r/${h.bwb_id}?${qs({ label: h.versie, pad: h.path })}">
        <div class="where">${esc(h.regeling_titel || h.bwb_id)}</div>
        <div class="title">${esc(h.kop || h.label || h.path)} ${h.status === "vervallen" ? badge("b-vervallen", "Vervallen") : ""}</div>
        <p class="frag">${fragment(h.fragment)}</p></a></li>`).join("");
    const head = `<div class="section-h"><h2>Artikelen</h2><p>Geldend op ${nl(r.peildatum)}</p></div>`;
    const body = items ? `<ul class="hits">${items}</ul>` : `<p class="empty">Geen artikelen met “${esc(q)}”. Probeer minder woorden of een woorddeel met *.</p>`;
    const more = r.meer ? `<p class="more"><button class="btn" id="more">Meer resultaten</button></p>` : "";
    if (offset) { $("#hits .hits").insertAdjacentHTML("beforeend", items); $("#more")?.parentElement.remove(); box.insertAdjacentHTML("beforeend", more); }
    else box.innerHTML = head + body + more;
    $("#more")?.addEventListener("click", () => searchArticles(q, offset + 30));
    markTarget();
    return r;
  };

  // Snelle resultaten bovenaan, meteen bij het typen: direct naar een artikel ("25 ambt"), of een
  // wetboek of thema waarvan de naam begint met wat je typt. Enter opent het bovenste resultaat.
  const renderJump = (q) => {
    const cite = q && parseCitation(q, list);
    const items = [];
    const apvZonderKeuze = !cite && !apvChosen() && q.match(/^(?:art(?:ikel|\.)?\s*)?(\S+)\s+(?:apv|algemene plaatselijke verordening)$/i);
    if (apvZonderKeuze && NR_RE.test(apvZonderKeuze[1])) items.push(`<a href="#/apv?${qs({ art: apvZonderKeuze[1] })}"><div class="where">Direct naar</div>
        <div class="title">Artikel ${esc(apvZonderKeuze[1])} APV: kies eerst je gemeente</div></a>`);
    else if (cite) items.push(`<a href="#/r/${cite.wet.bwb_id}?${qs({ art: cite.nr, kies: isApv(cite.wet) && cite.wet.bwb_id !== apvChosen() ? "1" : "" })}"><div class="where">Direct naar</div>
        <div class="title">Artikel ${esc(cite.nr)} ${esc(cite.wet.naam)}
        <span class="wt" style="--wc:${wetColor(cite.wet.bwb_id)}">${esc(cite.wet.afkorting)}</span></div></a>`);
    else if (q && q.length <= 40) {
      if (!apvChosen() && /^(apv|algemene pl)/.test(fold(q).trim()) && !list.some((w) => isApv(w) && apvScore(w, q)))
        items.push(`<a href="#/apv"><div class="where">Wetboek</div><div class="title">APV: kies eerst je gemeente</div></a>`);
      const sc = (w) => citeScore(w, q) || ((!isApv(w) || w.bwb_id === apvChosen()) && matchWet(w, q) ? 0.5 : 0);
      list.filter((w) => w.aanwezig && sc(w)).sort((a, b) => sc(b) - sc(a)).slice(0, 3)
        .forEach((w) => items.push(`<a href="#/r/${w.bwb_id}${isApv(w) && w.bwb_id !== apvChosen() ? "?kies=1" : ""}"><div class="where">Wetboek</div>
          <div class="title">${esc(w.naam)} <span class="wt" style="--wc:${wetColor(w.bwb_id)}">${esc(w.afkorting)}</span></div></a>`));
      const words = fold(q).split(/\s+/).filter(Boolean);
      // Alleen titel en trefwoorden, niet de omschrijving (anders vindt "artikel" elk thema)
      const hit = (txt) => { const tw = fold(txt).split(/[^a-z0-9]+/); return words.every((x) => tw.some((y) => y.startsWith(x))); };
      const inTitel = (t) => hit(t.titel), inTref = (t) => (t.trefwoorden || []).some(hit);
      themaList.filter((t) => inTitel(t) || inTref(t)).sort((a, b) => inTitel(b) - inTitel(a))
        .slice(0, 2).forEach((t) => items.push(`<a href="#/thema/${esc(t.id)}"><div class="where">Thema</div>
          <div class="title">${esc(t.titel)}</div></a>`));
    }
    $("#jump").innerHTML = items.length ? `<ul class="hits jump">${items.map((x) => `<li class="hit">${x}</li>`).join("")}</ul>` : "";
  };

  // Zoekresultaten zweven onder de zoekbalk. Eén resultaat is geselecteerd (standaard het bovenste);
  // pijltjes verschuiven de selectie, Enter opent hem, Esc of ernaast klikken sluit de lijst.
  let selIdx = 0;
  const dropLinks = () => $$("#hdrop .hits a");
  const target = () => (input.value.trim() ? dropLinks()[selIdx] || dropLinks()[0] || null : null);
  const setOpen = (open) => {
    const d = $("#hdrop");
    open = open && !!input.value.trim() && !!($("#jump").innerHTML || $("#hits").innerHTML);
    d.hidden = !open;
    input.setAttribute("aria-expanded", String(open));
    $("#bigsearch").classList.toggle("open", open);
  };
  const markTarget = () => {
    const links = dropLinks();
    if (selIdx >= links.length) selIdx = 0;
    $$(".enter-target").forEach((x) => { x.classList.remove("enter-target"); x.removeAttribute("aria-selected"); });
    const t = target();
    if (t) { t.classList.add("enter-target"); t.setAttribute("aria-selected", "true"); }
    if (t && links.includes(t)) {
      input.setAttribute("aria-activedescendant", t.id || (t.id = `hres-${links.indexOf(t)}`));
      const d = $("#hdrop"), r = t.getBoundingClientRect(), dr = d.getBoundingClientRect();  // alleen binnen de lijst scrollen
      if (r.top < dr.top) d.scrollTop -= dr.top - r.top + 8; else if (r.bottom > dr.bottom) d.scrollTop += r.bottom - dr.bottom + 8;
    }
    else input.removeAttribute("aria-activedescendant");
    setOpen(document.activeElement === input || $("#hdrop").contains(document.activeElement));
  };


  const update = debounce(() => {
    if (!input.isConnected) return;  // pagina al verlaten (bv. met Enter)
    const q = input.value.trim();
    setHashQuiet("/", { q, datum: $("#hd").value, vervallen: $("#hv").checked ? "1" : "", tab: tab === "themas" ? "themas" : "" });
    searchArticles(q);
  }, 300);
  const onInput = () => { const q = input.value.trim(); selIdx = 0; renderJump(q); markTarget(); update(); };
  input.addEventListener("input", onInput);
  input.addEventListener("keydown", async (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      const n = dropLinks().length;
      if (!n) return;
      e.preventDefault();
      selIdx = (selIdx + (e.key === "ArrowDown" ? 1 : n - 1)) % n;
      markTarget();
      return;
    }
    if (e.key === "Escape" && !$("#hdrop").hidden) { e.preventDefault(); setOpen(false); return; }
    if (e.key !== "Enter") return;
    e.preventDefault();
    const q = input.value.trim();
    let t = target();
    if (!t && q.length >= 3) { await searchArticles(q); t = target(); }  // nog geen resultaten: eerst zoeken
    if (t) location.hash = t.getAttribute("href");
  });
  // Zoekopties achter het menu rechts in de zoekbalk; een stip op de knop als er een optie aan staat
  const sobtn = $("#sobtn"), sopop = $("#sopop");
  const soMark = () => sobtn.classList.toggle("on", !!$("#hd").value || $("#hv").checked);
  const soOpen = (o) => { sopop.hidden = !o; sobtn.setAttribute("aria-expanded", String(o)); if (o) setOpen(false); };
  sobtn.addEventListener("click", () => soOpen(sopop.hidden));
  sopop.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); soOpen(false); sobtn.focus(); } });
  document.addEventListener("pointerdown", function soOut(e) {
    if (!sobtn.isConnected) { document.removeEventListener("pointerdown", soOut); return; }
    if (!sopop.hidden && !e.target.closest("#sopop, #sobtn")) soOpen(false);
  });
  soMark();
  $("#hd").addEventListener("change", () => { soMark(); update(); });
  $("#hv").addEventListener("change", () => { soMark(); update(); });
  input.addEventListener("focus", () => { soOpen(false); setOpen(true); });
  const outside = (e) => {
    if (!$("#bigsearch")) { document.removeEventListener("pointerdown", outside); return; }
    if (!$("#bigsearch").contains(e.target)) setOpen(false);
  };
  document.addEventListener("pointerdown", outside);
  $("#hdrop").addEventListener("pointermove", (e) => {
    const a = e.target.closest(".hits a"); if (!a) return;
    const i = dropLinks().indexOf(a);
    if (i >= 0 && i !== selIdx) { selIdx = i; markTarget(); }
  });
  renderJump(q0);
  renderGrid();
  markTarget();
  if (q0) searchArticles(q0);
  onSyncDone = async () => { if (!$("#grid")) return; list = await getWetten(true); renderGrid(); };
  if (!q0 && matchMedia("(min-width: 700px)").matches) input.focus();
}

// ------------------------------------------------------------------ thema's
const HOMETAB_KEY = "wetgeving.hometab";
function homeTab() { try { return localStorage.getItem(HOMETAB_KEY) === "themas" ? "themas" : "wetboeken"; } catch (_) { return "wetboeken"; } }
function saveHomeTab(t) { try { localStorage.setItem(HOMETAB_KEY, t); } catch (_) {} }
let themasP = null;
function getThemas() { if (!themasP) themasP = api("/api/themas").catch((e) => { themasP = null; throw e; }); return themasP; }

// Vaste kleur per wetboek (volgorde van de wetboekenlijst), zodat WVW 1994 overal dezelfde kleur heeft.
const WET_KLEUREN = ["#2d5f9a", "#8a4a96", "#9a5b1c", "#1e7566", "#a8394a", "#5a6e22", "#5546b8", "#22748f", "#7a5a3a", "#3f6b47"];
let colorIdx = null;
function wetColor(bwb) {
  if (!colorIdx && wetten) {  // alle APV's delen de plek (en kleur) van de APV-kaart
    colorIdx = new Map();
    let apvAt = null;
    wetten.filter((w) => !isApv(w) || w.bwb_id === APV_DEFAULT).forEach((w, i) => colorIdx.set(w.bwb_id, i));
    apvAt = colorIdx.get(APV_DEFAULT);
    if (apvAt != null) wetten.filter(isApv).forEach((w) => colorIdx.set(w.bwb_id, apvAt));
  }
  const i = colorIdx?.get(bwb) ?? -1;
  const k = i >= 0 ? i : [...bwb].reduce((a, c) => a + c.charCodeAt(0), 0);
  return WET_KLEUREN[k % WET_KLEUREN.length];
}
const wetTag = (w, extra = "") => `<span class="wt" style="--wc:${wetColor(w.bwb)}" title="${esc(w.naam)}">${esc(w.afkorting)}${extra}</span>`;

function matchThema(t, q) {
  const hay = fold(`${t.titel} ${t.samenvatting} ${(t.trefwoorden || []).join(" ")} ${t.wetten.map((w) => w.afkorting).join(" ")}`);
  const words = hay.split(/[^a-z0-9]+/);
  return fold(q).split(/\s+/).filter(Boolean).every((x) => x.length >= 4 ? hay.includes(x) : words.some((w) => w.startsWith(x)));
}

function themaCardHtml(t) {
  return `<a class="card tcard-home" href="#/thema/${esc(t.id)}">
    <span class="t-title">${esc(t.titel)}</span>
    <span class="desc">${esc(t.samenvatting)}</span>
    <span class="meta"><span class="wts">${t.wetten.map((w) => wetTag(w)).join("")}</span><span class="cnt">${t.artikelen} artikelen</span></span>
  </a>`;
}

const slug = (s) => fold(String(s)).replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
const artKey = (a, w) => [slug(w.afkorting), slug(a.nr), ...(a.leden || [])].join("-");
const ledenTekst = (l) => !l?.length ? "" : (l.length === 1 ? "lid " : "leden ") + l.join(", ").replace(/, ([^,]*)$/, " en $1");

// Thema's gebruiken de APV-artikelen van Den Haag. Heb je een andere gemeente gekozen, dan zeggen we dat.
function apvElders(bwb) {
  const ch = apvChosen();
  if (!isApvId(bwb) || ch === bwb) return "";
  const w = (wetten || []).find((x) => x.bwb_id === bwb), mine = (wetten || []).find((x) => x.bwb_id === ch);
  if (!mine) return `<p class="tc-apv">Dit artikel komt uit de APV van ${esc(w.gemeente)}. Elke gemeente heeft een eigen APV, met mogelijk andere regels en nummers.
    <a href="#/apv">Kies je gemeente</a></p>`;
  return `<p class="tc-apv">Dit artikel komt uit de APV van ${esc(w.gemeente)}. In ${esc(mine.gemeente)} geldt een eigen APV, met mogelijk andere regels en nummers.
    <a href="#/r/${ch}">Bekijk de APV van ${esc(mine.gemeente)}</a></p>`;
}
function themaArtHtml(a, w, t) {
  const key = artKey(a, w);
  const fut = t.toekomstig?.[a.wet];
  const b = [];
  if (!a.gevonden) b.push(badge("b-err", a.html ? `${ledenTekst(a.leden)} niet gevonden` : "Niet gevonden in de geldende tekst"));
  if (a.status === "vervallen") b.push(badge("b-vervallen", "Vervallen"));
  if (a.toekomst === "gewijzigd" && fut) b.push(`<a class="badge b-toekomstig" href="#/r/${a.wet}/historie?pad=${encodeURIComponent(a.path)}">Wijzigt per ${nl(fut.geldig_van)}</a>`);
  if (a.toekomst === "verdwijnt" && fut) b.push(badge("b-toekomstig", "Vervalt per " + nl(fut.geldig_van)));
  const titel = a.titel && a.titel !== a.nr ? `<span class="tc-titel">${esc(a.titel)}</span>` : "";
  return `<article class="tcard" id="${esc(key)}" data-wet="${esc(a.wet)}" style="--wc:${wetColor(a.wet)}" ${a.leden?.length ? `data-leden="${esc(a.leden.join(","))}"` : ""}>
    <header class="tc-head">
      <a class="wt" href="#/r/${a.wet}" title="Open ${esc(w.naam)}">${esc(w.afkorting)}</a>
      <h3>Artikel ${esc(a.nr)}${a.leden?.length ? `<span class="tc-leden">, ${esc(ledenTekst(a.leden))}</span>` : ""}</h3>
      <span class="badges">${b.join("")}</span>
    </header>
    <p class="tc-naam">${esc(w.naam)}${titel ? " · " : ""}${titel}</p>
    <p class="tc-why">${esc(a.toelichting)}</p>
    ${apvElders(a.wet)}
    ${a.html ? `<div class="law">${a.html}</div>` : `<p class="empty">Dit artikel staat niet in de geldende versie van ${esc(w.afkorting)}. Mogelijk is het vernummerd of vervallen. <a href="#/r/${a.wet}?art=${encodeURIComponent(a.nr)}">Zoek in ${esc(w.afkorting)}</a></p>`}
    <footer class="tc-tools">
      ${a.path ? `<a href="#/r/${a.wet}?${qs({ pad: a.path })}">Lees verder in ${esc(w.afkorting)}</a>` : ""}
      ${a.wetten_url ? `<a href="${esc(a.wetten_url)}" target="_blank" rel="noopener">Bron</a>` : ""}
      ${a.path ? `<a href="#/r/${a.wet}/historie?pad=${encodeURIComponent(a.path)}">Historie</a>` : ""}
      <button type="button" data-copy="${esc(key)}">Kopieer link</button>
      ${a.html ? pinBtn(a.wet, a.nr) : ""}
    </footer>
  </article>`;
}

// Alleen de genoemde leden tonen; de rest van het artikel staat achter één knop.
function focusLeden(card) {
  const want = (card.dataset.leden || "").split(",").filter(Boolean);
  if (!want.length) return;
  const leden = $$(".law .x-lid", card).filter((l) => !l.parentElement.closest(".x-lid"));
  const lidNr = (l) => ($(".x-lidnr", l)?.textContent || "").trim().replace(/\.$/, "");
  const rest = leden.filter((l) => !want.includes(lidNr(l)));
  if (!rest.length || rest.length === leden.length) return;
  rest.forEach((l) => l.classList.add("rest"));
  const nrs = rest.map(lidNr);
  const btn = document.createElement("button");
  btn.type = "button"; btn.className = "tc-more";
  btn.textContent = `Toon hele artikel (ook ${ledenTekst(nrs)})`;
  btn.addEventListener("click", () => {
    const open = card.classList.toggle("all");
    btn.textContent = open ? "Alleen " + ledenTekst(want) : `Toon hele artikel (ook ${ledenTekst(nrs)})`;
  });
  $(".law", card).after(btn);
}

async function viewThema(id, params) {
  main.innerHTML = `<p class="loading">Laden…</p>`;
  let t;
  try { [t] = await Promise.all([api(`/api/thema/${encodeURIComponent(id)}`), getWetten().catch(() => null)]); }
  catch (e) { main.innerHTML = `<p class="err-box">${esc(e.message)} <a href="#/?tab=themas">Naar alle thema’s</a></p>`; return; }
  document.title = `${t.titel} — Wetgeving`;
  const W = Object.fromEntries(t.wetten.map((w) => [w.bwb, w]));
  const index = t.onderdelen.map((o, i) => `<div class="ti-sec"><a class="ti-h" href="#s-${i}" data-goto="s-${i}">${esc(o.sectie)}</a>
      ${o.artikelen.map((a) => `<a class="ti-a" href="#${esc(artKey(a, W[a.wet]))}" data-goto="${esc(artKey(a, W[a.wet]))}" data-wet="${esc(a.wet)}">
        ${wetTag(W[a.wet])}<span>${esc(a.nr)}${a.leden?.length ? `<small> ${esc(a.leden.length === 1 ? "lid " + a.leden[0] : "lid " + a.leden.join(", "))}</small>` : ""}</span></a>`).join("")}</div>`).join("");
  const body = t.onderdelen.map((o, i) => `<section class="th-sec" id="s-${i}">
      <h2>${esc(o.sectie)}<span>${o.artikelen.length}</span></h2>
      ${o.artikelen.map((a) => themaArtHtml(a, W[a.wet], t)).join("")}
    </section>`).join("");
  main.innerHTML = `<div class="th-head">
      <h1>${esc(t.titel)}</h1>
      <p class="lede">${esc(t.samenvatting)}</p>
      <div class="th-wetten" role="group" aria-label="Toon artikelen uit">
        ${t.wetten.map((w) => `<button type="button" class="wbtn" data-filter="${esc(w.bwb)}" aria-pressed="false" style="--wc:${wetColor(w.bwb)}">
          <b>${esc(w.afkorting)}</b><span>${esc(w.naam)}</span><i>${w.aantal}</i></button>`).join("")}
      </div>
      ${t.letop ? `<p class="wb-notice past">${esc(t.letop)}</p>` : ""}
      <p class="th-note">De korte toelichting bij elk artikel is een eigen samenvatting, geen wettekst. De wettekst is de geldende tekst uit het BWB (wetten) of de CVDR (APV).</p>
    </div>
    <div class="wb th">
      <nav class="toc th-toc" id="toc" aria-label="Artikelen in dit thema">${index}</nav>
      <div class="th-body">${body}</div>
    </div>`;
  $$(".tcard[data-leden]").forEach(focusLeden);
  $$(".tcard").forEach((c) => setImages(c, c.dataset.wet, t.onderdelen.flatMap((o) => o.artikelen).find((a) => a.wet === c.dataset.wet)?.versie || ""));

  // Filter op wetboek
  let filter = null;
  const applyFilter = () => {
    $$(".th-wetten [data-filter]").forEach((b) => b.setAttribute("aria-pressed", b.dataset.filter === filter));
    $$(".tcard, .ti-a").forEach((el) => (el.hidden = !!filter && el.dataset.wet !== filter));
    $$(".th-sec").forEach((s) => (s.hidden = !$(".tcard:not([hidden])", s)));
    $$(".ti-sec").forEach((s) => (s.hidden = !$(".ti-a:not([hidden])", s)));
    $(".th-wetten").classList.toggle("filtering", !!filter);
  };
  $(".th-wetten").addEventListener("click", (e) => {
    const b = e.target.closest("[data-filter]"); if (!b) return;
    filter = filter === b.dataset.filter ? null : b.dataset.filter; applyFilter();
  });

  const goto = (key, smooth = true) => {
    const el = document.getElementById(key); if (!el) return;
    if (el.hidden) { filter = null; applyFilter(); }
    el.scrollIntoView({ block: "start", behavior: smooth && !matchMedia("(prefers-reduced-motion: reduce)").matches ? "smooth" : "auto" });
    if (el.classList.contains("tcard")) { el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash"); }
    setHashQuiet(`/thema/${t.id}`, { k: key });
  };
  $("#toc").addEventListener("click", (e) => { const a = e.target.closest("[data-goto]"); if (!a) return; e.preventDefault(); goto(a.dataset.goto); });
  $(".th-body").addEventListener("click", async (e) => {
    const copy = e.target.closest("[data-copy]"); if (!copy) return;
    const url = `${location.origin}${location.pathname}#/thema/${t.id}?${qs({ k: copy.dataset.copy })}`;
    try { await navigator.clipboard.writeText(url); copy.textContent = "Gekopieerd"; setTimeout(() => (copy.textContent = "Kopieer link"), 1500); }
    catch (_) { prompt("Kopieer deze link", url); }
  });

  // Waar ben ik: markeer het artikel bovenaan in de index
  const cards = $$(".tcard"), links = new Map($$(".ti-a").map((a) => [a.dataset.goto, a]));
  const spy = () => {
    const line = 56 + 24;
    let cur = null;
    for (const c of cards) { if (c.hidden) continue; if (c.getBoundingClientRect().top - line <= 0) cur = c; else break; }
    cur = cur || cards.find((c) => !c.hidden);
    links.forEach((a, k) => a.classList.toggle("here", k === cur?.id));
  };
  const onScroll = () => requestAnimationFrame(spy);
  window.addEventListener("scroll", onScroll, { passive: true });
  wbCleanup = () => window.removeEventListener("scroll", onScroll);
  spy();

  if (params.get("k") && document.getElementById(params.get("k"))) goto(params.get("k"), false);
  else window.scrollTo(0, 0);
}

// ------------------------------------------------------------------ vastgezette artikelen
// Per apparaat bewaard (localStorage). Een pin verwijst naar wetboek + artikelnummer en toont
// altijd de geldende tekst. Volgorde = volgorde in de lijst (sleepbaar op #/vastgezet).
const PIN_KEY = "wetgeving.pins.v1", PIN_MAX = 8;
function loadPins() { try { return JSON.parse(localStorage.getItem(PIN_KEY)) || []; } catch (_) { return []; } }
function savePins(list) { try { localStorage.setItem(PIN_KEY, JSON.stringify(list)); } catch (_) {} renderPinState(); }
const pinKey = (bwb, nr) => `${bwb}|${String(nr).toLowerCase()}`;
const isPinned = (bwb, nr) => loadPins().some((p) => pinKey(p.bwb, p.nr) === pinKey(bwb, nr));
function togglePin(bwb, nr) {
  const list = loadPins();
  const i = list.findIndex((p) => pinKey(p.bwb, p.nr) === pinKey(bwb, nr));
  if (i >= 0) list.splice(i, 1);
  else if (list.length >= PIN_MAX) return false;
  else { list.push({ bwb, nr: String(nr), t: Date.now() }); pinsUndo = null; }
  savePins(list);
  return true;
}
// Alles in één keer losmaken; tot je iets nieuws vastzet kun je dat ongedaan maken
let pinsUndo = null;
function clearPins() { const list = loadPins(); if (!list.length) return; pinsUndo = list; savePins([]); }
function undoClear() { if (pinsUndo) { savePins(pinsUndo); pinsUndo = null; } }
const undoHtml = () => pinsUndo ? `<p class="pd-undo">${pinsUndo.length} artikel${pinsUndo.length === 1 ? "" : "en"} losgemaakt. <button type="button" data-undo-clear>Ongedaan maken</button></p>` : "";
document.addEventListener("click", (e) => {
  if (e.target.closest("[data-clear-pins]")) clearPins();
  else if (e.target.closest("[data-undo-clear]")) undoClear();
  else return;
  if (drawerOpen()) renderDrawer();
  if ($("#pgrid")) { $("#pgrid").innerHTML = ""; viewVastgezet(); }
});
const pinBtn = (bwb, nr, cls = "") => {
  const on = isPinned(bwb, nr);
  return `<button type="button" class="pin-toggle ${cls}" data-pin="${esc(bwb)}" data-pin-nr="${esc(nr)}" aria-pressed="${on}">`
    + `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 4.5l4.5 4.5-3.5 1.5-3 3 .5 4-1.5 1.5-3-3L5 20l-1-1 4-4-3-3L6.5 10.5l4 .5 3-3z"/></svg>`
    + `<span>${on ? "Vastgezet" : "Vastzetten"}</span></button>`;
};
// Alle knoppen en de teller in de topbalk bijwerken
function renderPinState() {
  const n = loadPins().length;
  const b = $("#pinbtn");
  $$("[data-clear-pins]").forEach((x) => (x.hidden = !n));
  if (b) { b.hidden = !n && !drawerOpen(); $("#pincount").textContent = n; b.setAttribute("aria-label", `Vastgezet, ${n} artikel${n === 1 ? "" : "en"}`); }
  $$("[data-pin]").forEach((x) => {
    const on = isPinned(x.dataset.pin, x.dataset.pinNr);
    x.setAttribute("aria-pressed", on);
    const full = !on && n >= PIN_MAX;
    x.querySelector("span").textContent = on ? "Vastgezet" : full ? `Vol (${PIN_MAX})` : "Vastzetten";
    x.title = full ? `Je kunt ${PIN_MAX} artikelen vastzetten. Maak er eerst een los.` : on ? "Losmaken" : "Vastzetten";
  });
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-pin]");
  if (!b) return;
  e.preventDefault();
  togglePin(b.dataset.pin, b.dataset.pinNr);
});
window.addEventListener("storage", (e) => { if (e.key === PIN_KEY) { renderPinState(); if (drawerOpen()) renderDrawer(); } });

// Tekst van een vastgezet artikel: altijd uit de geldende versie
async function pinArticle(p) {
  const [r, ws] = await Promise.all([getRegeling(p.bwb, ""), getWetten().catch(() => [])]);
  const w = (ws || []).find((x) => x.bwb_id === p.bwb) || {};
  const n = r.versie ? findArt(r.nodes || [], p.nr) : null;
  return { ...p, n, versie: r.versie, afk: w.afkorting || r.regeling?.afkorting || p.bwb,
           naam: r.regeling?.citeertitel || w.naam || p.bwb };
}
const pinHead = (a) => `<span class="wt" style="--wc:${wetColor(a.bwb)}">${esc(a.afk)}</span>
  <span class="ph-nr">Artikel ${esc(a.nr)}</span>${a.n?.titel && a.n.titel !== a.nr ? `<span class="ph-titel">${esc(a.n.titel)}</span>` : ""}`;
const pinBody = (a) => a.n ? `<div class="law">${a.n.html || ""}</div>`
  : `<p class="empty">Artikel ${esc(a.nr)} staat niet (meer) in de geldende tekst van ${esc(a.afk)}.</p>`;
const pinLinks = (a) => `${a.n ? `<a href="#/r/${a.bwb}?${qs({ pad: a.n.path })}" data-close-drawer>Ga naar artikel</a>` : ""}
  <button type="button" data-unpin="${esc(a.bwb)}" data-pin-nr="${esc(a.nr)}">Losmaken</button>`;
document.addEventListener("click", (e) => {
  const u = e.target.closest("[data-unpin]");
  if (!u) return;
  togglePin(u.dataset.unpin, u.dataset.pinNr);
  if (drawerOpen()) renderDrawer();
  if ($("#pgrid")) viewVastgezet();
});

// ---- Paneel: valt over de inhoud heen; alle artikelen uitgeklapt, los in te klappen
const drawerClosed = new Set();  // artikelen die je zelf hebt ingeklapt (standaard alles uitgeklapt)
let drawerReturn = null;
const drawerOpen = () => !$("#pindrawer").hidden;
function openDrawer() {
  drawerReturn = document.activeElement;
  $("#pindrawer").hidden = false;
  document.documentElement.classList.add("no-scroll");
  requestAnimationFrame(() => $("#pindrawer").classList.add("open"));
  renderDrawer().then(() => $(".pd-close")?.focus());
}
function closeDrawer() {
  const d = $("#pindrawer");
  d.classList.remove("open");
  document.documentElement.classList.remove("no-scroll");
  const done = () => { d.hidden = true; renderPinState(); };
  matchMedia("(prefers-reduced-motion: reduce)").matches ? done() : setTimeout(done, 200);
  drawerReturn?.focus?.();
}
async function renderDrawer() {
  const pins = loadPins();
  const box = $("#pd-list");
  if (!pins.length) { box.innerHTML = undoHtml() || `<p class="pd-empty">Zet een artikel vast met de knop Vastzetten bij het artikel. Het blijft hier staan, ook als je naar een ander wetboek gaat.</p>`; return; }
  box.innerHTML = pins.map((p) => {
    const k = pinKey(p.bwb, p.nr), open = !drawerClosed.has(k);
    return `<section class="pd-item${open ? " open" : ""}" data-key="${esc(k)}" style="--wc:${wetColor(p.bwb)}">
      <button type="button" class="pd-head" aria-expanded="${open}"><span class="pd-h">${pinHead({ ...p, afk: p.bwb })}</span>
        <svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg></button>
      <div class="pd-body"${open ? "" : " hidden"}><p class="loading">Laden…</p></div></section>`;
  }).join("");
  await Promise.all(pins.map(async (p) => {
    const el = $(`.pd-item[data-key="${CSS.escape(pinKey(p.bwb, p.nr))}"]`, box);
    try {
      const a = await pinArticle(p);
      $(".pd-h", el).innerHTML = pinHead(a);
      $(".pd-body", el).innerHTML = pinBody(a) + `<div class="pd-tools">${pinLinks(a)}</div>`;
      if (a.versie) setImages(el, a.bwb, a.versie.label);
    } catch (err) { $(".pd-body", el).innerHTML = `<p class="err-box">${esc(err.message)}</p>`; }
  }));
}
function wireDrawer() {
  $("#pinbtn").addEventListener("click", () => (drawerOpen() ? closeDrawer() : openDrawer()));
  const d = $("#pindrawer");
  d.addEventListener("click", (e) => {
    if (e.target === d || e.target.closest(".pd-close") || e.target.closest("[data-close-drawer]")) { if (e.target.closest("a")) { closeDrawer(); return; } closeDrawer(); return; }
    const h = e.target.closest(".pd-head");
    if (!h) return;
    const item = h.closest(".pd-item"), open = !item.classList.contains("open");
    item.classList.toggle("open", open);
    h.setAttribute("aria-expanded", String(open));
    $(".pd-body", item).hidden = !open;
    open ? drawerClosed.delete(item.dataset.key) : drawerClosed.add(item.dataset.key);
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && drawerOpen()) closeDrawer(); });
  // Focus binnen het paneel houden
  d.addEventListener("keydown", (e) => {
    if (e.key !== "Tab") return;
    const f = $$("a[href], button:not([hidden])", $(".pd-panel", d)).filter((x) => x.offsetParent);
    if (!f.length) return;
    if (e.shiftKey && document.activeElement === f[0]) { e.preventDefault(); f[f.length - 1].focus(); }
    else if (!e.shiftKey && document.activeElement === f[f.length - 1]) { e.preventDefault(); f[0].focus(); }
  });
}

// ---- Pagina: alle vastgezette artikelen naast elkaar, sleepbaar
// Eerste keer (of via de kaart): gemeente kiezen. Geen pop-up, gewoon een pagina.
async function viewApvKiezen(params) {
  document.title = "Kies je gemeente — Wetgeving";
  await getWetten();
  const art = params.get("art");
  main.innerHTML = `<div class="page-h"><h1>Kies je gemeente</h1>
      <p>Elke gemeente in de eenheid Den Haag heeft een eigen APV. Je keuze wordt op dit apparaat onthouden; wisselen kan later bovenaan de APV.</p></div>
    <input id="apvq" class="apv-q" type="search" placeholder="Zoek gemeente" autocomplete="off" aria-label="Zoek gemeente">
    <ul class="apv-list" id="apvlist"></ul>`;
  const render = () => {
    const words = fold($("#apvq").value).split(/[^a-z0-9]+/).filter(Boolean);
    const list = apvs().filter((w) => { const gw = fold(w.gemeente).split(/[^a-z0-9]+/); return words.every((t) => gw.some((x) => x.startsWith(t))); });
    $("#apvlist").innerHTML = list.length ? list.map((w) => `<li>${w.aanwezig
      ? `<a href="#/r/${w.bwb_id}?${qs({ kies: "1", art: art || "" })}" data-apv="${esc(w.bwb_id)}">${esc(w.gemeente)}</a>`
      : `<span aria-disabled="true">${esc(w.gemeente)} <small>wordt opgehaald</small></span>`}</li>`).join("")
      : `<li class="none">Geen gemeente gevonden</li>`;
  };
  render();
  $("#apvq").addEventListener("input", render);
  $("#apvq").addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    const a = $("#apvlist a"); if (a) { e.preventDefault(); location.hash = a.getAttribute("href"); }
  });
}

async function viewVastgezet() {
  document.title = "Vastgezet — Wetgeving";
  const pins = loadPins();
  if (!$("#pgrid")) main.innerHTML = `<div class="page-h vz-h"><h1>Vastgezet</h1>
      <p>Je vastgezette artikelen naast elkaar, steeds in de geldende tekst. Sleep een artikel aan het greepje om de volgorde te veranderen.</p>
      <button type="button" class="btn vz-clear" data-clear-pins hidden>Alles losmaken</button></div>
    <div class="pgrid" id="pgrid"></div>`;
  const grid = $("#pgrid");
  renderPinState();
  if (!pins.length) { grid.innerHTML = undoHtml() ? `<div class="vz-empty">${undoHtml()}</div>` : `<div class="pd-empty vz-empty"><p>Nog niets vastgezet. Open een wetboek of thema en kies Vastzetten bij een artikel.</p><a class="btn" href="#/">Naar wetboeken</a></div>`; return; }
  grid.innerHTML = pins.map((p) => `<article class="pcard" data-key="${esc(pinKey(p.bwb, p.nr))}" style="--wc:${wetColor(p.bwb)}">
      <header class="pc-head"><button type="button" class="grip" aria-label="Verplaats artikel ${esc(p.nr)} (pijltjestoetsen)">
        <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="9" cy="6" r="1.4"/><circle cx="15" cy="6" r="1.4"/><circle cx="9" cy="12" r="1.4"/><circle cx="15" cy="12" r="1.4"/><circle cx="9" cy="18" r="1.4"/><circle cx="15" cy="18" r="1.4"/></svg></button>
        <span class="pc-h">${pinHead({ ...p, afk: p.bwb })}</span></header>
      <p class="pc-naam"></p>
      <div class="pc-body"><p class="loading">Laden…</p></div>
      <footer class="pc-tools"></footer></article>`).join("");
  pins.forEach(async (p) => {
    const el = $(`.pcard[data-key="${CSS.escape(pinKey(p.bwb, p.nr))}"]`, grid);
    try {
      const a = await pinArticle(p);
      $(".pc-h", el).innerHTML = pinHead(a);
      $(".pc-naam", el).textContent = a.naam;
      $(".pc-body", el).innerHTML = pinBody(a);
      $(".pc-tools", el).innerHTML = pinLinks(a);
      if (a.versie) setImages(el, a.bwb, a.versie.label);
    } catch (err) { $(".pc-body", el).innerHTML = `<p class="err-box">${esc(err.message)}</p>`; }
  });
  wireGridDrag(grid);
}
// Kaarten schuiven zichtbaar naar hun nieuwe plek (FLIP), zodat je ziet wat er verplaatst
function flip(cards, change) {
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const before = new Map(cards.map((c) => [c, c.getBoundingClientRect()]));
  change();
  if (reduce) return;
  cards.forEach((c) => {
    const a = before.get(c), b = c.getBoundingClientRect();
    const dx = a.left - b.left, dy = a.top - b.top;
    if (!dx && !dy) return;
    c.animate([{ transform: `translate(${dx}px, ${dy}px)` }, { transform: "none" }], { duration: 180, easing: "ease-out" });
  });
}
function saveGridOrder(grid) {
  const by = new Map(loadPins().map((p) => [pinKey(p.bwb, p.nr), p]));
  savePins($$(".pcard", grid).map((c) => by.get(c.dataset.key)).filter(Boolean));
}
function wireGridDrag(grid) {
  if (grid.dataset.wired) return;
  grid.dataset.wired = "1";
  let card = null, raf = 0, lastY = 0;
  const autoscroll = () => {
    const edge = 70, v = lastY < edge ? -(edge - lastY) / 3 : lastY > innerHeight - edge ? (lastY - innerHeight + edge) / 3 : 0;
    if (v) window.scrollBy(0, v);
    raf = card ? requestAnimationFrame(autoscroll) : 0;
  };
  grid.addEventListener("pointerdown", (e) => {
    const g = e.target.closest(".grip");
    if (!g || e.button !== 0) return;
    e.preventDefault();
    card = g.closest(".pcard");
    card.classList.add("dragging");
    grid.classList.add("sorting");
    g.setPointerCapture(e.pointerId);
    lastY = e.clientY; raf = requestAnimationFrame(autoscroll);
  });
  grid.addEventListener("pointermove", (e) => {
    if (!card) return;
    lastY = e.clientY;
    const over = document.elementsFromPoint(e.clientX, e.clientY).find((x) => x.classList?.contains("pcard") && x !== card);
    // Een kaart die nog naar zijn nieuwe plek schuift telt niet: anders springt hij heen en weer
    if (!over || over.getAnimations().some((a) => a.playState === "running")) return;
    const cards = $$(".pcard", grid);
    const before = cards.indexOf(over) < cards.indexOf(card);
    flip(cards, () => (before ? over.before(card) : over.after(card)));
  });
  const end = () => {
    if (!card) return;
    card.classList.remove("dragging"); grid.classList.remove("sorting");
    card = null; cancelAnimationFrame(raf);
    saveGridOrder(grid);
  };
  grid.addEventListener("pointerup", end);
  grid.addEventListener("pointercancel", end);
  // Toetsenbord: greepje focussen, pijltjes verplaatsen
  grid.addEventListener("keydown", (e) => {
    const g = e.target.closest(".grip");
    if (!g) return;
    const c = g.closest(".pcard");
    if (["ArrowUp", "ArrowLeft"].includes(e.key) && c.previousElementSibling) c.previousElementSibling.before(c);
    else if (["ArrowDown", "ArrowRight"].includes(e.key) && c.nextElementSibling) c.nextElementSibling.after(c);
    else return;
    e.preventDefault(); g.focus(); saveGridOrder(grid);
  });
}

// ------------------------------------------------------------------ wetboek
function buildTree(nodes) {
  const byPath = new Map(), roots = [];
  for (const n of nodes) { n.children = []; byPath.set(n.path, n); }
  for (const n of nodes) {
    const p = n.parent_path && byPath.get(n.parent_path);
    (p ? p.children : roots).push(n);
  }
  const count = (n) => n.kind === "unit" ? (n.type === "artikel" && n.status !== "vervallen" ? 1 : 0) : n.children.reduce((a, c) => a + count(c), 0);
  for (const n of nodes) if (n.kind === "container") n.count = count(n);
  return roots;
}
const unitName = (n) => n.kop || n.label || UNIT_NAME[n.type] || n.type;
const chipLabel = (n) => n.type === "artikel" && n.nr ? n.nr : (n.label || UNIT_NAME[n.type] || n.type);

// Standaardweergave: alle artikelnummers in één raster. Structuur alleen als kleine
// tussenruimte; alleen het hoogste niveau (bv. "Eerste Boek") krijgt een klein kopje.
function articleGridHtml(nodes) {
  const byPath = new Map(nodes.map((n) => [n.path, n]));
  const topOf = (n) => { let x = n; while (x.parent_path && byPath.get(x.parent_path)) x = byPath.get(x.parent_path); return x === n ? null : x; };
  let out = "", lastParent, lastTop;
  for (const n of nodes) {
    if (n.kind !== "unit" || n.type === "kopregel" || n.type === "kop") continue;  // kopregel: losse kop zonder nummer (CVDR)
    const top = topOf(n);
    if (top && top !== lastTop && top.kind === "container") {
      out += `<div class="ag-h" data-for="${esc(top.path)}"${top.status === "vervallen" ? " data-verv hidden" : ""}>${esc(top.label || top.kop || "")}${top.titel ? ` <span>${esc(top.titel)}</span>` : ""}</div>`;
    } else if (lastParent !== undefined && n.parent_path !== lastParent) {
      out += `<span class="ag-gap" aria-hidden="true"></span>`;
    }
    lastTop = top; lastParent = n.parent_path;
    const isArt = n.type === "artikel" && n.nr;
    const parent = byPath.get(n.parent_path);
    out += `<a class="chip${isArt ? "" : " wide"}${n.status === "vervallen" ? " verv" : ""}${n.toekomst ? " fut" : ""}" href="#${esc(n.anchor)}" data-pad="${esc(n.path)}"
      ${n.status === "vervallen" ? "hidden" : ""} title="${esc(unitName(n))}${parent ? " (" + esc(parent.label || parent.kop || "") + ")" : ""}${n.toekomst ? ", wijzigt binnenkort" : ""}">${esc(chipLabel(n))}</a>`;
  }
  return `<div class="agrid">${out}</div>`;
}

// Een scheidingsstreepje alleen tonen tussen twee zichtbare artikelen: geen dubbele
// streepjes waar een titel alleen vervallen (verborgen) artikelen heeft.
function tidyGaps(root) {
  $$(".agrid", root).forEach((g) => {
    let pending = null, seen = false;
    for (const el of g.children) {
      if (el.classList.contains("ag-gap")) { el.hidden = true; if (seen) pending = el; seen = false; }
      else if (el.classList.contains("ag-h")) { pending = null; seen = false; }
      else if (!el.hidden) { if (pending) { pending.hidden = false; pending = null; } seen = true; }
    }
  });
}

function tocHtml(items, depth, openTop) {
  let out = "", run = [];
  const flush = () => {
    if (!run.length) return;
    out += `<div class="chips">${run.map((n) => `<a class="chip${n.type === "artikel" && n.nr ? "" : " wide"}${n.status === "vervallen" ? " verv" : ""}${n.toekomst ? " fut" : ""}"
      href="#${esc(n.anchor)}" data-pad="${esc(n.path)}" ${n.status === "vervallen" ? "hidden" : ""} title="${esc(unitName(n))}${n.toekomst ? " (wijzigt binnenkort)" : ""}">${esc(chipLabel(n))}</a>`).join("")}</div>`;
    run = [];
  };
  for (const n of items) {
    if (n.kind === "unit") { run.push(n); continue; }
    flush();
    const label = n.label || n.kop || "";
    const ttl = n.titel && !label.includes(n.titel) ? n.titel : "";
    const open = depth === 0 && openTop;
    out += `<div class="tg${open ? " open" : ""}${n.status === "vervallen" ? " vervallen" : ""}" data-pad="${esc(n.path)}" ${n.status === "vervallen" ? "data-verv" : ""}>
      <button class="th" type="button" aria-expanded="${open}">${ICON_CHEV}<span class="lbl">${esc(label)}</span><span class="ttl" title="${esc(ttl)}">${esc(ttl)}</span><span class="cnt">${n.count || ""}</span></button>
      <div class="tb">${tocHtml(n.children, depth + 1, openTop)}</div></div>`;
  }
  flush();
  return out;
}

function unitHtml(n, r) {
  const fut = r.toekomstige_versie;
  const b = [];
  if (n.status === "vervallen") b.push(badge("b-vervallen", "Vervallen per " + nl(n.inwerking)));
  if (n.inwerking && n.inwerking > today()) b.push(badge("b-toekomstig", "In werking per " + nl(n.inwerking)));
  if (n.toekomst === "gewijzigd" && fut) b.push(`<button class="badge b-toekomstig" data-hist="${esc(n.path)}">Wijzigt per ${nl(fut.geldig_van)}</button>`);
  if (n.toekomst === "verdwijnt" && fut) b.push(badge("b-toekomstig", "Vervalt per " + nl(fut.geldig_van)));
  const sinds = n.inwerking && n.status !== "vervallen" && n.inwerking <= today() ? `<span class="hint" title="Datum waarop deze tekst van kracht werd">sinds ${nl(n.inwerking)}</span>` : "";
  const bron = (n.bronnen || []).find((x) => x.url);
  // Losse kop zonder eigen nummer (CVDR): als tussenkop tonen, niet als artikel
  if (n.type === "kopregel" || n.type === "kop") return `<div class="kopregel" id="${esc(n.anchor)}" data-pad="${esc(n.path)}">${n.html || ""}</div>`;
  // De aanhef ("Wij Willem-Alexander … Alzo Wij in overweging genomen hebben …") is standaard ingeklapt
  if (n.type === "aanhef") {
    const full = plainOf(n.html || "").replace(/\s+/g, " ").trim(), preview = full.slice(0, 140);
    return `<article class="unit fold collapsed" id="${esc(n.anchor)}" data-pad="${esc(n.path)}">
    <button type="button" class="u-head fold-head" data-fold aria-expanded="false">
      <span class="u-title">${esc(unitName(n))}</span><span class="fold-prev">${esc(preview)}${full.length > 140 ? "…" : ""}</span>
      <svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg></button>
    <div class="fold-body"><div class="law">${n.html || ""}</div></div>
  </article>`;
  }
  return `<article class="unit" id="${esc(n.anchor)}" data-pad="${esc(n.path)}">
    <div class="u-head"><span class="u-title">${esc(unitName(n))}</span>
      <span class="badges">${b.join("")}${n.type === "artikel" && n.nr ? pinBtn(r.regeling.bwb_id, n.nr, "u-pin") : ""}</span></div>
    <div class="law">${n.html || ""}</div>
<div class="u-foot">
        <div class="u-tools">
      <a href="${esc(n.wetten_url)}" target="_blank" rel="noopener" title="Dezelfde tekst op ${bronSite(r.regeling?.bwb_id)}">Bron</a>
      ${bron ? `<a href="${esc(bron.url)}" target="_blank" rel="noopener" title="Officiële publicatie">${esc(bron.label)}</a>` : ""}
      <a href="#/r/${r.regeling.bwb_id}/historie?pad=${encodeURIComponent(n.path)}">Historie</a>
      <button type="button" data-xml="${esc(n.path)}">XML</button>
      <button type="button" data-copy="${esc(n.path)}">Kopieer link</button>
    </div>
    ${sinds}</div>
    <div class="xmlview" hidden></div>
  </article>`;
}

function docHtml(nodes, r) {
  let out = "";
  for (let i = 0; i < nodes.length; i++) {
    const n = nodes[i];
    if (n.kind === "container") {
      const label = n.label || "";
      const ttl = n.titel || (n.kop && n.kop !== label ? n.kop : "");
      out += `<h2 class="ch d${Math.min(n.depth, 4)}${n.status === "vervallen" ? " verv" : ""}" id="${esc(n.anchor)}" data-pad="${esc(n.path)}">${label ? `<span class="lbl">${esc(label)}${n.status === "vervallen" ? " (vervallen)" : ""}</span>` : ""}${esc(ttl || label)}</h2>`;
      continue;
    }
    if (n.type === "artikel" && n.status === "vervallen") {
      const run = [n];
      while (i + 1 < nodes.length && nodes[i + 1].kind === "unit" && nodes[i + 1].type === "artikel" && nodes[i + 1].status === "vervallen") run.push(nodes[++i]);
      const first = run[0].nr || "", last = run[run.length - 1].nr || "";
      const text = run.length === 1 ? `Artikel ${esc(first)} is vervallen` : `Artikelen ${esc(first)} t/m ${esc(last)} zijn vervallen`;
      out += `<div class="verv-run" data-run><span>${text}</span><button type="button" data-expand>Toon</button></div>
        <div class="run-body" hidden>${run.map((u) => unitHtml(u, r)).join("")}</div>`;
      continue;
    }
    out += unitHtml(n, r);
  }
  return out;
}

const TOCVIEW_KEY = "wetgeving.tocview";
function tocView() { try { return localStorage.getItem(TOCVIEW_KEY) || "artikelen"; } catch (_) { return "artikelen"; } }
let wbCleanup = null;
let curNodes = null;
async function viewRegeling(bwb, params) {
  main.innerHTML = `<p class="loading">Laden…</p>`;
  const q = qs({ label: params.get("label"), datum: params.get("datum") });
  let r;
  try { [r] = await Promise.all([getRegeling(bwb, q), isLokaal(bwb) ? getWetten().catch(() => null) : null]); }
  catch (e) { main.innerHTML = `<p class="err-box">${esc(e.message)}</p>`; return; }
  const reg = r.regeling, v = r.versie;
  if (isApv(reg) && params.get("kies")) setApv(bwb);  // bewust een andere gemeente gekozen
  const nodes = (r.nodes || []).filter((n) => !HIDDEN.has(n.type));
  curNodes = nodes;
  const textOf = (type) => {
    const n = (r.nodes || []).find((x) => x.type === type);
    if (!n?.html) return null;
    const d = document.createElement("div"); d.innerHTML = n.html; return d.textContent.replace(/\s+/g, " ").trim();
  };
  const title = textOf("citeertitel") || reg.citeertitel || reg.titel || bwb;
  const short = reg.afkorting || title;
  document.title = `${short} — Wetgeving`;
  currentBwb = bwb;
  const prev = loadRecent().find((x) => x.bwb === bwb);
  if (!v) { main.innerHTML = `<div class="wb-head"><h1>${esc(title)}</h1></div><p class="empty">${esc(r.melding)} <button class="btn" id="vbtn">Kies een versie</button></p>`; $("#vbtn").onclick = () => openVersions(bwb, null); return; }

  // Tabblad bijwerken. Zonder expliciet artikel/versie: verder waar je was.
  const explicit = params.get("pad") || params.get("art") || params.get("label") || params.get("datum");
  const resumePad = !explicit && prev?.pad && !prev.label ? prev.pad : null;
  // Plek in het tabje meteen invullen (niet leeg tot de scroll-spy hem weer vindt: dat gaf geknipper)
  const pad = params.get("pad") || resumePad || prev?.pad || null;
  const artNode = params.get("art") ? findArt(nodes, params.get("art")) : null;
  const plek = posOf(nodes, artNode?.path || pad) || { nr: prev?.nr || null, plek: prev?.plek || null };
  touchRecent({ bwb, afk: reg.afkorting || "", naam: title,
                label: v.staat === "geldend" && v.actueel ? null : v.label,
                pad: artNode?.path || pad, ...plek });

  const geldig = v.staat === "geldend";
  const stateBadge = geldig ? badge("b-geldend", `Geldend sinds ${nl(v.geldig_van)}`)
    : badge("b-" + v.staat, `${STAAT[v.staat]}: ${periode(v.geldig_van, v.geldig_tot)}`);
  const futBadge = r.toekomstige_versie ? `<button class="badge b-toekomstig" id="futbtn">Wijzigt per ${nl(r.toekomstige_versie.geldig_van)}</button>` : "";
  let notices = "";
  if (reg.datum_intrekking) notices += `<p class="wb-notice past">Deze regeling is ingetrokken per ${nl(reg.datum_intrekking)}.</p>`;
  if (v.staat === "historisch") notices += `<p class="wb-notice past">Je bekijkt de tekst zoals die gold van ${nl(v.geldig_van)} t/m ${nl(v.geldig_tot)}. <a href="#/r/${bwb}">Naar de geldende tekst</a></p>`;
  if (v.staat === "toekomstig") notices += `<p class="wb-notice future">Je bekijkt een toekomstige versie, geldig vanaf ${nl(v.geldig_van)}. De tekst kan nog wijzigen. <a href="#/r/${bwb}">Naar de geldende tekst</a></p>`;
  if (v.herzien) notices += `<p class="wb-notice past">Dit is een eerdere publicatie; KOOP heeft voor deze periode een herziene tekst gepubliceerd. <button data-open-versions>Bekijk versies</button></p>`;

  const roots = buildTree(nodes);
  const hasGroups = roots.some((n) => n.kind === "container");
  const openTop = roots.filter((n) => n.kind === "container").length <= 4;
  const futNew = r.toekomstig_nieuw?.length ? `<h2 class="ch d1">Nieuw per ${nl(r.toekomstige_versie.geldig_van)}</h2>${r.toekomstig_nieuw.map((n) =>
    `<div class="verv-run"><span>${esc(n.kop)}</span><a href="#/r/${bwb}?${qs({ label: r.toekomstige_versie.label, pad: n.path })}">Bekijk</a></div>`).join("")}` : "";

  main.innerHTML = `<div class="wb-head">
      <div>${isApv(reg) ? gemeenteKiezer(reg) : reg.afkorting ? `<div class="afk">${esc(reg.afkorting)}</div>` : ""}<h1>${esc(title)}</h1></div>
      <div class="wb-meta">${stateBadge}${futBadge}<button class="btn" id="vbtn" type="button">${ICON_CLOCK}Versies</button></div>
    </div>
    ${notices}
    <div class="wb-bar">
      <button class="btn tocbtn" id="tocbtn" type="button" aria-controls="toc">${ICON_LIST}<span class="sr">Inhoud</span></button>
      <div class="insearch" role="combobox" aria-expanded="false" aria-haspopup="listbox">
        ${ICON_SEARCH}<label class="sr" for="ws">Zoek in ${esc(short)}</label>
        <input id="ws" type="search" placeholder="${narrow() ? `Zoek in ${esc(short)} of artikelnr.` : `Zoek in ${esc(short)} of typ een artikelnummer`}" autocomplete="off" enterkeyhint="go">
        <kbd>/</kbd>
        <div class="drop" id="drop" role="listbox" hidden></div>
      </div>
    </div>
    <div class="wb">
      <nav class="toc" id="toc" aria-label="Inhoud">
        <div class="toc-top">
          ${hasGroups ? `<div class="seg" role="group" aria-label="Weergave inhoud">
            <button type="button" data-view="artikelen" aria-pressed="${tocView() === "artikelen"}">Artikelen</button>
            <button type="button" data-view="indeling" aria-pressed="${tocView() === "indeling"}">Indeling</button></div>` : ""}
          <div class="toc-where" id="where"></div>
        </div>
        <div class="toc-tools"><label><input type="checkbox" id="showverv"> Vervallen tonen</label>${hasGroups ? `<button type="button" id="foldall" ${tocView() === "indeling" ? "" : "hidden"}>Alles inklappen</button>` : ""}</div>
        <div class="tv tv-artikelen" ${hasGroups && tocView() === "indeling" ? "hidden" : ""}>${articleGridHtml(nodes)}</div>
        ${hasGroups ? `<div class="tv tv-indeling" ${tocView() === "indeling" ? "" : "hidden"}>${tocHtml(roots, 0, openTop)}</div>` : ""}
      </nav>
      <div class="doc" id="doc">${docHtml(nodes, r)}${futNew}</div>
    </div>`;
  setImages(main, bwb, v.label);
  wireWetboek(bwb, r, nodes);
  if (isApv(reg)) { const off = wireGemeenteKiezer(bwb); const prevClean = wbCleanup; wbCleanup = () => { off(); prevClean?.(); }; }

  const target = params.get("pad") || (params.get("art") && findArt(nodes, params.get("art"))?.path) || resumePad;
  if (target && targetOf(target)) jumpTo(target, false);
  else window.scrollTo(0, 0);
  if (params.get("art") && !target) { $("#ws").value = params.get("art"); note(`Artikel ${params.get("art")} staat niet in deze versie.`); }
}

// Gemeentekiezer boven de titel van een APV. Kiezen = onthouden en direct naar die APV,
// bij hetzelfde artikelnummer als je ergens in zat.
function gemeenteKiezer(reg) {
  return `<div class="gk"><button type="button" class="gk-btn" id="gkbtn" aria-haspopup="listbox" aria-expanded="false">
      APV <b>${esc(reg.gemeente)}</b><svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="m4 6 4 4 4-4"/></svg></button>
    <div class="gk-pop" id="gkpop" hidden>
      <input id="gkq" type="search" placeholder="Zoek gemeente" autocomplete="off" aria-label="Zoek gemeente" aria-controls="gklist">
      <ul id="gklist" role="listbox" aria-label="Gemeenten"></ul></div></div>`;
}
function wireGemeenteKiezer(bwb) {
  const btn = $("#gkbtn"), pop = $("#gkpop"), inp = $("#gkq"), ul = $("#gklist");
  if (!btn) return () => {};
  let sel = 0;
  const items = () => $$("#gklist [data-apv]");
  const render = () => {
    const words = fold(inp.value).split(/[^a-z0-9]+/).filter(Boolean);
    const list = apvs().filter((w) => { const gw = fold(w.gemeente).split(/[^a-z0-9]+/); return words.every((t) => gw.some((x) => x.startsWith(t))); });
    ul.innerHTML = list.length ? list.map((w) => `<li role="option" aria-selected="false" ${w.aanwezig ? `data-apv="${esc(w.bwb_id)}"` : `aria-disabled="true"`}
        class="${w.bwb_id === bwb ? "cur" : ""}">${esc(w.gemeente)}${w.aanwezig ? "" : `<small>wordt opgehaald</small>`}${w.bwb_id === bwb ? `<small>huidige</small>` : ""}</li>`).join("")
      : `<li class="none">Geen gemeente gevonden</li>`;
    sel = Math.max(0, items().findIndex((x) => x.dataset.apv === bwb && !inp.value));
    mark();
  };
  const mark = () => items().forEach((x, i) => { x.classList.toggle("sel", i === sel); x.setAttribute("aria-selected", String(i === sel)); if (i === sel) x.scrollIntoView({ block: "nearest" }); });
  const open = (o) => {
    pop.hidden = !o; btn.setAttribute("aria-expanded", String(o));
    if (o) { inp.value = ""; render(); inp.focus(); } else btn.focus();
  };
  const pick = (id) => {
    if (!id) return;
    open(false);
    if (id === bwb) return;
    setApv(id);
    const nr = loadRecent().find((x) => x.bwb === bwb)?.nr;
    location.hash = `#/r/${id}${nr ? "?" + qs({ art: nr }) : ""}`;
  };
  btn.addEventListener("click", () => open(pop.hidden));
  inp.addEventListener("input", () => { sel = 0; render(); });
  inp.addEventListener("keydown", (e) => {
    const n = items().length;
    if ((e.key === "ArrowDown" || e.key === "ArrowUp") && n) { e.preventDefault(); sel = (sel + (e.key === "ArrowDown" ? 1 : n - 1)) % n; mark(); }
    else if (e.key === "Enter") { e.preventDefault(); pick(items()[sel]?.dataset.apv); }
    else if (e.key === "Escape") { e.preventDefault(); open(false); }
  });
  ul.addEventListener("click", (e) => pick(e.target.closest("[data-apv]")?.dataset.apv));
  const outside = (e) => { if (!pop.hidden && !e.target.closest(".gk")) { pop.hidden = true; btn.setAttribute("aria-expanded", "false"); } };
  document.addEventListener("pointerdown", outside);
  return () => document.removeEventListener("pointerdown", outside);
}

function findArt(nodes, nr) {
  const x = String(nr).toLowerCase().replace(/^art(ikel|\.)?\s*/, "").trim();
  return nodes.find((n) => n.type === "artikel" && (n.nr || "").toLowerCase() === x);
}

function setImages(root, bwb, label) {
  root.querySelectorAll("img[data-naam]").forEach((img) => {
    img.src = `https://repository.officiele-overheidspublicaties.nl/bwb/${bwb}/${label}/xml/${encodeURIComponent(img.dataset.naam)}`;
  });
}

function revealUnit(el) {
  const body = el.closest(".run-body");
  if (body && body.hidden) { body.hidden = false; body.previousElementSibling.remove(); }
}

const anchorOf = (path) => path.replace(/^\//, "").replace(/\//g, "_");
// Let op: verwijzingen (intref) dragen het pad van hun DOEL in data-pad. Zoek daarom op het
// unieke anker (id) van het artikel of onderdeel zelf, nooit op data-pad.
const targetOf = (path) => document.querySelector(`#doc #${CSS.escape(anchorOf(path))}`);

function jumpTo(path, flash = true) {
  const el = targetOf(path);
  if (!el) { note("Niet gevonden in deze versie."); return; }
  revealUnit(el);
  unfold(el);
  window.__wbRefresh?.();
  el.scrollIntoView({ block: "start" });
  if (flash && el.classList.contains("unit")) { el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash"); }
  const { parts, params } = parseHash();
  setHashQuiet("/" + parts.join("/"), { label: params.get("label"), datum: params.get("datum"), pad: path });
}

// Wat het tabje toont voor een plek in het wetboek: artikelnummer, of anders de naam van het onderdeel
function posOf(nodes, path) {
  const n = path && nodes.find((x) => x.path === path);
  if (!n) return null;
  const parent = nodes.find((x) => x.path === n.parent_path);
  return { nr: n.type === "artikel" ? n.nr : null,
           plek: n.kind === "container" ? (n.label || n.kop) : (n.type === "artikel" ? null : (n.label || UNIT_NAME[n.type] || parent?.label)) };
}
const rememberPos = debounce((bwb, r, nodes, path) => {
  const p = posOf(nodes, path);
  if (!p) return;
  touchRecent({ bwb, pad: path, ...p, label: r.versie.staat === "geldend" && r.versie.actueel ? null : r.versie.label });
}, 400);

function wireWetboek(bwb, r, nodes) {
  wbCleanup?.();
  const ctrl = new AbortController();
  const sig = { signal: ctrl.signal };
  const toc = $("#toc"), doc = $("#doc"), input = $("#ws"), drop = $("#drop");

  // --- inhoudsopgave
  toc.addEventListener("click", (e) => {
    const th = e.target.closest(".th");
    if (th) { const g = th.parentElement; g.classList.toggle("open"); th.setAttribute("aria-expanded", g.classList.contains("open")); return; }
    const chip = e.target.closest("[data-pad]");
    if (chip && chip.classList.contains("chip")) { e.preventDefault(); jumpTo(chip.dataset.pad); setToc(false); }
  });
  tidyGaps(toc);
  $("#showverv").addEventListener("change", (e) => { $$(".chip.verv, .ag-h[data-verv]", toc).forEach((c) => (c.hidden = !e.target.checked)); tidyGaps(toc); });
  toc.querySelector(".seg")?.addEventListener("click", (e) => {
    const b = e.target.closest("[data-view]");
    if (!b) return;
    try { localStorage.setItem(TOCVIEW_KEY, b.dataset.view); } catch (_) {}
    $$(".seg button", toc).forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
    $(".tv-artikelen", toc).hidden = b.dataset.view !== "artikelen";
    $(".tv-indeling", toc).hidden = b.dataset.view !== "indeling";
    const fa = $("#foldall"); if (fa) fa.hidden = b.dataset.view !== "indeling";
    current = null; markActive();
  });
  $("#foldall")?.addEventListener("click", (e) => {
    const anyOpen = $$(".tg.open", toc).length > 0;
    $$(".tg", toc).forEach((g) => g.classList.toggle("open", !anyOpen));
    e.target.textContent = anyOpen ? "Alles uitklappen" : "Alles inklappen";
  });
  const setToc = (open) => { toc.classList.toggle("open", open); document.body.classList.toggle("toc-open", open); };
  $("#tocbtn").addEventListener("click", () => setToc(!toc.classList.contains("open")));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && toc.classList.contains("open")) { setToc(false); $("#tocbtn").focus(); } }, sig);
  document.addEventListener("click", (e) => { if (toc.classList.contains("open") && !toc.contains(e.target) && !e.target.closest("#tocbtn")) setToc(false); }, sig);

  // --- versies
  $("#vbtn").addEventListener("click", () => openVersions(bwb, r.versie));
  $("#futbtn")?.addEventListener("click", () => openVersions(bwb, r.versie));
  $$("[data-open-versions]").forEach((b) => b.addEventListener("click", () => openVersions(bwb, r.versie)));

  // --- document
  doc.addEventListener("click", async (e) => {
    const ex = e.target.closest("[data-expand]");
    if (ex) { const run = ex.closest(".verv-run"); run.nextElementSibling.hidden = false; run.remove(); return; }
    const copy = e.target.closest("[data-copy]");
    if (copy) {
      const url = `${location.origin}${location.pathname}#/r/${bwb}?${qs({ pad: copy.dataset.copy })}`;
      try { await navigator.clipboard.writeText(url); copy.textContent = "Gekopieerd"; setTimeout(() => (copy.textContent = "Kopieer link"), 1500); }
      catch (_) { prompt("Kopieer deze link", url); }
      return;
    }
    const hist = e.target.closest("[data-hist]");
    if (hist) { go(`/r/${bwb}/historie`, { pad: hist.dataset.hist }); return; }
    const xb = e.target.closest("[data-xml]");
    if (xb) {
      const box = xb.closest(".unit").querySelector(".xmlview");
      if (!box.hidden) { box.hidden = true; return; }
      box.hidden = false; box.innerHTML = `<p class="hint">Bron laden…</p>`;
      const src = ST ? r.versie.bron_xml_url : `/api/regeling/${bwb}/xml?label=${encodeURIComponent(r.versie.label)}`;
      const xml = await fetch(src).then((x) => (x.ok ? x.text() : ""), () => "");
      if (!xml) { box.innerHTML = `<p class="hint"><a href="${esc(r.versie.bron_xml_url)}" target="_blank" rel="noopener">Open het bronbestand bij KOOP</a></p>`; return; }
      const d = new DOMParser().parseFromString(xml, "application/xml");
      let el = d.querySelector(`[bwb-ng-variabel-deel="${CSS.escape(xb.dataset.xml)}"]:not(intref):not(extref)`);
      if (!el && isLokaal(bwb)) {
        // CVDR-bestanden hebben geen paden: zoek het artikel op nummer
        const nr = (xb.dataset.xml.split("/").pop() || "").replace(/^[A-Za-z]+/, "");
        const clean = (t) => (t || "").replace(/\s+/g, "").replace(/[.:]+$/, "");
        el = [...d.getElementsByTagNameNS("*", "artikel")].find((a) => {
          const kop = [...a.children].find((c) => c.localName === "kop");
          const n = kop && [...kop.children].find((c) => c.localName === "nr");
          const l = kop && [...kop.children].find((c) => c.localName === "label");
          return clean(n?.textContent) === nr || clean(l?.textContent).replace(/^[A-Za-z]+/, "") === nr;
        }) || null;
      }
      box.innerHTML = el ? `<pre>${esc(new XMLSerializer().serializeToString(el))}</pre>` : `<p class="hint">Fragment niet gevonden.</p>`;
      return;
    }
    const a = e.target.closest("a[data-pad][data-bwb]");
    if (a) {
      e.preventDefault();
      if (a.dataset.bwb === bwb && targetOf(a.dataset.pad)) jumpTo(a.dataset.pad);
      else go(`/r/${a.dataset.bwb}`, { pad: a.dataset.pad });
      return;
    }
    const x = e.target.closest("a[data-jci]");
    if (x) {
      e.preventDefault();
      try { const res = await api(`/api/resolve?jci=${encodeURIComponent(x.dataset.jci)}`); if (res.aanwezig) { go(`/r/${res.bwb_id}`, { pad: res.pad }); return; } } catch (_) {}
      window.open(x.href, "_blank", "noopener");
    }
  });

  // --- scroll-spy: actief = laatste onderdeel waarvan de bovenkant de leeslijn net onder de zoekbalk voorbij is.
  // De leeslijn ligt 32px onder de balk: een artikel loopt met 22px lege ruimte af, dus zodra er van het vorige
  // artikel minder dan ongeveer 10px tekst onder de balk zichtbaar is, geldt het volgende als het onderdeel dat je leest.
  let targets = [], starts = [], current = null, ticking = false;
  const collect = () => {
    targets = $$("#doc .unit, #doc .ch").filter((el) => el.offsetParent !== null);
    // Staat er een ingeklapte rij vervallen artikelen vóór een onderdeel, dan begint het onderdeel bij die rij
    starts = targets.map((el) => {
      let prev = el.previousElementSibling;
      while (prev && prev.offsetParent === null) prev = prev.previousElementSibling;
      return prev?.classList.contains("verv-run") ? prev : el;
    });
  };
  const LINE = () => ($(".wb-bar")?.getBoundingClientRect().bottom ?? 120) + 32;
  // Een onderdeel begint waar het vorige ophoudt (witruimte ertussen hoort bij het nieuwe), of bij de rij vervallen artikelen
  const startTop = (i) => starts[i] !== targets[i] || !i ? starts[i].getBoundingClientRect().top
    : Math.min(targets[i].getBoundingClientRect().top, targets[i - 1].getBoundingClientRect().bottom);
  const activeEl = () => {
    if (!targets.length) return null;
    const line = LINE();
    let lo = 0, hi = targets.length - 1, best = 0;
    while (lo <= hi) {  // binair zoeken: ook bij >1000 artikelen snel
      const mid = (lo + hi) >> 1;
      if (startTop(mid) <= line) { best = mid; lo = mid + 1; } else hi = mid - 1;
    }
    return targets[best];
  };
  const markActive = () => {
    ticking = false;
    const el = activeEl();
    if (!el || el.dataset.pad === current) return;
    current = el.dataset.pad;
    rememberPos(bwb, r, nodes, current);
    $$(".chip.here, .tg.here", toc).forEach((c) => c.classList.remove("here"));
    let node = nodes.find((n) => n.path === current);
    const chips = $$(`.chip[data-pad="${CSS.escape(current)}"]`, toc);
    chips.forEach((c) => { c.classList.add("here"); c.hidden = false; });
    if (chips.some((c) => c.classList.contains("verv"))) tidyGaps(toc);
    const chip = chips.find((c) => c.offsetParent !== null);
    const trail = [];
    while (node) {
      const g = toc.querySelector(`.tg[data-pad="${CSS.escape(node.path)}"]`);
      if (g) g.classList.add("here", "open");
      if (node.kind === "container") trail.unshift(node);
      node = nodes.find((n) => n.path === node.parent_path);
    }
    const last = trail[trail.length - 1];
    const dubbel = trail.length === 1 && toc.querySelector(`.tv-artikelen:not([hidden]) .ag-h[data-for="${CSS.escape(last.path)}"]`);
    $("#where").innerHTML = trail.length && !dubbel ? trail.slice(0, -1).map((c) => `<span>${esc(c.label || c.kop || "")}</span>`).join("")
      + `<span class="cur">${esc(last.label || "")}${last.titel ? ` <em>${esc(last.titel)}</em>` : ""}</span>` : "";
    const mark = chip || [...toc.querySelectorAll(".tg.here > .th")].filter((x) => x.offsetParent !== null).pop();
    if (mark && !toc.classList.contains("open")) {
      const tr = toc.getBoundingClientRect(), er = mark.getBoundingClientRect();
      if (er.top < tr.top + 30 || er.bottom > tr.bottom - 30) toc.scrollTop += er.top - tr.top - tr.height / 3;
    }
  };
  const bar = $(".wb-bar");
  const setStuck = () => bar && bar.classList.toggle("stuck", bar.getBoundingClientRect().top <= $(".nav").getBoundingClientRect().bottom + 1
    && window.scrollY > 0 && doc.getBoundingClientRect().top < bar.getBoundingClientRect().bottom);
  const onScroll = () => { if (!ticking) { ticking = true; requestAnimationFrame(() => { setStuck(); markActive(); }); } };
  collect();
  setStuck();
  window.addEventListener("scroll", onScroll, { passive: true, ...sig });
  window.addEventListener("resize", onScroll, sig);
  doc.addEventListener("click", (e) => { if (e.target.closest("[data-expand]")) requestAnimationFrame(() => { collect(); onScroll(); }); });
  window.__wbRefresh = () => { collect(); onScroll(); };
  requestAnimationFrame(markActive);

  // --- zoeken binnen dit wetboek
  let active = -1, opts = [], seq = 0;
  const show = (html) => { drop.innerHTML = html; drop.hidden = !html; input.parentElement.setAttribute("aria-expanded", String(!!html)); active = -1; opts = $$(".opt", drop); };
  const pick = (o) => { if (!o) return; show(""); input.blur(); jumpTo(o.dataset.go); };
  const quick = (q) => {
    const x = q.toLowerCase().replace(/^art(ikel|\.)?\s*/, "").trim();
    if (!x) return [];
    const arts = nodes.filter((n) => n.type === "artikel" && n.nr);
    let hits = arts.filter((n) => n.nr.toLowerCase() === x);
    if (/^[0-9]/.test(x)) hits = hits.concat(arts.filter((n) => n.status !== "vervallen" && n.nr.toLowerCase().startsWith(x) && n.nr.toLowerCase() !== x).slice(0, 6));
    else hits = hits.concat(nodes.filter((n) => n.kind === "container" && `${n.label || ""} ${n.titel || ""}`.toLowerCase().includes(x)).slice(0, 4));
    const ctx = (n) => { const p = nodes.find((m) => m.path === n.parent_path); return p ? (p.label || p.kop || "") : ""; };
    return hits.slice(0, 8).map((n) => `<button class="opt jump" type="button" role="option" data-go="${esc(n.path)}"><div class="t">${esc(n.kind === "container" ? (n.label || n.kop) : unitName(n))}${n.status === "vervallen" ? " (vervallen)" : ""}</div>${ctx(n) ? `<div class="f">${esc(ctx(n))}</div>` : ""}</button>`);
  };
  const runSearch = debounce(async (q) => {
    const my = ++seq;
    const head = quick(q);
    if (q.length < 3) { show(head.join("")); return; }
    show(head.join("") + `<div class="note">Zoeken…</div>`);
    const v = r.versie;
    let res;
    try { res = await api(`/api/zoek?${qs({ q, regeling: bwb, datum: v.staat === "geldend" ? "" : v.geldig_van, limit: 25 })}`); } catch (e) { if (my === seq) show(head.join("") + `<div class="note">${esc(e.message)}</div>`); return; }
    if (my !== seq) return;
    const items = res.resultaten.map((h) => `<button class="opt" type="button" role="option" data-go="${esc(h.path)}"><div class="t">${esc(h.kop || h.label || h.path)}</div><div class="f">${fragment(h.fragment)}</div></button>`);
    show(head.concat(items).join("") || `<div class="note">Niets gevonden voor “${esc(q)}”.</div>`);
  }, 220);
  input.addEventListener("input", () => { const q = input.value.trim(); if (!q) { show(""); return; } show(quick(q).join("")); runSearch(q); });
  input.addEventListener("focus", () => { if (input.value.trim() && !drop.innerHTML) runSearch(input.value.trim()); else if (drop.innerHTML) drop.hidden = false; });
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault(); if (!opts.length) return;
      active = (active + (e.key === "ArrowDown" ? 1 : -1) + opts.length) % opts.length;
      opts.forEach((o, i) => o.classList.toggle("active", i === active)); opts[active].scrollIntoView({ block: "nearest" });
    } else if (e.key === "Enter") {
      e.preventDefault();
      const q = input.value.trim(), hit = findArt(nodes, q);
      if (hit) { show(""); input.blur(); jumpTo(hit.path); return; }
      pick(opts[Math.max(0, active)]);
    } else if (e.key === "Escape") { show(""); input.blur(); }
  });
  drop.addEventListener("click", (e) => pick(e.target.closest(".opt")));
  document.addEventListener("click", (e) => { if (!e.target.closest(".insearch")) drop.hidden = true; }, sig);
  document.addEventListener("keydown", (e) => {
    if (e.key === "/" && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName)) { e.preventDefault(); input.focus(); input.select(); }
  }, sig);

  wbCleanup = () => { ctrl.abort(); closeSheet(); document.body.classList.remove("toc-open"); window.__wbRefresh = null; };
}

// ------------------------------------------------------------------ versiepaneel
function closeSheet() { $(".sheet")?.remove(); $(".sheet-bg")?.remove(); }
async function openVersions(bwb, cur) {
  closeSheet();
  document.body.insertAdjacentHTML("beforeend", `<div class="sheet-bg"></div><aside class="sheet" role="dialog" aria-modal="true" aria-labelledby="sheet-h">
    <header><h2 id="sheet-h">Versies</h2><button class="x" type="button" aria-label="Sluiten">×</button></header>
    <div class="body"><p class="hint">Laden…</p></div></aside>`);
  const close = () => { closeSheet(); document.removeEventListener("keydown", onKey); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  document.addEventListener("keydown", onKey);
  $(".sheet-bg").onclick = close; $(".sheet .x").onclick = close; $(".sheet .x").focus();
  let vs;
  try { vs = await api(`/api/regeling/${bwb}/versies`); } catch (e) { $(".sheet .body").innerHTML = `<p class="err-box">${esc(e.message)}</p>`; return; }
  const live = vs.filter((v) => v.actueel && !v.deleted && v.status === "ok");
  const rest = vs.filter((v) => !(v.actueel && !v.deleted && v.status === "ok"));
  $(".sheet .body").innerHTML = `
    <div class="datepick"><label for="vdate">Tekst geldend op</label><input type="date" id="vdate" value="${today()}"></div>
    <ol class="vlist">${live.map((v) => `<li class="${v.staat}${cur && v.label === cur.label ? " cur" : ""}"><a href="#/r/${bwb}?label=${encodeURIComponent(v.label)}">
      <span>${periode(v.geldig_van, v.geldig_tot)}<span class="sub">${STAAT[v.staat]}${cur && v.label === cur.label ? ", deze versie" : ""}${v.integriteit === "identiteit" ? ", hash niet door KOOP bevestigd" : v.integriteit === "geen-hash" ? ", CVDR levert geen hash; identiteit gecontroleerd" : ""}</span></span></a></li>`).join("")}</ol>
    ${cur ? `<p class="links"><a href="${esc(cur.wetten_url)}" target="_blank" rel="noopener">Deze versie op ${bronSite(bwb)}</a><a href="${ST ? esc(cur.bron_xml_url) : `/api/regeling/${bwb}/xml?label=${encodeURIComponent(cur.label)}`}" target="_blank" rel="noopener">Bronbestand (XML${ST ? ", bij KOOP" : ", SHA-512 gecontroleerd"})</a></p>` : ""}
    ${rest.length ? `<details><summary>Eerdere en ingetrokken publicaties (${rest.length})</summary>
      <p>Soms publiceert KOOP een herziene tekst voor een periode. Standaard zie je de nieuwste publicatie.</p>
      <table><thead><tr><th>Geldig</th><th>Gepubliceerd</th><th></th></tr></thead><tbody>${rest.map((v) => `<tr>
        <td>${periode(v.geldig_van, v.geldig_tot)}</td><td>${v.zicht_van ? nl(v.zicht_van) : ""}${v.zicht_tot && !v.zicht_tot.startsWith("9999") ? " t/m " + nl(v.zicht_tot) : ""}</td>
        <td>${v.deleted ? "Ingetrokken door KOOP" : v.status !== "ok" ? "Niet geladen" : `<a href="#/r/${bwb}?label=${encodeURIComponent(v.label)}">Bekijk</a>`}</td></tr>`).join("")}</tbody></table></details>` : ""}`;
  $("#vdate").addEventListener("change", (e) => { if (e.target.value) { close(); go(`/r/${bwb}`, { datum: e.target.value }); } });
  $(".vlist").addEventListener("click", (e) => { if (e.target.closest("a")) close(); });
}

// ------------------------------------------------------------------ historie
async function viewHistorie(bwb, params) {
  const pad = params.get("pad");
  main.innerHTML = `<p class="loading">Laden…</p>`;
  let h, list;
  try { [h, list] = await Promise.all([api(`/api/regeling/${bwb}/historie?pad=${encodeURIComponent(pad)}`), getWetten()]); }
  catch (e) { main.innerHTML = `<p class="err-box">${esc(e.message)}</p>`; return; }
  const w = list.find((x) => x.bwb_id === bwb) || { naam: bwb };
  const name = h.perioden.find((p) => p.plain)?.plain.split("\n")[0] || pad;
  document.title = `${name} ${w.afkorting || ""} — historie`;
  const ps = h.perioden.slice().reverse();
  main.innerHTML = `<div class="page-h"><h1>${esc(name)} ${esc(w.afkorting || "")}</h1>
      <p>Alle versies, samengevoegd tot perioden met dezelfde tekst. <a href="#/r/${bwb}?pad=${encodeURIComponent(pad)}">Terug naar ${esc(w.afkorting || w.naam)}</a></p></div>
    <ol class="periods">${ps.map((p) => `<li class="period ${p.staat}">
      <h3>${p.staat === "geldend" && p.geldig_tot.startsWith("9999") ? `Sinds ${nl(p.geldig_van)}` : periode(p.geldig_van, p.geldig_tot)} ${badge("b-" + p.staat, STAAT[p.staat])}${p.status === "vervallen" ? badge("b-vervallen", "Vervallen") : ""}${!p.aanwezig ? badge("b-vervallen", "Bestond niet in deze periode") : ""}</h3>
      ${p.aanwezig ? `<div class="doc"><div class="law">${p.html || esc(p.plain)}</div>
        <div class="links"><a href="${esc(p.wetten_url)}" target="_blank" rel="noopener">Bron op ${bronSite(bwb)}</a>${(p.bronnen || []).filter((b) => b.url).map((b) => `<a href="${esc(b.url)}" target="_blank" rel="noopener">${esc(b.label)}</a>`).join("")}</div></div>` : ""}
    </li>`).join("")}</ol>`;
  $$(".period", main).forEach((el, i) => setImages(el, bwb, ps[i].versies[ps[i].versies.length - 1]));
  window.scrollTo(0, 0);
}

// ------------------------------------------------------------------ status
async function viewStatus() {
  document.title = "Status — Wetgeving";
  main.innerHTML = `<p class="loading">Laden…</p>`;
  await loadStatus();
  const s = statusCache;
  if (!s) return;
  const lok = s.laatste_geslaagde_sync;
  const of = (k) => s.controles.filter((c) => c.kind === k);
  const sum = (k) => {
    const c = of(k); if (!c.length) return "nog niet uitgevoerd";
    const cnt = {}; c.forEach((x) => (cnt[x.result] = (cnt[x.result] || 0) + 1));
    return Object.entries(cnt).map(([r, n]) => `<span class="r-${r}">${n} ${esc(r)}</span>`).join(", ");
  };
  const info = s.waarschuwingen.map((w) => `<p class="banner ${w.level}">${esc(w.text)}</p>`).join("")
    + (s.bezig ? `<p class="banner info">Bezig met bijwerken: ${s.bezig.klaar} van ${s.bezig.totaal ?? "?"} regelingen.</p>` : "");
  main.innerHTML = `<div class="page-h"><h1>Status</h1><p>Vandaag ${nl(s.vandaag)}. ${Array.isArray(s.scope) ? s.scope.length + " regelingen in de selectie." : "Volledig BWB."}</p></div>
    ${info}
    <div class="stats">
      <div class="stat"><h3>Laatst bijgewerkt</h3><p>${lok ? nlTime(lok.finished) : "Nog niet"}</p>${s.gebouwd ? `<p class="hint" style="font-weight:400">Site gepubliceerd ${nlTime(s.gebouwd)}</p>` : ""}</div>
      <div class="stat"><h3>Volgende update</h3><p>${s.volgende_sync ? nlTime(s.volgende_sync) : s.statisch ? "Elke nacht (GitHub)" : "Via cron of handmatig"}</p></div>
      <div class="stat"><h3>In de database</h3><p>${s.aantallen.regelingen} ${s.aantallen.regelingen === 1 ? "regeling" : "regelingen"}, ${s.aantallen.versies} ${s.aantallen.versies === 1 ? "versie" : "versies"}</p>${s.hash_niet_bevestigd ? `<p class="hint" style="font-weight:400">${s.hash_niet_bevestigd} oudere versies: hash van KOOP hoort bij een ander bestand; geladen na identiteits- en tekstcontrole.</p>` : ""}</div>
      <div class="stat"><h3>Controles (7 dagen, probleem vanaf ${s.afwijking_drempel} verschillen)</h3><p style="font-weight:500;font-size:.92rem">Bronbestanden (SHA-512): ${sum("hash")}<br>Teksten (SHA-256): ${sum("texts")}<br>Herparse: ${sum("reparse")}<br>Opnieuw gedownload: ${sum("upstream")}<br>wetten.overheid.nl: ${sum("wetten")}</p></div>
    </div>
    <div id="themacheck"></div>
    <h2>Synchronisaties</h2>
    <div class="tblwrap"><table class="tbl"><thead><tr><th>Gestart</th><th>Soort</th><th>Resultaat</th><th>Regelingen</th><th>Nieuw</th><th>Gewijzigd</th><th>Ingetrokken</th><th>Fouten</th><th>Melding</th></tr></thead>
    <tbody>${s.runs.map((r) => `<tr><td>${nlTime(r.started)}</td><td>${esc(r.kind)}</td><td class="r-${r.status}">${esc(r.status)}</td><td>${r.regelingen}</td><td>${r.nieuw}</td><td>${r.bijgewerkt}</td><td>${r.ingetrokken}</td><td>${r.fouten}</td><td>${esc(r.message || "")}</td></tr>`).join("") || `<tr><td colspan="9">Nog geen synchronisaties.</td></tr>`}</tbody></table></div>
    ${s.sync_fouten?.length ? `<h2>Niet verwerkt in de laatste synchronisatie</h2>
    <p class="hint">Deze versies konden niet worden ingelezen; de app toont de laatst correct opgehaalde tekst.</p>
    <div class="tblwrap"><table class="tbl"><thead><tr><th>Regeling</th><th>Versies</th><th>Eerste fout</th></tr></thead>
    <tbody>${s.sync_fouten.map((f) => `<tr><td>${esc((wetten || []).find((w) => w.bwb_id === f.bwb_id)?.afkorting || f.bwb_id)}</td><td>${f.aantal}</td><td>${esc(f.error || "")}</td></tr>`).join("")}</tbody></table></div>` : ""}
    <h2>Steekproef tegen wetten.overheid.nl</h2>
    <p class="hint">Na elke update worden enkele geldende artikelen vergeleken met wetten.overheid.nl. Weigert die site het verzoek (bot-controle of HTTP 403), dan wordt dat niet omzeild en staat de controle op ‘pending’ tot een volgende update; vergelijk eventueel zelf via de links.</p>
    <div class="tblwrap"><table class="tbl"><thead><tr><th>Tijd</th><th>Artikel</th><th>Resultaat</th><th>Toelichting</th><th></th></tr></thead>
    <tbody>${of("wetten").slice(0, 30).map((c) => `<tr><td>${nlTime(c.created)}</td><td><a href="#/r/${c.bwb_id}?${qs({ label: c.label, pad: c.path })}">${esc(c.bwb_id)} ${esc(c.path)}</a></td><td class="r-${c.result}">${esc(c.result)}</td><td>${esc(c.detail || "")}</td><td>${c.url ? `<a href="${esc(c.url)}" target="_blank" rel="noopener">Vergelijk</a>` : ""}</td></tr>`).join("") || `<tr><td colspan="5">Nog geen steekproef.</td></tr>`}</tbody></table></div>
    <h2>Integriteit</h2>
    <div class="tblwrap"><table class="tbl"><thead><tr><th>Tijd</th><th>Controle</th><th>Versie</th><th>Resultaat</th><th>Toelichting</th></tr></thead>
    <tbody>${s.controles.filter((c) => c.kind !== "wetten").slice(0, 30).map((c) => `<tr><td>${nlTime(c.created)}</td><td>${({ hash: "Bronbestanden (SHA-512)", texts: "Teksten (SHA-256)", reparse: "Herparse", upstream: "Opnieuw gedownload" })[c.kind] || esc(c.kind)}</td><td>${esc(c.bwb_id)} ${esc(c.label)}</td><td class="r-${c.result}">${esc(c.result)}</td><td>${esc(c.detail || "")}</td></tr>`).join("") || `<tr><td colspan="5">Nog geen controles.</td></tr>`}</tbody></table></div>`;
  getThemas().then((th) => {
    const probs = th.flatMap((t) => t.problemen.map((p) => `${t.titel}: ${p}`));
    const n = th.reduce((a, t) => a + t.artikelen, 0);
    $("#themacheck").innerHTML = `<h2>Thema’s</h2><p class="hint">${th.length} thema’s met ${n} verwijzingen naar artikelen. ${probs.length
      ? `<span class="r-afwijking">${probs.length === 1 ? "1 verwijzing klopt" : `${probs.length} verwijzingen kloppen`} niet meer met de geldende tekst:</span></p><ul>${probs.map((p) => `<li>${esc(p)}</li>`).join("")}</ul>`
      : `<span class="r-ok">Alle verwijzingen staan in de geldende tekst.</span></p>`}`;
  }).catch(() => {});
}

// ------------------------------------------------------------------ router
let lastKey = null;
async function route() {
  const { parts, params } = parseHash();
  // Alleen opnieuw renderen als de pagina echt verandert (niet bij een pad-sprong binnen hetzelfde wetboek)
  const key = parts.join("/") + "|" + (params.get("label") || "") + "|" + (params.get("datum") || "");
  if (parts[0] === "r" && !parts[2] && key === lastKey && $("#doc")) {
    const t = params.get("pad") || (params.get("art") && findArt(curNodes || [], params.get("art"))?.path);
    if (t) jumpTo(t);
    return;
  }
  lastKey = key;
  wbCleanup?.(); wbCleanup = null;
  onSyncDone = () => {};
  if (parts[0] !== "r" || parts[2]) { currentBwb = parts[0] === "r" ? parts[1] : null; renderTabs(); }
  try {
    if (!parts.length) await viewHome(params);
    else if (parts[0] === "status") await viewStatus();
    else if (parts[0] === "vastgezet") await viewVastgezet();
    else if (parts[0] === "apv") await viewApvKiezen(params);
    else if (parts[0] === "thema" && parts[1]) await viewThema(parts[1], params);
    else if (parts[0] === "r" && parts[2] === "historie") await viewHistorie(parts[1], params);
    else if (parts[0] === "r") await viewRegeling(parts[1], params);
    else if (parts[0] === "regelingen" || parts[0] === "zoek") go("/", { q: params.get("q") });
    else main.innerHTML = `<p class="empty">Pagina niet gevonden. <a href="#/">Naar home</a></p>`;
  } catch (e) {
    main.innerHTML = `<p class="err-box">${esc(e.message)}</p>`;
  }
}

window.addEventListener("hashchange", route);
document.addEventListener("click", (e) => {
  const h = e.target.closest("[data-fold]");
  if (!h) return;
  const u = h.closest(".fold"), open = u.classList.toggle("collapsed") === false;
  h.setAttribute("aria-expanded", String(open));
});
// Wie naar een ingeklapt stuk springt, krijgt het opengeklapt te zien
function unfold(el) {
  const u = el?.closest?.(".fold.collapsed");
  if (u) { u.classList.remove("collapsed"); $("[data-fold]", u)?.setAttribute("aria-expanded", "true"); }
}
wireDrawer();
renderPinState();
loadStatus().then(route);
setInterval(loadStatus, 5 * 60 * 1000);
