"""Automatische controles na elke sync.

1. hash     — opgeslagen bronbestanden opnieuw hashen (SHA-512) en vergelijken met het manifest.
2. reparse  — opgeslagen bronbestand opnieuw parsen; tekst moet gelijk zijn aan de database.
3. wetten   — steekproef: artikeltekst vergelijken met wetten.overheid.nl.

Over (3): wetten.overheid.nl staat achter een bot-challenge (Anubis). Deze app
omzeilt die NIET. We sturen een herkenbare User-Agent, respecteren robots.txt en
een crawl-delay, en als de challenge verschijnt wordt de controle als
'geblokkeerd' vastgelegd (geen 'ok'!). De statuspagina toont dan per artikel een
link om zelf naast elkaar te vergelijken. Wil je de automatische vergelijking
laten werken, vraag KOOP dan om je User-Agent/IP toe te staan.
"""
from __future__ import annotations

import hashlib
import logging
import sqlite3
from datetime import date
from urllib import robotparser

from lxml import html as lhtml

from . import alerts, db, sync
from .bwb import http, parser
from .config import WETTEN_URL, now_iso, settings, today

log = logging.getLogger("verify")

CHALLENGE_MARKERS = ("anubis_challenge", "/.within.website/", "Even geduld - Wettenbank")


def _record(conn, run_id, kind, row, result, detail="", path=None, url=None):
    conn.execute(
        "INSERT INTO checks (created, run_id, kind, bwb_id, label, path, result, detail, url)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (now_iso(), run_id, kind, row["bwb_id"] if row else None, row["label"] if row else None,
         path, result, detail[:2000], url))


def _sample_toestanden(conn, n: int):
    return conn.execute(
        "SELECT * FROM toestanden WHERE status='ok' AND deleted=0 AND actueel=1"
        " ORDER BY random() LIMIT ?", (n,)).fetchall()


def check_integrity(conn: sqlite3.Connection, run_id=None, n: int = 20) -> dict:
    res = {"ok": 0, "afwijking": 0, "fout": 0}
    for row in _sample_toestanden(conn, n):
        data = sync.read_raw(row["bwb_id"], row["label"])
        if data is None:
            _record(conn, run_id, "hash", row, "fout", "Bronbestand ontbreekt lokaal")
            res["fout"] += 1
            continue
        actual = hashlib.sha512(data).hexdigest()
        expected = row["hash_lokaal"] or row["hashcode"]
        if actual != expected:
            _record(conn, run_id, "hash", row, "afwijking", "Opgeslagen bronbestand is gewijzigd of beschadigd")
            res["afwijking"] += 1
            continue
        _record(conn, run_id, "hash", row, "ok",
                "" if row["integriteit"] != "identiteit" else
                "KOOP-hash hoort bij een ander bestand; identiteit en tekst gecontroleerd")
        # reparse: database moet exact overeenkomen met het bronbestand
        parsed = parser.parse_toestand(data)
        stored = {r["path"]: r["plain"] for r in conn.execute(
            "SELECT n.path, t.plain FROM nodes n JOIN texts t ON t.id=n.text_id WHERE n.toestand_id=?",
            (row["id"],))}
        fresh = {nd.path: nd.plain for nd in parsed.nodes if nd.kind in {"unit", "container"}}
        if stored != fresh:
            diff = sorted(set(stored) ^ set(fresh)) or [p for p in fresh if stored.get(p) != fresh[p]]
            _record(conn, run_id, "reparse", row, "afwijking", f"Verschil in: {', '.join(diff[:5])}")
            res["afwijking"] += 1
        else:
            _record(conn, run_id, "reparse", row, "ok")
            res["ok"] += 1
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
    return el.text_content()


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


