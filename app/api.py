"""HTTP-API en statische frontend."""
from __future__ import annotations

import json
import logging
import os
import re
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles

from . import db, scheduler, sync, themas
from .bwb.parser import path_to_anchor, wetten_url
from .config import APV_DEFAULT, BEKENDMAKINGEN_URL, REPO_URL, TZ, WET_INFO, settings, today

log = logging.getLogger("api")
STATIC = Path(__file__).resolve().parent.parent / "static"
BWB_RE = re.compile(r"^(BWB[RV]\d{7}|CVDR\d+)$")

DISCLAIMER = (
    "Deze app toont geconsolideerde teksten uit het Basiswettenbestand (BWB) van KOOP, zoals ook "
    "gepubliceerd op wetten.overheid.nl, en gemeentelijke regels uit de CVDR (lokaleregelgeving.overheid.nl). "
    "Aan deze weergave kunnen geen rechten worden ontleend. "
    "Alleen de bekendmaking in het Staatsblad, de Staatscourant, het Gemeenteblad of een ander officieel publicatieblad "
    "is de officiële, rechtsgeldige versie (zie officielebekendmakingen.nl)."
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    conn = db.connect()
    db.init(conn)
    conn.close()
    if settings.run_scheduler:
        scheduler.start()
    yield
    scheduler.stop()


app = FastAPI(title="Wetgeving", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")
app.add_middleware(GZipMiddleware, minimum_size=2048)  # grote wetboeken (WvSv ≈ 6 MB XML)


@app.middleware("http")
async def no_index(request, call_next):
    """Deelbaar via een link, maar niet vindbaar via zoekmachines."""
    resp = await call_next(request)
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    return resp


@app.get("/robots.txt", include_in_schema=False)
def robots():
    return Response("User-agent: *\nDisallow: /\n", media_type="text/plain")


def _conn():
    c = db.connect()
    return c


def _parse_date(s: str | None) -> date:
    if not s:
        return today()
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise HTTPException(400, "Datum moet JJJJ-MM-DD zijn")


def _check_id(bwb_id: str) -> str:
    if not BWB_RE.match(bwb_id):
        raise HTTPException(400, "Ongeldig BWB-id")
    return bwb_id


def _version_state(t: dict, ref: date) -> str:
    r = ref.isoformat()
    if t["geldig_van"] > r:
        return "toekomstig"
    if t["geldig_tot"] < r:
        return "historisch"
    return "geldend"


def _version_dict(t, ref: date | None = None) -> dict:
    d = dict(t)
    d["staat"] = _version_state(d, ref or today())
    d["wetten_url"] = wetten_url(d["bwb_id"], d["label"])
    d["bron_xml_url"] = d.get("bron_url") or f"{REPO_URL}/{d['bwb_id']}/{d['label']}/xml/{d['bwb_id']}_{d['label']}.xml"
    d["herzien"] = not d["actueel"] and not d["deleted"]
    for k in ("raw_path", "hashcode", "hash_lokaal"):
        d.pop(k, None)
    return d


def _bron_links(bronnen_json: str | None) -> list[dict]:
    out = []
    for b in json.loads(bronnen_json) if bronnen_json else []:
        label = f"{b.get('soort') or ''}. {b.get('jaar') or ''}, {b.get('nr') or ''}".strip()
        out.append({**b, "label": label,
                    "url": f"{BEKENDMAKINGEN_URL}/{b['urlid']}.html" if b.get("urlid") else None})
    return out


def _pick_version(conn, bwb_id: str, datum: date | None, label: str | None):
    if label:
        t = conn.execute("SELECT * FROM toestanden WHERE bwb_id=? AND label=?", (bwb_id, label)).fetchone()
        if not t:
            raise HTTPException(404, "Versie niet gevonden")
        if t["deleted"]:
            raise HTTPException(410, "Deze versie is door KOOP ingetrokken en wordt niet getoond")
        return t
    d = (datum or today()).isoformat()
    t = conn.execute(
        "SELECT * FROM toestanden WHERE bwb_id=? AND actueel=1 AND deleted=0 AND status='ok'"
        " AND geldig_van<=? AND geldig_tot>=? ORDER BY geldig_van DESC LIMIT 1", (bwb_id, d, d)).fetchone()
    return t


# -------------------------------------------------------------------- status

def status_payload(conn) -> dict:
    runs = [dict(r) for r in conn.execute("SELECT * FROM sync_runs ORDER BY id DESC LIMIT 10")]
    last_ok = conn.execute("SELECT * FROM sync_runs WHERE status IN ('ok','partial') AND finished IS NOT NULL"
                           " ORDER BY id DESC LIMIT 1").fetchone()
    last = next((r for r in runs if r["status"] != "running"), None)
    running = any(r["status"] == "running" for r in runs[:1])
    warnings = []
    if not last_ok:
        warnings.append({"level": "error", "text": "Er zijn nog geen gegevens succesvol gesynchroniseerd."
                         + (" De eerste synchronisatie loopt." if running else "")})
    else:
        age = datetime.now(TZ) - datetime.fromisoformat(last_ok["finished"])
        if age > timedelta(hours=settings.stale_after_hours):
            warnings.append({"level": "error", "text":
                             f"Gegevens mogelijk verouderd: laatste geslaagde synchronisatie op "
                             f"{last_ok['finished'][:16].replace('T', ' ')}."})
    if last and last["status"] == "failed":
        warnings.append({"level": "error", "text": f"Laatste synchronisatie mislukt: {last['message']}"})
    elif last and last["status"] == "partial":
        warnings.append({"level": "warning", "text":
                         f"Laatste synchronisatie deels mislukt ({last['fouten']} fout(en)). "
                         "Getroffen versies tonen de laatst correct opgehaalde tekst."})
    week = (datetime.now(TZ) - timedelta(days=7)).isoformat()
    checks = [dict(r) for r in conn.execute(
        "SELECT * FROM checks WHERE created>=? ORDER BY id DESC LIMIT 200", (week,))]
    bad_integ = [c for c in checks if c["result"] == "afwijking" and c["kind"] != "wetten"]
    bad_wet = [c for c in checks if c["result"] == "afwijking" and c["kind"] == "wetten"]
    if bad_integ:
        warnings.append({"level": "error", "text":
                         f"Integriteitscontrole vond {len(bad_integ)} afwijking(en) in de afgelopen 7 dagen."})
    if len(bad_wet) >= settings.afwijking_drempel:
        warnings.append({"level": "warning", "text":
                         f"Steekproef vond {len(bad_wet)} verschillen met wetten.overheid.nl in de afgelopen 7 dagen."})
    elif bad_wet:
        warnings.append({"level": "info", "text":
                         f"Steekproef vond {len(bad_wet)} verschil met wetten.overheid.nl (onder de drempel van "
                         f"{settings.afwijking_drempel}). Bekijk het hieronder."})
    wet = [c for c in checks if c["kind"] == "wetten"]
    if wet and all(c["result"] in ("pending", "geblokkeerd") for c in wet[:settings.sample_size or 1]):
        warnings.append({"level": "info", "text":
                         "Steekproef tegen wetten.overheid.nl staat op pending: de site weigerde de verzoeken. "
                         "De overige controles zijn wel uitgevoerd."})
    counts = conn.execute(
        "SELECT (SELECT count(*) FROM regelingen) AS regelingen,"
        " (SELECT count(*) FROM toestanden WHERE deleted=0 AND status='ok') AS versies,"
        " (SELECT count(*) FROM texts) AS teksten").fetchone()
    cur = runs[0] if runs and runs[0]["status"] == "running" else None
    if cur:  # een lopende eerste sync is geen probleem
        warnings = [w for w in warnings if not w["text"].startswith("Er zijn nog geen gegevens")]
    # Een APV zonder geldende versie: meestal heeft de gemeente een nieuwe APV (nieuw CVDR-id) vastgesteld
    t = today().isoformat()
    for b, info in WET_INFO.items():
        if info.get("groep") != "apv":
            continue
        heeft = conn.execute("SELECT max(geldig_tot) FROM toestanden WHERE bwb_id=? AND status='ok' AND deleted=0",
                             (b,)).fetchone()[0]
        if heeft and heeft < t:
            warnings.append({"level": "warning", "text":
                             f"De APV van {info['gemeente']} ({b}) is vervallen per {heeft}. De gemeente heeft "
                             "waarschijnlijk een nieuwe APV vastgesteld; zet het nieuwe CVDR-id in app/config.py."})
    onbevestigd = conn.execute("SELECT count(*) FROM toestanden WHERE integriteit='identiteit' AND deleted=0").fetchone()[0]
    # Fouten uit de laatste afgeronde run, één regel per regeling (met het aantal mislukte versies)
    fouten = [dict(r) for r in conn.execute(
        "SELECT bwb_id, count(*) AS aantal, min(label) AS label, substr(min(error), 1, 600) AS error FROM sync_errors"
        " WHERE run_id=(SELECT max(id) FROM sync_runs WHERE finished IS NOT NULL) GROUP BY bwb_id ORDER BY bwb_id")] \
        if last else []
    return {
        "bezig": {"gestart": cur["started"], "soort": cur["kind"], "klaar": cur["regelingen"] or 0,
                  "totaal": cur["totaal"]} if cur else None,
        "hash_niet_bevestigd": onbevestigd,
        "afwijking_drempel": settings.afwijking_drempel,
        "vandaag": today().isoformat(),
        "laatste_geslaagde_sync": dict(last_ok) if last_ok else None,
        "runs": runs,
        "waarschuwingen": warnings,
        "controles": checks[:100],
        "aantallen": dict(counts),
        "sync_fouten": fouten,
        "scope": settings.scope if settings.scope == "all" else list(settings.scope),
        "volgende_sync": scheduler.next_run(),
        "disclaimer": DISCLAIMER,
    }


@app.get("/api/status")
def api_status():
    conn = _conn()
    try:
        return status_payload(conn)
    finally:
        conn.close()


@app.get("/api/health")
def api_health():
    conn = _conn()
    try:
        s = status_payload(conn)
    finally:
        conn.close()
    errors = [w["text"] for w in s["waarschuwingen"] if w["level"] == "error"]
    return JSONResponse({"ok": not errors, "problemen": errors}, status_code=503 if errors else 200)


@app.post("/api/sync")
def api_sync(kind: str = "delta", authorization: str | None = Header(None)):
    token = os.getenv("ADMIN_TOKEN")
    if not token or authorization != f"Bearer {token}":
        raise HTTPException(403, "ADMIN_TOKEN vereist")
    if kind not in {"delta", "full"}:
        raise HTTPException(400, "kind = delta | full")
    started = scheduler.trigger(kind)
    return {"gestart": started}


# --------------------------------------------------------------- regelingen

@app.get("/api/regelingen")
def api_regelingen():
    """Wetboeken voor de homepage: politiewetten eerst (vaste volgorde), daarna de rest alfabetisch.
    Ook regelingen die nog niet zijn opgehaald staan erin (aanwezig=false)."""
    conn = _conn()
    try:
        t = today().isoformat()
        rows = {r["bwb_id"]: dict(r) for r in conn.execute(
            "SELECT r.bwb_id, r.titel, r.citeertitel, r.soort, r.datum_intrekking,"
            " s.geldig_van, s.label,"
            " (SELECT count(*) FROM nodes n WHERE n.toestand_id=s.id AND n.type='artikel'"
            "   AND COALESCE(n.status,'') != 'vervallen') AS artikelen,"
            " (SELECT min(f.geldig_van) FROM toestanden f WHERE f.bwb_id=r.bwb_id AND f.actueel=1"
            "   AND f.deleted=0 AND f.status='ok' AND f.geldig_van > ?) AS volgende_wijziging"
            " FROM regelingen r LEFT JOIN toestanden s ON s.bwb_id=r.bwb_id AND s.actueel=1 AND s.deleted=0"
            "   AND s.status='ok' AND s.geldig_van<=? AND s.geldig_tot>=?", (t, t, t))}
        ids = list(WET_INFO) + sorted((b for b in rows if b not in WET_INFO),
                                      key=lambda b: (rows[b]["citeertitel"] or rows[b]["titel"] or b).lower())
        if settings.scope != "all":
            ids = [b for b in ids if b in settings.scope]  # bv. een vervangen APV-id niet meer tonen
        out = []
        for b in ids:
            r = rows.get(b, {"bwb_id": b})
            info = WET_INFO.get(b, {})
            out.append({**r, "naam": r.get("citeertitel") or r.get("titel") or info.get("officiele_naam") or b,
                        "afkorting": info.get("afkorting"), "omschrijving": info.get("omschrijving"),
                        "politie": b in WET_INFO, "aanwezig": bool(r.get("label")),
                        **({"groep": info["groep"], "gemeente": info["gemeente"]} if info.get("groep") else {})})
        return out
    finally:
        conn.close()


@app.get("/api/regeling/{bwb_id}/versies")
def api_versies(bwb_id: str):
    _check_id(bwb_id)
    conn = _conn()
    try:
        rows = conn.execute("SELECT * FROM toestanden WHERE bwb_id=? ORDER BY geldig_van DESC, volgnummer DESC",
                            (bwb_id,)).fetchall()
        if not rows:
            raise HTTPException(404, "Regeling niet gevonden")
        return [_version_dict(r) for r in rows]
    finally:
        conn.close()


def _future_diff(conn, bwb_id: str, version) -> dict:
    """Vergelijk met de eerstvolgende toekomstige versie (na vandaag)."""
    ref = max(today().isoformat(), version["geldig_van"])
    nxt = conn.execute(
        "SELECT * FROM toestanden WHERE bwb_id=? AND actueel=1 AND deleted=0 AND status='ok' AND geldig_van>?"
        " ORDER BY geldig_van LIMIT 1", (bwb_id, ref)).fetchone()
    if not nxt or version["geldig_van"] > today().isoformat():
        return {"versie": None, "gewijzigd": {}, "nieuw": []}
    cur = {r["path"]: r["text_id"] for r in conn.execute(
        "SELECT path, text_id FROM nodes WHERE toestand_id=? AND kind='unit'", (version["id"],))}
    fut = conn.execute("SELECT path, text_id, label, kop FROM nodes WHERE toestand_id=? AND kind='unit'"
                       " ORDER BY ord", (nxt["id"],)).fetchall()
    futmap = {r["path"]: r["text_id"] for r in fut}
    changed = {p: ("gewijzigd" if p in futmap else "verdwijnt")
               for p, tid in cur.items() if futmap.get(p) != tid}
    new = [{"path": r["path"], "kop": r["kop"] or r["label"]} for r in fut if r["path"] not in cur]
    return {"versie": _version_dict(nxt), "gewijzigd": changed, "nieuw": new}


@app.get("/api/regeling/{bwb_id}")
def api_regeling(bwb_id: str, datum: str | None = None, label: str | None = None):
    _check_id(bwb_id)
    conn = _conn()
    try:
        reg = conn.execute("SELECT * FROM regelingen WHERE bwb_id=?", (bwb_id,)).fetchone()
        if not reg:
            raise HTTPException(404, "Regeling niet (of nog niet) gesynchroniseerd")
        ref = _parse_date(datum)
        v = _pick_version(conn, bwb_id, ref, label)
        if not v:
            return {"regeling": dict(reg), "versie": None, "nodes": [],
                    "melding": f"Geen geldende versie op {ref:%d-%m-%Y}."}
        fut = _future_diff(conn, bwb_id, v)
        nodes = []
        for n in conn.execute(
                "SELECT n.*, t.html FROM nodes n LEFT JOIN texts t ON t.id=n.text_id"
                " WHERE n.toestand_id=? AND n.kind IN ('container','unit') ORDER BY n.ord", (v["id"],)):
            d = dict(n)
            d["anchor"] = path_to_anchor(d["path"])
            d["wetten_url"] = wetten_url(bwb_id, v["label"], d["path"], d["jci"])
            d["bronnen"] = _bron_links(d["bronnen"])
            d["toekomst"] = fut["gewijzigd"].get(d["path"])
            for k in ("toestand_id", "text_id", "sub_plain"):
                d.pop(k, None)
            nodes.append(d)
        return {
            "regeling": {**dict(reg), **WET_INFO.get(bwb_id, {})},
            "versie": _version_dict(v, today()),
            "peildatum": ref.isoformat(),
            "toekomstige_versie": fut["versie"],
            "toekomstig_nieuw": fut["nieuw"],
            "nodes": nodes,
            "disclaimer": DISCLAIMER,
        }
    finally:
        conn.close()


_themas_cache: dict = {}


def themas_data() -> tuple[list[dict], dict[str, dict]]:
    """Thema's met de geldende wettekst. Opnieuw opgebouwd na elke sync of datumwissel."""
    conn = _conn()
    try:
        row = conn.execute("SELECT max(id) FROM sync_runs WHERE finished IS NOT NULL").fetchone()
    finally:
        conn.close()
    key = (row[0], today().isoformat(), themas.FILE.stat().st_mtime)
    if _themas_cache.get("key") != key:
        _themas_cache["data"] = themas.build(themas.load(), lambda b: api_regeling(b))
        _themas_cache["key"] = key
    return _themas_cache["data"]


@app.get("/api/themas")
def api_themas():
    return themas_data()[0]


@app.get("/api/thema/{tid}")
def api_thema(tid: str):
    t = themas_data()[1].get(tid)
    if not t:
        raise HTTPException(404, "Thema niet gevonden")
    return t


@app.get("/api/regeling/{bwb_id}/historie")
def api_historie(bwb_id: str, pad: str):
    """Alle versies van één artikel/onderdeel, samengevoegd tot perioden met gelijke tekst."""
    _check_id(bwb_id)
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT s.label, s.geldig_van, s.geldig_tot, n.text_id, n.status, n.inwerking, n.kop, n.label AS nlabel,"
            " n.bron, n.bronnen, t.html, t.plain FROM toestanden s"
            " LEFT JOIN nodes n ON n.toestand_id=s.id AND n.path=? AND n.kind IN ('unit','container')"
            " LEFT JOIN texts t ON t.id=n.text_id"
            " WHERE s.bwb_id=? AND s.actueel=1 AND s.deleted=0 AND s.status='ok' ORDER BY s.geldig_van",
            (pad, bwb_id)).fetchall()
        periods: list[dict] = []
        for r in rows:
            key = r["text_id"]
            if periods and periods[-1]["text_id"] == key:
                periods[-1]["geldig_tot"] = r["geldig_tot"]
                periods[-1]["versies"].append(r["label"])
                continue
            periods.append({
                "text_id": key, "geldig_van": r["geldig_van"], "geldig_tot": r["geldig_tot"],
                "versies": [r["label"]], "aanwezig": key is not None, "status": r["status"],
                "inwerking": r["inwerking"], "bron": r["bron"], "bronnen": _bron_links(r["bronnen"]),
                "html": r["html"], "plain": r["plain"],
                "staat": _version_state({"geldig_van": r["geldig_van"], "geldig_tot": r["geldig_tot"]}, today()),
                "wetten_url": wetten_url(bwb_id, r["label"], pad),
            })
        for p in periods:
            p["staat"] = _version_state(p, today())
            p.pop("text_id")
        while periods and not periods[0]["aanwezig"]:
            periods.pop(0)  # perioden vóórdat het artikel bestond
        return {"pad": pad, "perioden": periods}
    finally:
        conn.close()


@app.get("/api/regeling/{bwb_id}/xml")
def api_xml(bwb_id: str, label: str):
    """Het letterlijke bronbestand zoals gedownload (SHA-512 gecontroleerd)."""
    _check_id(bwb_id)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}_\d+", label):
        raise HTTPException(400, "Ongeldig label")
    data = sync.read_raw(bwb_id, label)
    if data is None:
        raise HTTPException(404, "Bronbestand niet lokaal aanwezig")
    return Response(data, media_type="application/xml")


