"""Hashcontroles: lokale bestanden, teksten in SQLite, en KOOP (manifest-ETag en herdownload)."""
import gzip

from app import sync, verify
from tests.conftest import BWB


def checks(conn, kind, result=None):
    sql = "SELECT * FROM checks WHERE kind=?" + (" AND result=?" if result else "")
    return [dict(r) for r in conn.execute(sql, (kind, result) if result else (kind,))]


def test_alle_bronbestanden_worden_gehasht_ook_historische(fake, conn):
    sync.run("full", conn=conn)
    res = verify.check_hashes(conn)
    assert res["ok"] == 4 and res["afwijking"] == 0 and res["fout"] == 0
    assert len(checks(conn, "hash")) == 1  # één samenvattende regel, niet één per versie
    # Historische versie (niet in de oude steekproef van actuele versies) lokaal beschadigen
    path = sync._raw_path(BWB, "2026-07-01_0")
    path.write_bytes(gzip.compress(gzip.decompress(path.read_bytes()).replace(b"Geen feit", b"Geen  feit")))
    res = verify.check_hashes(conn)
    assert res["ok"] == 3 and res["afwijking"] == 1
    assert [c["label"] for c in checks(conn, "hash", "afwijking")] == ["2026-07-01_0"]


def test_ontbrekend_bronbestand_is_fout(fake, conn):
    sync.run("full", conn=conn)
    sync._raw_path(BWB, "2025-07-01_0").unlink()
    res = verify.check_hashes(conn)
    assert res["fout"] == 1
    assert fake.alerts == []
    verify.run_all(conn)
    assert fake.alerts[-1][1] == "Controle vond afwijkingen"


def test_gewijzigde_xml_in_database_wordt_gevonden(fake, conn):
    sync.run("full", conn=conn)
    assert verify.check_texts(conn)["afwijking"] == 0
    conn.execute("UPDATE texts SET xml=replace(xml, 'Geen feit', 'Geen enkel feit') WHERE xml LIKE '%Geen feit%'")
    conn.commit()
    res = verify.check_texts(conn)
    assert res["afwijking"] >= 1 and res["ok"] >= 1
    bad = checks(conn, "texts", "afwijking")
    assert bad and all(c["bwb_id"] == BWB and c["path"] for c in bad)


def test_herparse_vergelijkt_ook_html(fake, conn):
    sync.run("full", conn=conn)
    assert verify.check_reparse(conn, n=50) == {"ok": 4, "afwijking": 0, "fout": 0}
    conn.execute("UPDATE texts SET html=replace(html, 'Geen feit', 'Geen enkel feit')")
    conn.commit()
    assert verify.check_reparse(conn, n=50)["afwijking"] == 4


def test_ongewijzigd_manifest_geeft_304_en_wordt_overgeslagen(fake, conn):
    sync.run("full", conn=conn)
    assert conn.execute("SELECT manifest_etag FROM regelingen").fetchone()[0]
    fake.modified_since = []  # SRU meldt niets
    before = len(fake.requests)
    res = sync.run("delta", conn=conn)
    assert res["status"] == "ok" and res["regelingen"] == 1 and res["nieuw"] == res["bijgewerkt"] == 0
    assert fake.not_modified == 1
    new = fake.requests[before:]
    assert sum("manifest.xml" in u for u in new) == 1 and not any("/xml/" in u for u in new)


def test_wijziging_die_sru_niet_meldt_wordt_dezelfde_dag_opgepikt(fake, conn):
    sync.run("full", conn=conn)
    fake.modified_since = []
    fake.files["2027-01-01_0"] = fake.files["2027-01-01_0"].replace(b"Nieuw artikel per 2027.",
                                                                   b"Nieuw artikel per 2027 (stil gewijzigd).")
    res = sync.run("delta", conn=conn)
    assert res["bijgewerkt"] == 1 and fake.not_modified == 0
    assert sync.run("delta", conn=conn)["bijgewerkt"] == 0 and fake.not_modified == 1


def test_mislukte_download_wordt_niet_verborgen_door_304(fake, conn):
    sync.run("full", conn=conn)
    fake.modified_since = []
    fake.files["2026-07-01_1"] = fake.files["2026-07-01_1"] + b"\n"
    fake.tamper.add("2026-07-01_1")
    assert sync.run("delta", conn=conn)["status"] == "partial"
    assert conn.execute("SELECT manifest_etag FROM regelingen").fetchone()[0] is None
    # Manifest is nu ongewijzigd, maar de versie staat nog open: geen 304-afkorting
    fake.tamper.clear()
    res = sync.run("delta", conn=conn)
    assert res["status"] == "ok" and res["bijgewerkt"] == 1 and fake.not_modified == 0


