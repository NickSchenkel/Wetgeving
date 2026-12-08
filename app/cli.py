"""Opdrachtregel.

    python -m app.cli sync [--full] [BWBR… …]   synchroniseren
    python -m app.cli verify                     controles draaien
    python -m app.cli daily                      sync + controles (voor cron/systemd)
    python -m app.cli status                     status en waarschuwingen tonen
    python -m app.cli build-static --out site    statische site maken (GitHub/Cloudflare Pages)
"""
from __future__ import annotations

import argparse
import json
import logging
import sys

from . import db, scheduler, sync, verify


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(prog="wetgeving")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sync")
    s.add_argument("--full", action="store_true")
    s.add_argument("ids", nargs="*")
    sub.add_parser("verify")
    sub.add_parser("daily")
    sub.add_parser("status")
    b = sub.add_parser("build-static", help="exporteer naar een statische site")
    b.add_argument("--out", default="site")
    a = ap.parse_args(argv)

    if a.cmd == "sync":
        res = sync.run("manual" if a.ids else ("full" if a.full else "delta"), ids=a.ids or None)
    elif a.cmd == "verify":
        res = verify.run_all()
    elif a.cmd == "daily":
        res = scheduler.daily()
    elif a.cmd == "build-static":
        from pathlib import Path
        from . import static_build
        res = static_build.build(Path(a.out))
    else:
        from .api import status_payload
        conn = db.connect()
        db.init(conn)
        res = status_payload(conn)
        res.pop("controles")
        conn.close()
    print(json.dumps(res, indent=2, ensure_ascii=False, default=str))
    if a.cmd in {"sync", "daily"} and res and res.get("status") == "failed":
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
