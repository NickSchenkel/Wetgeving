"""Exporteer de database naar een statische site (GitHub Pages / Cloudflare Pages).

Structuur van de uitvoer:
    index.html, static/*            frontend (static/config.js zet de statische modus aan)
    data/meta.json                  bouwtijd, status (syncs, controles), wetboekenlijst
    data/r/{bwb}/versies.json       alle versies met geldigheids- en zichtperiode
    data/r/{bwb}/v/{label}.json.gz  volledige tekst + structuur van één versie
    data/r/{bwb}/h/{n}.json.gz      historie per artikel (gededupliceerd), verdeeld over shards
    data/r/{bwb}/zoek.json.gz       zoektekst van de geldende versie
    data/themas.json                thema-overzicht; data/t/{id}.json.gz één thema met wettekst

Bestanden zijn gzip-gecomprimeerd (site < 1 GB); de browser pakt ze uit.
De tekst is exact dezelfde als in de API: de export gebruikt dezelfde functies.
"""
from __future__ import annotations

import gzip
import json
import logging
import math
import shutil
import zlib
from pathlib import Path

from . import api, db, themas
from .config import now_iso, settings, today

log = logging.getLogger("static")
STATIC = Path(__file__).resolve().parent.parent / "static"
SHARD_TARGET = 250_000  # bytes (ongecomprimeerd) per historie-shard


def _dump(path: Path, obj, gz: bool) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()
    if gz:
        data = gzip.compress(data, 9, mtime=0)
    path.write_bytes(data)
    return len(data)


def shard_of(path: str, k: int) -> int:
    """Moet gelijk zijn aan crc32() % k in app.js."""
    return zlib.crc32(path.encode()) % k


def _history(conn, bwb_id: str) -> dict[str, list]:
    """Per pad de perioden met gelijke tekst (zelfde logica als /api/regeling/{id}/historie)."""
    versions = conn.execute(
        "SELECT id, label, geldig_van, geldig_tot FROM toestanden WHERE bwb_id=? AND actueel=1 AND deleted=0"
        " AND status='ok' ORDER BY geldig_van", (bwb_id,)).fetchall()
    per_path: dict[str, dict[str, object]] = {}
    for i, v in enumerate(versions):
        for n in conn.execute(
                "SELECT path, text_id, status, inwerking, bron, bronnen FROM nodes WHERE toestand_id=?"
                " AND kind IN ('unit','container')", (v["id"],)):
            per_path.setdefault(n["path"], {})[i] = n
    texts: dict[int, tuple[str, str]] = {}
    out: dict[str, list] = {}
    for path, seen in per_path.items():
        periods: list[dict] = []
        for i, v in enumerate(versions):
            n = seen.get(i)
            tid = n["text_id"] if n else None
            if periods and periods[-1]["_t"] == tid:
                periods[-1]["geldig_tot"] = v["geldig_tot"]
                periods[-1]["versies"].append(v["label"])
                continue
            if tid is not None and tid not in texts:
                row = conn.execute("SELECT html, plain FROM texts WHERE id=?", (tid,)).fetchone()
                texts[tid] = (row["html"], row["plain"])
            periods.append({
                "_t": tid, "geldig_van": v["geldig_van"], "geldig_tot": v["geldig_tot"], "versies": [v["label"]],
                "aanwezig": tid is not None, "status": n["status"] if n else None,
                "inwerking": n["inwerking"] if n else None, "bron": n["bron"] if n else None,
                "bronnen": api._bron_links(n["bronnen"]) if n else [],
                "html": texts[tid][0] if tid is not None else None,
                "plain": texts[tid][1] if tid is not None else None,
                "wetten_url": api.wetten_url(bwb_id, v["label"], path),
            })
        while periods and not periods[0]["aanwezig"]:
            periods.pop(0)
        for p in periods:
            p.pop("_t")
        out[path] = periods
    return out