def test_volledige_sync_gebruikt_geen_etag(fake, conn):
    sync.run("full", conn=conn)
    sync.run("full", conn=conn)
    assert fake.not_modified == 0


def test_herdownload_gelijk_aan_lokale_kopie(fake, conn):
    sync.run("full", conn=conn)
    res = verify.check_upstream(conn)
    assert res == {"ok": 2, "afwijking": 0, "fout": 0}


def test_herdownload_vindt_wijziging_bij_gelijk_manifest(fake, conn):
    sync.run("full", conn=conn)
    fake.silent_edit.update(fake.files)  # KOOP levert andere bestanden; manifest (hash) ongewijzigd
    res = verify.run_all(conn)
    assert res["upstream"]["afwijking"] == 2 and res["integriteit"]["afwijking"] == 0
    assert fake.alerts[-1][1] == "Controle vond afwijkingen" and "KOOP" in fake.alerts[-1][2]
    # Niet overschreven: lokale tekst is nog de oorspronkelijke, en de ETag is gewist
    assert conn.execute("SELECT count(*) FROM texts WHERE plain LIKE '%Geen enkel feit%'").fetchone()[0] == 0
    assert conn.execute("SELECT manifest_etag FROM regelingen").fetchone()[0] is None


def test_herdownload_kiest_eerst_versies_zonder_bruikbare_koop_hash(fake, conn):
    fake.stale_manifest.add("2025-07-01_0")
    sync.run("full", conn=conn)
    for _ in range(5):
        assert "2025-07-01_0" in [r["label"] for r in verify._sample_upstream(conn, 2)]
    assert verify.check_upstream(conn)["afwijking"] == 0


def test_herdownload_uit_te_zetten(fake, conn, monkeypatch):
    from app.config import settings
    sync.run("full", conn=conn)
    monkeypatch.setattr(settings, "redownload_sample", 0)
    before = len(fake.requests)
    assert verify.check_upstream(conn) == {"ok": 0, "afwijking": 0, "fout": 0}
    assert len(fake.requests) == before


def test_na_parserwijziging_worden_opgeslagen_versies_opnieuw_ingelezen(fake, conn):
    """Een verbeterde parser mag geen 'afwijkingen' opleveren in eerder opgeslagen versies."""
    sync.run("full", conn=conn)
    # Zo ziet de database eruit na een parserwijziging: oude weergave, oude vingerafdruk
    conn.execute("UPDATE texts SET html=replace(html, 'Geen feit', 'Geen enkel feit')")
    conn.execute("UPDATE kv SET v='\"oud\"' WHERE k='parser_versie'")
    conn.commit()
    assert verify.check_reparse(conn, n=50)["afwijking"] == 4
    from app import api
    assert any("Integriteitscontrole" in w["text"] for w in api.api_status()["waarschuwingen"])
    before = len(fake.requests)
    assert sync.run("delta", conn=conn)["status"] == "ok"
    assert verify.check_reparse(conn, n=50) == {"ok": 4, "afwijking": 0, "fout": 0}
    assert not any("/xml/" in u for u in fake.requests[before:])  # uit de lokale bronbestanden, geen download
    assert not any("Integriteitscontrole" in w["text"] for w in api.api_status()["waarschuwingen"])
    assert checks(conn, "reparse", "hersteld")
    # Ongewijzigde parser: geen tweede keer
    assert sync.reparse_stored(conn) is None


def test_bestaande_tekst_krijgt_weergave_van_huidige_parser(conn):
    from app import db
    a = db.upsert_text(conn, "oude tekst", "<p>oud</p>", "<al>x</al>")
    b = db.upsert_text(conn, "nieuwe tekst", "<p>nieuw</p>", "<al>x</al>")
    assert a == b
    assert tuple(conn.execute("SELECT plain, html FROM texts WHERE id=?", (a,)).fetchone()) == ("nieuwe tekst", "<p>nieuw</p>")
    hits = [r[0] for r in conn.execute("SELECT rowid FROM texts_fts WHERE texts_fts MATCH 'nieuwe'")]
    assert hits == [a] and not list(conn.execute("SELECT rowid FROM texts_fts WHERE texts_fts MATCH 'oude'"))
