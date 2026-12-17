"""Automatische controles na elke sync.

1. hash     — álle opgeslagen bronbestanden opnieuw hashen (SHA-512).
2. texts    — álle teksten in de database: SHA-256 van het XML-fragment opnieuw berekenen.
3. reparse  — steekproef: bronbestand opnieuw parsen; tekst en HTML moeten gelijk zijn aan de database.
4. upstream — steekproef: versie opnieuw bij KOOP downloaden en vergelijken met de lokale kopie.
5. wetten   — steekproef: artikeltekst vergelijken met wetten.overheid.nl.

Over (5): wetten.overheid.nl staat achter een bot-challenge (Anubis). Deze app
omzeilt die NIET. We sturen een herkenbare User-Agent, respecteren robots.txt en
een crawl-delay, en als de site weigert (challenge, HTTP 403/429, geen verbinding) wordt
de controle als 'pending' vastgelegd (geen 'ok' en geen 'fout'). De statuspagina toont dan per artikel een
link om zelf naast elkaar te vergelijken. Wil je de automatische vergelijking
laten werken, vraag KOOP dan om je User-Agent/IP toe te staan.
"""
from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
import time
from datetime import date
from urllib import robotparser

from lxml import html as lhtml

from . import alerts, db, sync
from .bwb import http, parser, repository
from .config import WETTEN_URL, now_iso, settings, today

log = logging.getLogger("verify")

# De site zet redactionele tekst (<redactie> in de XML) tussen "[Red: …]"; de app toont alleen de tekst.
RED = re.compile(r"\[Red:\s*(.*?)\]", re.S)
CHALLENGE_MARKERS = ("anubis_challenge", "/.within.website/", "Even geduld - Wettenbank")


def _record(conn, run_id, kind, row, result, detail="", path=None, url=None):
    conn.execute(
        "INSERT INTO checks (created, run_id, kind, bwb_id, label, path, result, detail, url)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (now_iso(), run_id, kind, row["bwb_id"] if row else None, row["label"] if row else None,
         path, result, detail[:2000], url))


def _ok_toestanden(conn, n: int | None = None):
    """Alle opgeslagen versies (ook historische en eerdere publicaties), of een steekproef van n."""
    sql = "SELECT * FROM toestanden WHERE status='ok' AND deleted=0"
    if n is None:
        return conn.execute(sql + " ORDER BY bwb_id, label").fetchall()
    return conn.execute(sql + " ORDER BY random() LIMIT ?", (n,)).fetchall()


def _nl(seconds: float) -> str:
    return f"{seconds:.1f}".replace(".", ",") + " s"


def check_hashes(conn: sqlite3.Connection, run_id=None) -> dict:
    """SHA-512 van élk opgeslagen bronbestand tegen de hash die bij het opslaan is vastgelegd.
    Afwijkingen worden per versie vastgelegd; het totaal in één regel."""
    res = {"ok": 0, "afwijking": 0, "fout": 0}
    t0 = time.perf_counter()
    for row in _ok_toestanden(conn):
        data = sync.read_raw(row["bwb_id"], row["label"])
        if data is None:
            _record(conn, run_id, "hash", row, "fout", "Bronbestand ontbreekt lokaal")
            res["fout"] += 1
        elif hashlib.sha512(data).hexdigest() != (row["hash_lokaal"] or row["hashcode"]):
            _record(conn, run_id, "hash", row, "afwijking", "Opgeslagen bronbestand is gewijzigd of beschadigd")
            res["afwijking"] += 1
        else:
            res["ok"] += 1
    res["seconden"] = round(time.perf_counter() - t0, 1)
    if res["ok"]:
        _record(conn, run_id, "hash", None, "ok",
                f"{res['ok']} bronbestanden gelijk aan de opgeslagen SHA-512 ({_nl(res['seconden'])})")
    log.info("Hashcontrole: %s", res)
    conn.commit()
    return res


