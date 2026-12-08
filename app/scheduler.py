"""Dagelijkse sync + controles, en een uurlijkse versheidscontrole.

Draait in het webproces (RUN_SCHEDULER=1). Liever cron/systemd? Zet RUN_SCHEDULER=0
en roep `python -m app.cli daily` aan (zie README).
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from . import alerts, db, sync, verify
from .config import TZ, now_iso, settings

log = logging.getLogger("scheduler")
_lock = threading.Lock()
_sched: BackgroundScheduler | None = None


def daily(kind: str = "delta") -> dict | None:
    """Sync gevolgd door controles. Nooit twee runs tegelijk."""
    if not _lock.acquire(blocking=False):
        log.warning("Sync loopt al; overgeslagen")
        return None
    try:
        conn = db.connect()
        db.init(conn)
        has_data = conn.execute("SELECT count(*) FROM toestanden WHERE status='ok'").fetchone()[0]
        res = sync.run("full" if not has_data else kind, conn=conn)
        if res["status"] != "failed":
            res["controles"] = verify.run_all(conn, res["run_id"])
        conn.close()
        return res
    finally:
        _lock.release()


def trigger(kind: str = "delta") -> bool:
    if _lock.locked():
        return False
    threading.Thread(target=daily, args=(kind,), daemon=True, name=f"sync-{kind}").start()
    return True


def stale_check() -> None:
    """Waarschuw ook als de sync helemaal niet draait (bv. proces hing of server stond uit)."""
    conn = db.connect()
    try:
        row = conn.execute("SELECT finished FROM sync_runs WHERE status IN ('ok','partial')"
                           " AND finished IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()
        if not row:
            return
        age = datetime.now(TZ) - datetime.fromisoformat(row["finished"])
        alerted = db.kv_get(conn, "stale_alerted_for")
        if age > timedelta(hours=settings.stale_after_hours) and alerted != row["finished"]:
            alerts.send("Gegevens verouderd",
                        f"Laatste geslaagde synchronisatie: {row['finished']} ({age.days} d "
                        f"{age.seconds // 3600} u geleden). Controleer of de dagelijkse sync draait.")
            db.kv_set(conn, "stale_alerted_for", row["finished"])
    finally:
        conn.close()


def start() -> None:
    global _sched
    hh, mm = (int(x) for x in settings.sync_time.split(":"))
    _sched = BackgroundScheduler(timezone=TZ)
    _sched.add_job(daily, CronTrigger(hour=hh, minute=mm, timezone=TZ), id="daily",
                   misfire_grace_time=6 * 3600, coalesce=True)
    _sched.add_job(stale_check, "interval", hours=1, id="stale")
    _sched.start()
    conn = db.connect()
    # Run die nog op 'running' staat is onderbroken door een herstart (bv. bij een update)
    conn.execute("UPDATE sync_runs SET status='failed', finished=?, message=? WHERE status='running'",
                 (now_iso(), "Onderbroken door herstart; wordt opnieuw uitgevoerd"))
    empty = not conn.execute("SELECT count(*) FROM toestanden WHERE status='ok'").fetchone()[0]
    last = conn.execute("SELECT finished FROM sync_runs WHERE status IN ('ok','partial')"
                        " AND finished IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()
    known = {r[0] for r in conn.execute("SELECT bwb_id FROM regelingen")}
    conn.close()
    missing = [] if settings.scope == "all" else [b for b in settings.scope if b not in known]
    if empty:
        log.info("Database leeg: eerste volledige sync wordt gestart")
        trigger("full")
    elif missing:
        log.info("Nieuwe regelingen in scope (%d): direct ophalen", len(missing))
        trigger("delta")
    elif not last or datetime.now(TZ) - datetime.fromisoformat(last["finished"]) > timedelta(hours=20):
        # Pc stond uit op het geplande tijdstip: direct inhalen bij het opstarten
        log.info("Laatste sync is ouder dan 20 uur: inhaalsync wordt gestart")
        trigger("delta")


def stop() -> None:
    if _sched:
        _sched.shutdown(wait=False)


def next_run() -> str | None:
    if not _sched:
        return None
    job = _sched.get_job("daily")
    return job.next_run_time.isoformat() if job and job.next_run_time else None
