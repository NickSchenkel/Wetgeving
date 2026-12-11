"""SQLite-opslag met FTS5-zoekindex.

Teksten worden content-adressed opgeslagen (sha256 van het XML-fragment): een artikel
dat in 100 versies gelijk blijft, staat één keer in `texts` en één keer in de index.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .config import settings

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS regelingen (
    bwb_id TEXT PRIMARY KEY,
    titel TEXT,
    citeertitel TEXT,
    intitule TEXT,
    soort TEXT,
    authority TEXT,
    rechtsgebieden TEXT,
    datum_inwerkingtreding TEXT,
    datum_intrekking TEXT,
    manifest_gegenereerd TEXT,
    laatst_gecontroleerd TEXT,
    manifest_etag TEXT                      -- ETag van het laatst volledig verwerkte manifest
);

CREATE TABLE IF NOT EXISTS toestanden (
    id INTEGER PRIMARY KEY,
    bwb_id TEXT NOT NULL REFERENCES regelingen(bwb_id),
    label TEXT NOT NULL,
    geldig_van TEXT NOT NULL,
    geldig_tot TEXT NOT NULL,
    zicht_van TEXT,
    zicht_tot TEXT,
    volgnummer INTEGER NOT NULL,
    hashcode TEXT,
    size INTEGER,
    laatste_wijziging TEXT,
    deleted INTEGER NOT NULL DEFAULT 0,
    actueel INTEGER NOT NULL DEFAULT 0,   -- 1 = huidige publicatie voor deze geldigheidsperiode
    status TEXT NOT NULL DEFAULT 'pending', -- pending | ok | error
    error TEXT,
    downloaded_at TEXT,
    raw_path TEXT,
    integriteit TEXT,                       -- sha512 | identiteit (KOOP-hash past niet bij het bestand) | geen-hash (CVDR)
    hash_lokaal TEXT,                       -- SHA-512 van het opgeslagen bestand (lokale corruptie)
    UNIQUE (bwb_id, label)
);
CREATE INDEX IF NOT EXISTS toestanden_geldig ON toestanden (bwb_id, actueel, geldig_van, geldig_tot);

CREATE TABLE IF NOT EXISTS texts (
    id INTEGER PRIMARY KEY,
    hash TEXT NOT NULL UNIQUE,
    plain TEXT NOT NULL,
    html TEXT NOT NULL,
    xml TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS texts_fts USING fts5(
    plain, content='texts', content_rowid='id',
    tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS texts_ai AFTER INSERT ON texts BEGIN
    INSERT INTO texts_fts(rowid, plain) VALUES (new.id, new.plain);
END;
CREATE TRIGGER IF NOT EXISTS texts_ad AFTER DELETE ON texts BEGIN
    INSERT INTO texts_fts(texts_fts, rowid, plain) VALUES ('delete', old.id, old.plain);
END;

CREATE TABLE IF NOT EXISTS nodes (
    id INTEGER PRIMARY KEY,
    toestand_id INTEGER NOT NULL REFERENCES toestanden(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    parent_path TEXT,
    ord INTEGER NOT NULL,
    depth INTEGER NOT NULL,
    kind TEXT NOT NULL,          -- container | unit | sub
    type TEXT NOT NULL,
    label TEXT,
    nr TEXT,                     -- artikelnummer als tekst (bv. "7a", "6:3:3")
    titel TEXT,
    kop TEXT,
    status TEXT,
    inwerking TEXT,
    bron TEXT,
    effect TEXT,
    jci TEXT,
    bronnen TEXT,
    text_id INTEGER REFERENCES texts(id),
    sub_plain TEXT
);
CREATE INDEX IF NOT EXISTS nodes_toestand ON nodes (toestand_id, ord);
CREATE INDEX IF NOT EXISTS nodes_path ON nodes (toestand_id, path);
CREATE INDEX IF NOT EXISTS nodes_text ON nodes (text_id);

CREATE TABLE IF NOT EXISTS sync_runs (
    id INTEGER PRIMARY KEY,
    started TEXT NOT NULL,
    finished TEXT,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,        -- running | ok | partial | failed
    regelingen INTEGER DEFAULT 0,
    nieuw INTEGER DEFAULT 0,
    bijgewerkt INTEGER DEFAULT 0,
    ingetrokken INTEGER DEFAULT 0,
    fouten INTEGER DEFAULT 0,
    totaal INTEGER,
    message TEXT
);

CREATE TABLE IF NOT EXISTS sync_errors (
    id INTEGER PRIMARY KEY,
    run_id INTEGER REFERENCES sync_runs(id),
    bwb_id TEXT,
    label TEXT,
    error TEXT
);

CREATE TABLE IF NOT EXISTS checks (
    id INTEGER PRIMARY KEY,
    created TEXT NOT NULL,
    run_id INTEGER,
    kind TEXT NOT NULL,          -- hash | texts | reparse | upstream | wetten
    bwb_id TEXT,
    label TEXT,
    path TEXT,
    result TEXT NOT NULL,        -- ok | afwijking | geblokkeerd | fout | overgeslagen
    detail TEXT,
    url TEXT
);
CREATE INDEX IF NOT EXISTS checks_created ON checks (created);

CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
"""


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = path or settings.db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, check_same_thread=False, isolation_level=None)
    # autocommit; meerstaps-wijzigingen gaan expliciet via transaction()
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