def check_texts(conn: sqlite3.Connection, run_id=None, max_records: int = 50) -> dict:
    """Elke tekst in de database is opgeslagen onder de SHA-256 van zijn XML-fragment.
    Opnieuw berekenen laat zien of er in SQLite zelf iets is gewijzigd of beschadigd."""
    res = {"ok": 0, "afwijking": 0}
    t0 = time.perf_counter()
    bad = []
    for r in conn.execute("SELECT id, hash, xml FROM texts"):
        if hashlib.sha256(r["xml"].encode()).hexdigest() == r["hash"]:
            res["ok"] += 1
        else:
            bad.append(r["id"])
    res["afwijking"] = len(bad)
    for text_id in bad[:max_records]:
        node = conn.execute(
            "SELECT s.bwb_id, s.label, n.path FROM nodes n JOIN toestanden s ON s.id=n.toestand_id"
            " WHERE n.text_id=? ORDER BY s.actueel DESC, s.geldig_van DESC LIMIT 1", (text_id,)).fetchone()
        _record(conn, run_id, "texts", node, "afwijking",
                f"Tekst {text_id} in de database past niet meer bij zijn SHA-256", node["path"] if node else None)
    res["seconden"] = round(time.perf_counter() - t0, 1)
    if res["ok"]:
        _record(conn, run_id, "texts", None, "ok",
                f"{res['ok']} teksten gelijk aan hun SHA-256 ({_nl(res['seconden'])})")
    log.info("Tekstcontrole: %s", res)
    conn.commit()
    return res


def check_reparse(conn: sqlite3.Connection, run_id=None, n: int = 20) -> dict:
    """Steekproef: bronbestand opnieuw parsen; tekst én HTML moeten gelijk zijn aan de database."""
    res = {"ok": 0, "afwijking": 0, "fout": 0}
    for row in _ok_toestanden(conn, n):
        data = sync.read_raw(row["bwb_id"], row["label"])
        if data is None or hashlib.sha512(data).hexdigest() != (row["hash_lokaal"] or row["hashcode"]):
            continue  # al gemeld door check_hashes; herparsen van een beschadigd bestand zegt niets
        try:
            parsed = parser.parse_toestand(data)
        except Exception as e:  # noqa: BLE001
            _record(conn, run_id, "reparse", row, "fout", f"{type(e).__name__}: {e}")
            res["fout"] += 1
            continue
        stored = {r["path"]: (r["plain"], r["html"]) for r in conn.execute(
            "SELECT n.path, t.plain, t.html FROM nodes n JOIN texts t ON t.id=n.text_id WHERE n.toestand_id=?",
            (row["id"],))}
        fresh = {nd.path: (nd.plain, nd.html) for nd in parsed.nodes if nd.kind in {"unit", "container"}}
        if stored != fresh:
            diff = sorted(set(stored) ^ set(fresh)) or [p for p in fresh if stored.get(p) != fresh[p]]
            _record(conn, run_id, "reparse", row, "afwijking", f"Verschil in: {', '.join(diff[:5])}")
            log.warning("Herparse wijkt af: %s %s, verschil in %s", row["bwb_id"], row["label"], ", ".join(diff[:5]))
            res["afwijking"] += 1
        else:
            _record(conn, run_id, "reparse", row, "ok",
                    {"identiteit": "KOOP-hash hoort bij een ander bestand; identiteit en tekst gecontroleerd",
                     "geen-hash": "CVDR levert geen hash; identiteit en tekst gecontroleerd"}.get(row["integriteit"], ""))
            res["ok"] += 1
    conn.commit()
    return res


def check_integrity(conn: sqlite3.Connection, run_id=None, n: int = 20) -> dict:
    """Lokale controles: alle bronbestanden (SHA-512), alle teksten (SHA-256) en een
    herparse-steekproef van n versies."""
    hashes, texts, reparse = check_hashes(conn, run_id), check_texts(conn, run_id), check_reparse(conn, run_id, n)
    return {"ok": hashes["ok"],
            "afwijking": hashes["afwijking"] + texts["afwijking"] + reparse["afwijking"],
            "fout": hashes["fout"] + reparse["fout"],
            "bestanden": hashes, "teksten": texts, "herparse": reparse}