def sample_units(conn, n: int):
    """Helft recent gewijzigde artikelen (grootste risico), helft willekeurig; alleen geldende versies."""
    t = today().isoformat()
    base = ("SELECT n.*, n.label AS node_label, t.plain, s.bwb_id, s.label AS t_label FROM nodes n JOIN texts t ON t.id=n.text_id"
            " JOIN toestanden s ON s.id=n.toestand_id"
            " WHERE n.kind='unit' AND n.type='artikel' AND s.actueel=1 AND s.deleted=0 AND s.status='ok'"
            " AND s.geldig_van<=? AND s.geldig_tot>=?")
    recent = conn.execute(base + " AND n.inwerking >= date(?, '-60 day') ORDER BY random() LIMIT ?",
                          (t, t, t, (n + 1) // 2)).fetchall()
    seen = {r["id"] for r in recent}
    rest = [r for r in conn.execute(base + " ORDER BY random() LIMIT ?", (t, t, n * 2)).fetchall()
            if r["id"] not in seen]
    out = []
    for r in (recent + rest)[:n]:
        d = dict(r)
        d["label"] = d.pop("t_label")  # toestandlabel, bv. 2026-07-01_1
        out.append(d)
    return out


def check_wetten(conn: sqlite3.Connection, run_id=None, n: int | None = None) -> dict:
    n = settings.sample_size if n is None else n
    res = {"ok": 0, "afwijking": 0, "geblokkeerd": 0, "fout": 0, "overgeslagen": 0}
    if not settings.sample_enabled or n <= 0:
        return res
    units = sample_units(conn, n)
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
        except http.FetchError as e:
            _record(conn, run_id, "wetten", u, "fout", str(e), u["path"], url)
            res["fout"] += 1
            continue
        if is_challenge(r.text):
            _record(conn, run_id, "wetten", u, "geblokkeerd",
                    "wetten.overheid.nl toont een bot-challenge; niet omzeild. Vergelijk handmatig via de link.",
                    u["path"], url)
            res["geblokkeerd"] += 1
            # verdere verzoeken hebben geen zin en belasten de site
            for rest in units[i + 1:]:
                _record(conn, run_id, "wetten", rest, "geblokkeerd", "Overgeslagen na challenge",
                        rest["path"], page_url(rest["bwb_id"], rest["label"], rest["path"]))
                res["geblokkeerd"] += 1
            break
        site = extract_article_text(r.text, parser.path_to_anchor(u["path"]))
        if site is None:
            _record(conn, run_id, "wetten", u, "fout", "Artikel niet gevonden op de pagina", u["path"], url)
            res["fout"] += 1
            continue
        same, detail = compare_variants(site_variants(u), site)
        _record(conn, run_id, "wetten", u, "ok" if same else "afwijking", detail, u["path"], url)
        res["ok" if same else "afwijking"] += 1
    conn.commit()
    return res


def run_all(conn: sqlite3.Connection | None = None, run_id=None) -> dict:
    own = conn is None
    conn = conn or db.connect()
    db.init(conn)
    integ = check_integrity(conn, run_id)
    wet = check_wetten(conn, run_id)
    problems = []
    if integ["afwijking"] or integ["fout"]:
        problems.append(f"Integriteit: {integ['afwijking']} afwijking(en), {integ['fout']} fout(en)")
    recent = conn.execute("SELECT count(*) FROM checks WHERE kind='wetten' AND result='afwijking'"
                          " AND created >= datetime('now', '-7 day')").fetchone()[0]
    if wet["afwijking"] and recent >= settings.afwijking_drempel:
        problems.append(f"wetten.overheid.nl: {recent} afwijking(en) in 7 dagen")
    if problems:
        alerts.send("Controle vond afwijkingen", "\n".join(problems) + "\nZie /#/status voor details.")
    elif wet["geblokkeerd"] and not db.kv_get(conn, "wetten_blocked_alerted"):
        alerts.send("Steekproef wetten.overheid.nl niet uitvoerbaar",
                    "De site toont een bot-challenge aan deze server. De controle wordt niet omzeild; "
                    "vergelijk handmatig via /#/status of vraag KOOP om toegang.", level="warning")
        db.kv_set(conn, "wetten_blocked_alerted", True)
    elif wet["ok"]:
        db.kv_set(conn, "wetten_blocked_alerted", False)
    conn.commit()
    if own:
        conn.close()
    return {"integriteit": integ, "wetten": wet}