MIGRATIONS = [
    ("toestanden", "integriteit", "TEXT"),
    ("toestanden", "hash_lokaal", "TEXT"),
    ("sync_runs", "totaal", "INTEGER"),
    ("regelingen", "manifest_etag", "TEXT"),
    ("toestanden", "bron_url", "TEXT"),       # alleen CVDR: URL van het XML-bestand (geen vast patroon)
]


def init(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    for table, col, typ in MIGRATIONS:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if col not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
    # Weigeringen van wetten.overheid.nl (bot-controle, HTTP 403/429, netwerk) heten 'pending', niet fout
    conn.execute("UPDATE checks SET result='pending' WHERE kind='wetten' AND (result='geblokkeerd'"
                 " OR (result='fout' AND (detail LIKE 'HTTP 4%' OR detail LIKE 'HTTP 5%' OR detail LIKE 'Netwerkfout%')))")
    conn.commit()


@contextmanager
def transaction(conn: sqlite3.Connection):
    conn.execute("BEGIN")
    try:
        yield conn
    except BaseException:
        conn.rollback()
        raise
    else:
        conn.commit()


def kv_get(conn, k: str, default=None):
    row = conn.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
    return json.loads(row["v"]) if row else default


def kv_set(conn, k: str, v) -> None:
    conn.execute("INSERT INTO kv(k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                 (k, json.dumps(v)))


def upsert_text(conn, plain: str, html: str, xml: str) -> int:
    h = hashlib.sha256(xml.encode()).hexdigest()
    row = conn.execute("SELECT id, plain, html FROM texts WHERE hash=?", (h,)).fetchone()
    if row:
        if row["plain"] != plain or row["html"] != html:
            # Zelfde bron-XML, andere weergave: opgeslagen door een eerdere versie van de parser.
            # De weergave van de huidige parser geldt; anders erft een nieuwe versie een verouderde tekst.
            conn.execute("INSERT INTO texts_fts(texts_fts, rowid, plain) VALUES ('delete', ?, ?)", (row["id"], row["plain"]))
            conn.execute("UPDATE texts SET plain=?, html=? WHERE id=?", (plain, html, row["id"]))
            conn.execute("INSERT INTO texts_fts(rowid, plain) VALUES (?, ?)", (row["id"], plain))
        return row["id"]
    cur = conn.execute("INSERT INTO texts(hash, plain, html, xml) VALUES (?,?,?,?)", (h, plain, html, xml))
    return cur.lastrowid


def gc_texts(conn) -> int:
    """Verwijder teksten die door geen enkele knoop meer gebruikt worden."""
    cur = conn.execute("DELETE FROM texts WHERE id NOT IN (SELECT text_id FROM nodes WHERE text_id IS NOT NULL)")
    return cur.rowcount