def _sample_upstream(conn, n: int):
    """Helft versies waarvoor KOOP geen bruikbare hash levert (grootste risico), rest willekeurig."""
    base = "SELECT * FROM toestanden WHERE status='ok' AND deleted=0"
    ident = conn.execute(base + " AND integriteit='identiteit' ORDER BY random() LIMIT ?", ((n + 1) // 2,)).fetchall()
    seen = {r["id"] for r in ident}
    rest = [r for r in conn.execute(base + " ORDER BY random() LIMIT ?", (n * 2,)).fetchall() if r["id"] not in seen]
    return (ident + rest)[:n]


def check_upstream(conn: sqlite3.Connection, run_id=None, n: int | None = None) -> dict:
    """Steekproef: al opgeslagen versies opnieuw bij KOOP downloaden en met de lokale kopie
    vergelijken. Vangt een bestand dat bij KOOP wijzigt terwijl het manifest gelijk blijft.
    Een afwijking wordt gemeld en nooit stilzwijgend overschreven."""
    n = settings.redownload_sample if n is None else n
    res = {"ok": 0, "afwijking": 0, "fout": 0}
    if n <= 0:
        return res
    for row in _sample_upstream(conn, n):
        url = row["bron_url"] or repository.manifest_url(row["bwb_id"])
        try:
            data = (http.get(row["bron_url"], accept="application/xml").content if row["bron_url"]
                    else repository.download_toestand(row["bwb_id"], row["label"]))
        except http.FetchError as e:
            _record(conn, run_id, "upstream", row, "fout", str(e), url=url)
            res["fout"] += 1
            continue
        if hashlib.sha512(data).hexdigest() == (row["hash_lokaal"] or row["hashcode"]):
            _record(conn, run_id, "upstream", row, "ok", url=url)
            res["ok"] += 1
            continue
        _record(conn, run_id, "upstream", row, "afwijking",
                f"Bestand bij KOOP ({len(data)} bytes) is anders dan de opgeslagen kopie. Niet overschreven; "
                "de volgende sync leest het manifest opnieuw en laadt de versie als ook de hash daar is gewijzigd.",
                url=url)
        # Manifest de volgende keer onvoorwaardelijk ophalen (geen 304 op de oude ETag)
        conn.execute("UPDATE regelingen SET manifest_etag=NULL WHERE bwb_id=?", (row["bwb_id"],))
        res["afwijking"] += 1
    conn.commit()
    return res


# ------------------------------------------------------- wetten.overheid.nl

def page_url(bwb_id: str, label: str, path: str) -> str:
    datum, volg = label.rsplit("_", 1)
    return f"{WETTEN_URL}/{bwb_id}/{datum}/{volg}{path}"


def is_challenge(text: str) -> bool:
    return any(m in text for m in CHALLENGE_MARKERS)


def extract_article_text(page_html: str, anchor: str) -> str | None:
    doc = lhtml.fromstring(page_html)
    found = doc.xpath(f'//*[@id="{anchor}"]')
    if not found:
        return None
    el = found[0]
    # Knoppen/acties en verborgen hulpteksten horen niet bij de wettekst
    for junk in el.xpath('.//ul[starts-with(@aria-label, "Lijst met mogelijke acties")]'
                         ' | .//*[contains(concat(" ", normalize-space(@class), " "), " visually-hidden ")]'
                         ' | .//script | .//style | .//button'):
        junk.getparent().remove(junk)
    # Meldingen van de site in de artikelkop, bv. "[Wijziging(en) zonder datum inwerkingtreding
    # aanwezig. …]". Geen wettekst. "[Vervallen per …]" blijft: die vergelijken we wel.
    for p in el.xpath('.//*[contains(concat(" ", normalize-space(@class), " "), " article__header--law ")]/p'):
        t = p.text_content().strip()
        if t.startswith("[") and t.endswith("]") and not t.startswith("[Vervallen per"):
            p.getparent().remove(p)
    return RED.sub(r"\1", el.text_content())


def expected_site_text(unit: dict) -> str:
    """Wat wetten.overheid.nl voor dit artikel zou moeten tonen.

    Enige bekende presentatieverschil: bij een vervallen artikel toont de site
    '[Vervallen per DD-MM-JJJJ]' in plaats van de redactionele tekst 'Vervallen'.
    """
    plain = unit["plain"]
    if unit["status"] == "vervallen" and unit["inwerking"]:
        kop = unit["kop"] or ""
        rest = plain[len(kop):].strip() if plain.startswith(kop) else plain
        if rest == "Vervallen":
            d = date.fromisoformat(unit["inwerking"])
            return f"{kop} [Vervallen per {d:%d-%m-%Y}]"
    return plain


def site_variants(unit: dict) -> list[str]:
    """Bekende presentatieverschillen: de site zet een punt na het nummer als de kop een
    titel heeft ("Artikel 5.1.14. (uitreiking van stukken)")."""
    base = expected_site_text(unit)
    out = [base]
    nr, kop = unit.get("nr"), unit.get("kop") or ""
    if nr and unit.get("titel") and kop and base.startswith(kop) and not nr.endswith("."):
        out.append(kop.replace(f"{nr} ", f"{nr}. ", 1) + base[len(kop):])
    return out


def compare_variants(variants: list[str], actual: str) -> tuple[bool, str]:
    last = ""
    for v in variants:
        ok, last = compare(v, actual)
        if ok:
            return True, ""
    return False, last


def compare(expected: str, actual: str) -> tuple[bool, str]:
    a, b = parser.strip_ws(expected), parser.strip_ws(actual)
    if a == b:
        return True, ""
    i = next((k for k, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return False, (f"Eerste verschil op teken {i}: app …{a[max(0, i-40):i+40]}… "
                   f"/ wetten.overheid.nl …{b[max(0, i-40):i+40]}…")


def _robots() -> robotparser.RobotFileParser | None:
    rp = robotparser.RobotFileParser()
    try:
        r = http.get(f"{WETTEN_URL}/robots.txt", retries=1)
    except http.FetchError:
        return None
    rp.parse(r.text.splitlines())
    return rp


_UNITS = ("SELECT n.*, n.label AS node_label, t.plain, s.bwb_id, s.label AS t_label FROM nodes n JOIN texts t ON t.id=n.text_id"
          " JOIN toestanden s ON s.id=n.toestand_id"
          " WHERE n.kind='unit' AND n.type='artikel' AND s.actueel=1 AND s.deleted=0 AND s.status='ok'"
          " AND s.bwb_id NOT LIKE 'CVDR%'"  # lokale regelgeving staat niet op wetten.overheid.nl
          " AND n.status != 'nogniet'"  # nog niet in werking: de site toont dan geen tekst, alleen een melding
          " AND s.geldig_van<=? AND s.geldig_tot>=?")


def _unit(r) -> dict:
    d = dict(r)
    d["label"] = d.pop("t_label")  # toestandlabel, bv. 2026-07-01_1
    return d


def recheck_units(conn) -> list[dict]:
    """Artikelen met een verschil of fout in de afgelopen 7 dagen: die worden elke run opnieuw vergeleken,
    zodat een verschil dat door een betere vergelijking verdwijnt als 'hersteld' wordt gemarkeerd."""
    t = today().isoformat()
    # Nog niet in werking getreden: de site toont geen tekst, dus er valt niets te vergelijken
    conn.execute(
        "UPDATE checks SET result='hersteld', detail=coalesce(detail, '') || ' (hersteld: nog niet in werking,"
        " wetten.overheid.nl toont dan geen tekst)' WHERE kind='wetten' AND result IN ('afwijking', 'fout')"
        " AND EXISTS (SELECT 1 FROM toestanden s JOIN nodes n ON n.toestand_id=s.id WHERE s.bwb_id=checks.bwb_id"
        " AND s.label=checks.label AND n.path=checks.path AND n.status='nogniet')")
    keys = conn.execute("SELECT DISTINCT bwb_id, label, path FROM checks WHERE kind='wetten' AND result IN ('afwijking', 'fout')"
                        " AND created >= datetime('now', '-7 day')").fetchall()
    out = []
    for k in keys:
        r = conn.execute(_UNITS + " AND s.bwb_id=? AND s.label=? AND n.path=?", (t, t, k[0], k[1], k[2])).fetchone()
        if r:
            out.append(_unit(r))
    return out


def sample_units(conn, n: int):
    """Helft recent gewijzigde artikelen (grootste risico), helft willekeurig; alleen geldende versies."""
    t = today().isoformat()
    base = _UNITS
    recent = conn.execute(base + " AND n.inwerking >= date(?, '-60 day') ORDER BY random() LIMIT ?",
                          (t, t, t, (n + 1) // 2)).fetchall()
    seen = {r["id"] for r in recent}
    rest = [r for r in conn.execute(base + " ORDER BY random() LIMIT ?", (t, t, n * 2)).fetchall()
            if r["id"] not in seen]
    out = []
    for r in (recent + rest)[:n]:
        out.append(_unit(r))
    return out


def check_wetten(conn: sqlite3.Connection, run_id=None, n: int | None = None) -> dict:
    n = settings.sample_size if n is None else n
    res = {"ok": 0, "afwijking": 0, "pending": 0, "fout": 0, "overgeslagen": 0}
    if not settings.sample_enabled or n <= 0:
        return res
    again = recheck_units(conn)
    seen = {(u["bwb_id"], u["label"], u["path"]) for u in again}
    units = again + [u for u in sample_units(conn, n) if (u["bwb_id"], u["label"], u["path"]) not in seen]
    rp = _robots()
    ua = settings.full_user_agent
    for i, u in enumerate(units):
        url = page_url(u["bwb_id"], u["label"], u["path"])
        if rp is not None and not rp.can_fetch(ua, url):
            _record(conn, run_id, "wetten", u, "overgeslagen", "robots.txt staat dit niet toe", u["path"], url)
            res["overgeslagen"] += 1
            continue
        if i:
            http.sleep(settings.sample_crawl_delay)
        try:
            r = http.get(url, accept="text/html", retries=1)
            refused = "bot-challenge" if is_challenge(r.text) else None
        except http.FetchError as e:
            refused = f"HTTP {e.status}" if getattr(e, "status", None) else "geen verbinding"
        if refused:
            # De site weigert (bot-controle, 403, 429, netwerk). Dat zegt niets over de tekst: pending,
            # niet omzeild, en geen verdere verzoeken deze run. De volgende run probeert het opnieuw.
            for k, x in enumerate(units[i:]):
                _record(conn, run_id, "wetten", x, "pending",
                        f"wetten.overheid.nl weigerde het verzoek ({refused}); niet omzeild, volgende run opnieuw."
                        if not k else "Niet geprobeerd na weigering", x["path"],
                        page_url(x["bwb_id"], x["label"], x["path"]))
                res["pending"] += 1
            break
        site = extract_article_text(r.text, parser.path_to_anchor(u["path"]))
        if site is None:
            _record(conn, run_id, "wetten", u, "fout", "Artikel niet gevonden op de pagina", u["path"], url)
            res["fout"] += 1
            continue
        same, detail = compare_variants(site_variants(u), site)
        if same:
            conn.execute("UPDATE checks SET result='hersteld', detail=coalesce(detail, '') || ?"
                         " WHERE kind='wetten' AND result IN ('afwijking', 'fout') AND bwb_id=? AND label=? AND path=?",
                         (f" (hersteld: opnieuw vergeleken op {today():%d-%m-%Y}, nu gelijk)", u["bwb_id"], u["label"], u["path"]))
        _record(conn, run_id, "wetten", u, "ok" if same else "afwijking", detail, u["path"], url)
        res["ok" if same else "afwijking"] += 1
    conn.commit()
    return res


def run_all(conn: sqlite3.Connection | None = None, run_id=None) -> dict:
    own = conn is None
    conn = conn or db.connect()
    db.init(conn)
    integ = check_integrity(conn, run_id)
    up = check_upstream(conn, run_id)
    wet = check_wetten(conn, run_id)
    problems = []
    if integ["afwijking"] or integ["fout"]:
        problems.append(f"Integriteit: {integ['afwijking']} afwijking(en), {integ['fout']} fout(en)")
    if up["afwijking"]:
        problems.append(f"KOOP: {up['afwijking']} opnieuw gedownloade versie(s) wijken af van de opgeslagen kopie")
    recent = conn.execute("SELECT count(*) FROM checks WHERE kind='wetten' AND result='afwijking'"
                          " AND created >= datetime('now', '-7 day')").fetchone()[0]
    if wet["afwijking"] and recent >= settings.afwijking_drempel:
        problems.append(f"wetten.overheid.nl: {recent} afwijking(en) in 7 dagen")
    if problems:
        alerts.send("Controle vond afwijkingen", "\n".join(problems) + "\nZie /#/status voor details.")
    elif wet["pending"] and not db.kv_get(conn, "wetten_blocked_alerted"):
        alerts.send("Steekproef wetten.overheid.nl niet uitvoerbaar",
                    "De site weigert verzoeken van deze server (bot-controle of HTTP 403/429). De controle wordt niet omzeild; "
                    "vergelijk handmatig via /#/status of vraag KOOP om toegang.", level="warning")
        db.kv_set(conn, "wetten_blocked_alerted", True)
    elif wet["ok"]:
        db.kv_set(conn, "wetten_blocked_alerted", False)
    conn.commit()
    if own:
        conn.close()
    return {"integriteit": integ, "upstream": up, "wetten": wet}