def build(out: Path, conn=None) -> dict:
    own = conn is None
    conn = conn or db.connect()
    db.init(conn)
    if out.exists():
        shutil.rmtree(out)
    (out / "static").mkdir(parents=True)
    for f in STATIC.iterdir():
        if f.is_file() and f.name != "config.js":
            shutil.copy2(f, out / "static" / f.name)
    built = now_iso()
    # Elke publicatie eigen bestandsversies, zodat een browser nooit oude app.js/styles.css combineert
    # met nieuwe data (GitHub Pages laat bestanden 10 minuten cachen).
    v = "".join(c for c in built if c.isdigit())[:14]
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for f in ("static/styles.css", "static/config.js", "static/app.js"):
        html = html.replace(f'"{f}"', f'"{f}?v={v}"')
    (out / "index.html").write_text(html, encoding="utf-8")
    (out / "static" / "config.js").write_text(
        f"window.WG_STATIC = {json.dumps({'base': 'data/', 'build': built})};\n", encoding="utf-8")
    (out / ".nojekyll").write_text("")  # GitHub Pages: map 'static' en '_'-bestanden niet overslaan

    stats = {"versies": 0, "bytes": 0, "regelingen": 0}
    wetten = api.api_regelingen()
    t = today().isoformat()
    for w in wetten:
        bwb = w["bwb_id"]
        if not w.get("aanwezig"):
            continue
        base = out / "data" / "r" / bwb
        versies = api.api_versies(bwb)
        hist = _history(conn, bwb)
        hist_bytes = sum(len(json.dumps(v, ensure_ascii=False)) for v in hist.values())
        k = max(1, math.ceil(hist_bytes / SHARD_TARGET))
        shards: list[dict] = [{} for _ in range(k)]
        for path, periods in hist.items():
            shards[shard_of(path, k)][path] = periods
        for i, sh in enumerate(shards):
            stats["bytes"] += _dump(base / "h" / f"{i}.json.gz", sh, gz=True)
        w["hist_shards"] = k
        stats["bytes"] += _dump(base / "versies.json", versies, gz=False)
        for v in versies:
            if v["deleted"] or v["status"] != "ok":
                continue
            payload = api.api_regeling(bwb, label=v["label"])
            stats["bytes"] += _dump(base / "v" / f"{v['label']}.json.gz", payload, gz=True)
            stats["versies"] += 1
        # zoektekst van de geldende versie
        cur = conn.execute(
            "SELECT id, label, geldig_van, geldig_tot FROM toestanden WHERE bwb_id=? AND actueel=1 AND deleted=0"
            " AND status='ok' AND geldig_van<=? AND geldig_tot>=? ORDER BY geldig_van DESC LIMIT 1",
            (bwb, t, t)).fetchone()
        if cur:
            rows = conn.execute(
                "SELECT n.path, n.kind, n.type, n.label, n.kop, n.nr, n.status, n.inwerking, n.jci, t.plain"
                " FROM nodes n JOIN texts t ON t.id=n.text_id WHERE n.toestand_id=? AND n.kind IN ('unit','container')"
                " ORDER BY n.ord", (cur["id"],)).fetchall()
            stats["bytes"] += _dump(base / "zoek.json.gz", {
                "versie": cur["label"], "geldig_van": cur["geldig_van"], "geldig_tot": cur["geldig_tot"],
                "items": [dict(r) for r in rows]}, gz=True)
        stats["regelingen"] += 1

    overzicht, volledig = themas.build(themas.load(), lambda b: api.api_regeling(b))
    _dump(out / "data" / "themas.json", overzicht, gz=False)
    for tid, t in volledig.items():
        stats["bytes"] += _dump(out / "data" / "t" / f"{tid}.json.gz", t, gz=True)
    problemen = [f"{t['titel']}: {p}" for t in overzicht for p in t["problemen"]]
    for p in problemen:
        log.warning("Thema: %s", p)
    stats["themas"] = len(overzicht)

    status = api.status_payload(conn)
    status["bezig"] = None
    meta = {"gebouwd": built, "vandaag": t, "status": status, "regelingen": wetten,
            "disclaimer": api.DISCLAIMER, "stale_after_hours": settings.stale_after_hours}
    _dump(out / "data" / "meta.json", meta, gz=False)
    if own:
        conn.close()
    stats["mb"] = round(stats["bytes"] / 1e6, 1)
    log.info("Statische site: %s", stats)
    return stats