# -------------------------------------------------------------------- zoeken

_TOKEN = re.compile(r'"([^"]+)"|(\S+)')


def fts_query(q: str) -> str | None:
    """Gebruikersinvoer → veilige FTS5-query. "zinsdeel" blijft een frase, woord* = voorvoegsel."""
    parts = []
    for phrase, word in _TOKEN.findall(q):
        if phrase:
            cleaned = phrase.replace('"', " ").strip()
            if cleaned:
                parts.append(f'"{cleaned}"')
        else:
            prefix = word.endswith("*")
            w = re.sub(r"[^\w\-.:/]", "", word.rstrip("*"), flags=re.UNICODE)
            if not w:
                continue
            parts.append(f'"{w}"' + ("*" if prefix else ""))
    return " ".join(parts) if parts else None


@app.get("/api/zoek")
def api_zoek(q: str, datum: str | None = None, regeling: str | None = None, soort: str | None = None,
             vervallen: bool = False, limit: int = Query(30, le=100), offset: int = 0, apv: str | None = None):
    """apv: de gekozen gemeente-APV. Zonder 'regeling' zoekt de app alleen in die APV, niet in alle 27."""
    ref = _parse_date(datum).isoformat()
    fq = fts_query(q)
    conn = _conn()
    try:
        regs = []
        if not regeling and offset == 0 and len(q.strip()) >= 2:
            like = f"%{q.strip()}%"
            regs = [dict(r) for r in conn.execute(
                "SELECT bwb_id, titel, citeertitel, soort, datum_intrekking FROM regelingen"
                " WHERE titel LIKE ? OR citeertitel LIKE ? OR bwb_id = ? LIMIT 8", (like, like, q.strip()))]
        if not fq:
            return {"regelingen": regs, "resultaten": [], "peildatum": ref}
        where = ["texts_fts MATCH ?", "n.kind IN ('unit','container')", "n.type NOT IN ('intitule','citeertitel')",
                 "s.actueel=1", "s.deleted=0",
                 "s.status='ok'", "s.geldig_van<=?", "s.geldig_tot>=?"]
        args: list = [fq, ref, ref]
        if not vervallen:
            where.append("COALESCE(n.status,'') != 'vervallen'")
        if regeling:
            where.append("s.bwb_id=?")
            args.append(_check_id(regeling))
        else:
            andere = [b for b, i in WET_INFO.items() if i.get("groep") == "apv" and b != (apv or APV_DEFAULT)]
            if andere:
                where.append(f"s.bwb_id NOT IN ({','.join('?' * len(andere))})")
                args.extend(andere)
        if soort:
            where.append("r.soort=?")
            args.append(soort)
        sql = (
            "SELECT n.path, n.kind, n.type, n.label, n.kop, n.nr, n.status, n.inwerking, n.jci,"
            " s.bwb_id, s.label AS versie, s.geldig_van, s.geldig_tot,"
            " COALESCE(r.citeertitel, r.titel) AS regeling_titel, r.soort,"
            " snippet(texts_fts, 0, '[[', ']]', ' … ', 24) AS fragment, bm25(texts_fts) AS score"
            " FROM texts_fts JOIN texts t ON t.id=texts_fts.rowid JOIN nodes n ON n.text_id=t.id"
            " JOIN toestanden s ON s.id=n.toestand_id JOIN regelingen r ON r.bwb_id=s.bwb_id"
            f" WHERE {' AND '.join(where)} ORDER BY score LIMIT ? OFFSET ?")
        rows = conn.execute(sql, (*args, limit + 1, offset)).fetchall()
        res = []
        for r in rows[:limit]:
            d = dict(r)
            d["anchor"] = path_to_anchor(d["path"])
            d["wetten_url"] = wetten_url(d["bwb_id"], d["versie"], d["path"], d["jci"])
            res.append(d)
        return {"regelingen": regs, "resultaten": res, "meer": len(rows) > limit, "peildatum": ref, "query": fq}
    finally:
        conn.close()


