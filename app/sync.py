"""Synchronisatie met het BWB.

Dagelijks (delta):
1. SRU: welke regelingen hebben sinds de laatste geslaagde sync (min. overlap) een
   gewijzigde/nieuwe toestand? Plus: regelingen binnen scope die nog ontbreken.
   Is de scope een lijst, dan worden daarnaast álle manifesten binnen scope opgevraagd
   met `If-None-Match`; een ongewijzigd manifest kost dan alleen een 304.
2. Periodiek (FULL_RECONCILE_DAYS): álle manifesten binnen scope onvoorwaardelijk
   nalopen, zodat niets gemist wordt als de SRU-index achterloopt.
3. Per regeling het manifest vergelijken met de database:
   - nieuwe of gewijzigde expressie (andere SHA-512) → downloaden, hash controleren,
     parsen (met tekstinvariant), atomair vervangen;
   - `_deleted="true"` of verdwenen uit manifest → als ingetrokken markeren;
   - alleen metadata gewijzigd (einddatum, zichtdatum) → metadata bijwerken.
4. Fouten per toestand breken de run niet af; de oude versie blijft staan.
   Run-status: ok | partial | failed, met waarschuwing bij partial/failed.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import logging
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

from . import alerts, db
from .bwb import cvdr, parser, repository, sru
from .bwb.http import FetchError
from .config import now_iso, settings, today

log = logging.getLogger("sync")


class RunStats:
    def __init__(self):
        self.regelingen = self.nieuw = self.bijgewerkt = self.ingetrokken = self.ongewijzigd = 0
        self.errors: list[tuple[str, str | None, str]] = []


def _raw_path(bwb_id: str, label: str):
    return settings.raw_dir / bwb_id / f"{label}.xml.gz"


def _store_raw(bwb_id: str, label: str, data: bytes) -> str:
    p = _raw_path(bwb_id, label)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(gzip.compress(data, 6))
    return str(p)


def read_raw(bwb_id: str, label: str) -> bytes | None:
    p = _raw_path(bwb_id, label)
    return gzip.decompress(p.read_bytes()) if p.exists() else None


def parser_versie() -> str:
    """Vingerafdruk van de parsercode. Verandert die, dan wordt alles opnieuw ingelezen (zie reparse_stored)."""
    h = hashlib.sha256()
    for mod in (parser, cvdr):
        h.update(Path(mod.__file__).read_bytes())
    return h.hexdigest()[:16]


def reparse_stored(conn: sqlite3.Connection) -> dict | None:
    """Na een wijziging van de parser: alle opgeslagen versies opnieuw inlezen uit de lokale bronbestanden
    (geen nieuwe download). Zonder dit blijven oudere versies de weergave van de vorige parser houden en
    vindt de herparse-controle daar 'afwijkingen' in die geen beschadiging zijn."""
    versie = parser_versie()
    if db.kv_get(conn, "parser_versie") == versie:
        return None
    rows = conn.execute("SELECT id, bwb_id, label, hash_lokaal, hashcode FROM toestanden"
                        " WHERE status='ok' AND deleted=0 ORDER BY bwb_id, label").fetchall()
    res = {"versies": len(rows), "ingelezen": 0, "overgeslagen": 0, "fout": 0}

    def parse(r):
        data = read_raw(r["bwb_id"], r["label"])
        if data is None or hashlib.sha512(data).hexdigest() != (r["hash_lokaal"] or r["hashcode"]):
            return r, None, None  # ontbreekt of beschadigd: de hashcontrole meldt dat al
        try:
            return r, parser.parse_toestand(data), None
        except Exception as e:  # noqa: BLE001
            return r, None, e

    with ThreadPoolExecutor(max_workers=max(1, settings.download_concurrency)) as pool:
        for r, parsed, err in pool.map(parse, rows):
            if err is not None:
                log.warning("Opnieuw inlezen %s %s mislukt, vorige tekst blijft staan: %s", r["bwb_id"], r["label"], err)
                res["fout"] += 1
            elif parsed is None:
                res["overgeslagen"] += 1
            else:
                with db.transaction(conn):
                    _store_nodes(conn, r["id"], parsed)
                res["ingelezen"] += 1
    db.kv_set(conn, "parser_versie", versie)
    # Eerdere herparse-afwijkingen zijn hiermee opgelost: de database volgt weer de bronbestanden
    conn.execute("UPDATE checks SET result='hersteld', detail=coalesce(detail, '') || ' (hersteld: opnieuw ingelezen"
                 " na parserwijziging)' WHERE kind='reparse' AND result='afwijking'")
    conn.commit()
    log.info("Parser gewijzigd: opgeslagen versies opnieuw ingelezen: %s", res)
    return res


def _store_nodes(conn: sqlite3.Connection, toestand_id: int, parsed: parser.ParsedToestand) -> None:
    conn.execute("DELETE FROM nodes WHERE toestand_id=?", (toestand_id,))
    rows = []
    for n in parsed.nodes:
        text_id = None
        if n.kind in {"unit", "container"}:
            text_id = db.upsert_text(conn, n.plain, n.html, n.xml)
        rows.append((toestand_id, n.path, n.parent_path, n.ord, n.depth, n.kind, n.type, n.label,
                     n.nr, n.titel, n.kop, n.status, n.inwerking, n.bron, n.effect, n.jci,
                     json.dumps(n.bronnen, ensure_ascii=False) if n.bronnen else None,
                     text_id, n.plain if n.kind == "sub" else None))
    conn.executemany(
        "INSERT INTO nodes (toestand_id, path, parent_path, ord, depth, kind, type, label, nr, titel,"
        " kop, status, inwerking, bron, effect, jci, bronnen, text_id, sub_plain)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)


def recompute_actueel(conn: sqlite3.Connection, bwb_id: str) -> None:
    """Per geldigheidsdatum is precies één expressie 'actueel': de meest recente
    publicatie die nu zichtbaar is (zichtdatum_start ≤ vandaag), hoogste volgnummer."""
    t = today().isoformat()
    conn.execute("UPDATE toestanden SET actueel=0 WHERE bwb_id=?", (bwb_id,))
    rows = conn.execute(
        "SELECT id, geldig_van, zicht_van, zicht_tot, volgnummer FROM toestanden"
        " WHERE bwb_id=? AND deleted=0 AND status='ok'", (bwb_id,)).fetchall()
    groups: dict[str, list] = {}
    for r in rows:
        groups.setdefault(r["geldig_van"], []).append(r)
    for rs in groups.values():
        visible = [r for r in rs if (r["zicht_van"] or "0000") <= t <= (r["zicht_tot"] or "9999-12-31")]
        pick = max(visible or rs, key=lambda r: ((r["zicht_van"] or ""), r["volgnummer"]))
        conn.execute("UPDATE toestanden SET actueel=1 WHERE id=?", (pick["id"],))


class IdentityError(ValueError):
    pass


def check_identity(bwb_id: str, ex: repository.Expression, parsed: parser.ParsedToestand) -> None:
    """Het bestand moet zelf zeggen dat het deze versie is (altijd gecontroleerd; essentieel
    als de KOOP-hash niet bij het bestand past)."""
    datum, volg = ex.label.rsplit("_", 1)
    if parsed.bwb_id != bwb_id:
        raise IdentityError(f"XML hoort bij {parsed.bwb_id}, verwacht {bwb_id}")
    if parsed.inwerkingtreding != datum:
        raise IdentityError(f"XML is versie van {parsed.inwerkingtreding}, verwacht {datum}")
    if parsed.vast_deel and not parsed.vast_deel.rstrip("/").endswith(f"/{bwb_id}/{datum}/{volg}"):
        raise IdentityError(f"XML-identificatie {parsed.vast_deel} past niet bij {ex.label}")


def sync_regeling(conn: sqlite3.Connection, bwb_id: str, stats: RunStats, *, with_metadata: bool = True,
                  conditional: bool = False) -> None:
    """conditional=True: sla de regeling over als het manifest sinds de vorige, foutloze
    verwerking niet is gewijzigd (ETag). Alleen als er niets openstaat voor deze regeling."""
    exists = conn.execute("SELECT manifest_etag FROM regelingen WHERE bwb_id=?", (bwb_id,)).fetchone()
    lokaal = cvdr.is_cvdr(bwb_id)  # lokale regelgeving: versies uit de CVDR-zoekservice, geen manifest
    etag = None
    if lokaal:
        conditional = False
    if conditional and exists and exists["manifest_etag"] and not conn.execute(
            "SELECT 1 FROM toestanden WHERE bwb_id=? AND deleted=0 AND (status!='ok' OR error IS NOT NULL)"
            " LIMIT 1", (bwb_id,)).fetchone():
        etag = exists["manifest_etag"]
    if lokaal:
        manifest, new_etag = cvdr.fetch_manifest(bwb_id), None
    else:
        manifest, new_etag = repository.fetch_manifest_if_changed(bwb_id, etag)
    if manifest is None:
        with db.transaction(conn):
            conn.execute("UPDATE regelingen SET laatst_gecontroleerd=? WHERE bwb_id=?", (now_iso(), bwb_id))
            recompute_actueel(conn, bwb_id)  # zichtperiodes hangen af van vandaag
        stats.regelingen += 1
        stats.ongewijzigd += 1
        return
    if manifest.bwb_id != bwb_id:
        raise ValueError(f"Manifest hoort bij {manifest.bwb_id}, verwacht {bwb_id}")
    errors_before = len(stats.errors)

    meta = None
    if (with_metadata or not exists) and not lokaal:
        try:
            meta = sru.metadata(bwb_id)
        except FetchError as e:  # metadata is bijzaak; tekst komt uit de repository
            log.warning("SRU-metadata voor %s niet opgehaald: %s", bwb_id, e)
    with db.transaction(conn):
        conn.execute(
            "INSERT INTO regelingen (bwb_id, titel, soort, authority, rechtsgebieden) VALUES (?,?,?,?,?)"
            " ON CONFLICT(bwb_id) DO UPDATE SET titel=COALESCE(excluded.titel, titel),"
            " soort=COALESCE(excluded.soort, soort), authority=COALESCE(excluded.authority, authority),"
            " rechtsgebieden=COALESCE(excluded.rechtsgebieden, rechtsgebieden)",
            (bwb_id, (meta.title or None) if meta else None, (meta.type or None) if meta else None,
             meta.authority if meta else None,
             json.dumps(meta.rechtsgebieden, ensure_ascii=False) if meta else None))
        conn.execute(
            "UPDATE regelingen SET datum_inwerkingtreding=?, datum_intrekking=?, manifest_gegenereerd=?,"
            " laatst_gecontroleerd=? WHERE bwb_id=?",
            (manifest.datum_inwerkingtreding, manifest.datum_intrekking, manifest.gegenereerd, now_iso(), bwb_id))

    existing = {r["label"]: r for r in conn.execute("SELECT * FROM toestanden WHERE bwb_id=?", (bwb_id,))}
    in_manifest = set()
    to_download: list[repository.Expression] = []

    with db.transaction(conn):
        for ex in manifest.expressions:
            in_manifest.add(ex.label)
            row = existing.get(ex.label)
            fields = (ex.geldig_van, ex.geldig_tot, ex.zicht_van, ex.zicht_tot, ex.volgnummer,
                      ex.laatste_wijziging, ex.size, ex.item if lokaal else None)
            if row is None:
                conn.execute(
                    "INSERT INTO toestanden (bwb_id, label, geldig_van, geldig_tot, zicht_van, zicht_tot,"
                    " volgnummer, laatste_wijziging, size, bron_url, hashcode, deleted, status)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (bwb_id, ex.label, *fields, ex.hashcode, int(ex.deleted),
                     "pending" if not ex.deleted else "ok"))
                if not ex.deleted:
                    to_download.append(ex)
                continue
            conn.execute(
                "UPDATE toestanden SET geldig_van=?, geldig_tot=?, zicht_van=?, zicht_tot=?, volgnummer=?,"
                " laatste_wijziging=?, size=?, bron_url=? WHERE id=?", (*fields, row["id"]))
            if ex.deleted:
                if not row["deleted"]:
                    conn.execute("UPDATE toestanden SET deleted=1 WHERE id=?", (row["id"],))
                    conn.execute("DELETE FROM nodes WHERE toestand_id=?", (row["id"],))
                    stats.ingetrokken += 1
            elif row["deleted"] or row["status"] != "ok" or row["hashcode"] != ex.hashcode or (
                    lokaal and row["laatste_wijziging"] != ex.laatste_wijziging):  # CVDR: geen hash
                to_download.append(ex)
        for label, row in existing.items():
            if label not in in_manifest and not row["deleted"]:
                conn.execute("UPDATE toestanden SET deleted=1 WHERE id=?", (row["id"],))
                conn.execute("DELETE FROM nodes WHERE toestand_id=?", (row["id"],))
                stats.ingetrokken += 1

    def fetch(ex):
        try:
            data, integ = cvdr.fetch_toestand(ex) if lokaal else repository.fetch_toestand(bwb_id, ex)
            parsed = parser.parse_toestand(data)
            check_identity(bwb_id, ex, parsed)
            return ex, data, parsed, integ, None
        except Exception as e:  # noqa: BLE001 — fout per toestand vastleggen, run gaat door
            return ex, None, None, None, e

    with ThreadPoolExecutor(max_workers=max(1, settings.download_concurrency)) as pool:
        for ex, data, parsed, integ, err in pool.map(fetch, to_download):
            row = conn.execute("SELECT id, status, hashcode FROM toestanden WHERE bwb_id=? AND label=?",
                               (bwb_id, ex.label)).fetchone()
            if err is not None:
                msg = f"{type(err).__name__}: {err}"
                log.error("%s %s: %s", bwb_id, ex.label, msg)
                stats.errors.append((bwb_id, ex.label, msg))
                # Vorige inhoud (indien aanwezig) blijft staan en blijft 'ok'
                conn.execute("UPDATE toestanden SET error=? , status=CASE WHEN status='ok' THEN 'ok'"
                             " ELSE 'error' END WHERE id=?", (msg, row["id"]))
                conn.commit()
                continue
            was_ok = row["status"] == "ok" and row["hashcode"]
            with db.transaction(conn):
                raw = _store_raw(bwb_id, ex.label, data)
                _store_nodes(conn, row["id"], parsed)
                conn.execute(
                    "UPDATE toestanden SET status='ok', error=NULL, deleted=0, hashcode=?, downloaded_at=?,"
                    " raw_path=?, integriteit=?, hash_lokaal=? WHERE id=?",
                    (ex.hashcode, now_iso(), raw, integ, hashlib.sha512(data).hexdigest(), row["id"]))
                if parsed.citeertitel or parsed.intitule:
                    conn.execute(
                        "UPDATE regelingen SET citeertitel=COALESCE(?, citeertitel),"
                        " intitule=COALESCE(?, intitule), soort=COALESCE(soort, ?) WHERE bwb_id=?",
                        (parsed.citeertitel or (parsed.intitule if lokaal else None), parsed.intitule,
                         parsed.soort, bwb_id))
            if was_ok:
                stats.bijgewerkt += 1
            else:
                stats.nieuw += 1

    with db.transaction(conn):
        recompute_actueel(conn, bwb_id)
        # ETag alleen bewaren als alles uit dit manifest is verwerkt; anders volgende keer opnieuw
        conn.execute("UPDATE regelingen SET manifest_etag=? WHERE bwb_id=?",
                     (new_etag if len(stats.errors) == errors_before else None, bwb_id))
    stats.regelingen += 1


def _scope_ids(conn) -> set[str] | None:
    return None if settings.scope == "all" else set(settings.scope)


def run(kind: str = "delta", ids: list[str] | None = None, conn: sqlite3.Connection | None = None) -> dict:
    """Voer een sync-run uit. kind: delta | full | manual."""
    own = conn is None
    conn = conn or db.connect()
    db.init(conn)
    stats = RunStats()
    started = now_iso()
    run_id = conn.execute("INSERT INTO sync_runs (started, kind, status) VALUES (?,?, 'running')",
                          (started, kind)).lastrowid
    conn.commit()
    status, message = "ok", ""
    try:
        targets, changed = _targets(conn, kind, ids)
        log.info("Sync %s: %d regelingen te controleren", kind, len(targets))
        conn.execute("UPDATE sync_runs SET totaal=? WHERE id=?", (len(targets), run_id))
        for i, bwb_id in enumerate(sorted(targets), 1):
            try:
                # Niet door SRU gemeld: manifest alleen verwerken als het gewijzigd is
                quiet = changed is not None and bwb_id not in changed
                sync_regeling(conn, bwb_id, stats, with_metadata=not quiet, conditional=quiet)
            except Exception as e:  # noqa: BLE001
                msg = f"{type(e).__name__}: {e}"
                log.error("Regeling %s mislukt: %s", bwb_id, msg)
                stats.errors.append((bwb_id, None, msg))
            conn.execute("UPDATE sync_runs SET regelingen=? WHERE id=?", (i, run_id))
            if i % 50 == 0:
                log.info("… %d/%d regelingen", i, len(targets))
        if kind == "full" or (kind == "delta" and _reconcile_due(conn)):
            db.kv_set(conn, "last_full_reconcile", today().isoformat())
        reparse_stored(conn)
        with db.transaction(conn):
            removed = db.gc_texts(conn)
        log.info("Opgeruimd: %d ongebruikte teksten; %d manifesten ongewijzigd (304)", removed, stats.ongewijzigd)
        if stats.errors:
            status = "partial"
            message = f"{len(stats.errors)} fout(en); eerste: {stats.errors[0][2][:300]}"
    except Exception as e:  # noqa: BLE001 — hele run mislukt (bv. SRU onbereikbaar)
        status, message = "failed", f"{type(e).__name__}: {e}"
        log.exception("Sync mislukt")
    finally:
        conn.executemany("INSERT INTO sync_errors (run_id, bwb_id, label, error) VALUES (?,?,?,?)",
                         [(run_id, b, l, m) for b, l, m in stats.errors[:1000]])
        conn.execute(
            "UPDATE sync_runs SET finished=?, status=?, regelingen=?, nieuw=?, bijgewerkt=?, ingetrokken=?,"
            " fouten=?, message=? WHERE id=?",
            (now_iso(), status, stats.regelingen, stats.nieuw, stats.bijgewerkt, stats.ingetrokken,
             len(stats.errors), message, run_id))
        conn.commit()
    result = {"run_id": run_id, "status": status, "regelingen": stats.regelingen, "nieuw": stats.nieuw,
              "bijgewerkt": stats.bijgewerkt, "ingetrokken": stats.ingetrokken,
              "fouten": len(stats.errors), "message": message}
    if status != "ok":
        alerts.send(f"Synchronisatie {'mislukt' if status == 'failed' else 'deels mislukt'}",
                    f"Run {run_id} ({kind}) gestart {started}: {message}\n"
                    f"Bijgewerkt: {stats.nieuw} nieuw, {stats.bijgewerkt} gewijzigd, "
                    f"{stats.ingetrokken} ingetrokken. De app toont de laatst correct opgehaalde gegevens.")
    if own:
        conn.close()
    return result


def _reconcile_due(conn) -> bool:
    last = db.kv_get(conn, "last_full_reconcile")
    return not last or date.fromisoformat(last) <= today() - timedelta(days=settings.full_reconcile_days)


def last_ok_start(conn) -> str | None:
    row = conn.execute("SELECT started FROM sync_runs WHERE status IN ('ok','partial')"
                       " ORDER BY id DESC LIMIT 1").fetchone()
    return row["started"] if row else None


def _targets(conn, kind: str, ids: list[str] | None) -> tuple[set[str], set[str] | None]:
    """Geeft (te controleren regelingen, door SRU als gewijzigd gemelde regelingen).
    Het tweede is None als alle manifesten onvoorwaardelijk verwerkt moeten worden."""
    if ids:
        return set(ids), None
    scope = _scope_ids(conn)
    known = {r["bwb_id"] for r in conn.execute("SELECT bwb_id FROM regelingen")}
    if kind == "full" or (kind == "delta" and _reconcile_due(conn)):
        if scope is not None:
            return scope, None
        return sru.all_ids() | known, None
    # delta
    last = last_ok_start(conn)
    since = (date.fromisoformat(last[:10]) if last else today()) - timedelta(days=settings.delta_overlap_days)
    changed = sru.changed_since(since)
    if scope is not None:
        # Hele scope, elke dag: wat SRU niet meldt, wordt via de ETag van het manifest bewaakt
        return scope, changed
    return changed, changed