@app.get("/api/resolve")
def api_resolve(jci: str, datum: str | None = None):
    """jci-verwijzing (bv. uit een extref) → regeling + pad in deze app, als aanwezig."""
    m = re.search(r"c:(BWB[RV]\d{7})", jci)
    if not m:
        raise HTTPException(400, "Geen BWB-id in jci")
    bwb_id = m.group(1)
    params = dict(p.split("=", 1) for p in jci.split("&")[1:] if "=" in p)
    conn = _conn()
    try:
        v = _pick_version(conn, bwb_id, _parse_date(datum or params.get("g")), None)
        if not v:
            return {"bwb_id": bwb_id, "pad": None, "aanwezig": False}
        if "artikel" not in params:
            return {"bwb_id": bwb_id, "pad": None, "aanwezig": True}
        cands = conn.execute("SELECT path FROM nodes WHERE toestand_id=? AND type='artikel' AND nr=?",
                             (v["id"], params["artikel"])).fetchall()
        paths = [c["path"] for c in cands]
        for key in ("boek", "hoofdstuk", "titeldeel", "afdeling", "paragraaf"):
            if key in params and len(paths) > 1:
                paths = [p for p in paths if f"{key.capitalize()}{params[key]}" in p] or paths
        return {"bwb_id": bwb_id, "pad": paths[0] if paths else None, "aanwezig": True}
    finally:
        conn.close()


# ------------------------------------------------------------------- frontend

app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")
