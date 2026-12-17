from app import sync, verify
from tests.conftest import BWB


def rows(conn, sql, *a):
    return [dict(r) for r in conn.execute(sql, a)]


def test_volledige_sync_alle_versies(fake, conn):
    res = sync.run("full", conn=conn)
    assert res["status"] == "ok", res
    assert res["nieuw"] == 4
    t = {r["label"]: r for r in rows(conn, "SELECT * FROM toestanden WHERE bwb_id=?", BWB)}
    assert set(t) == {"2025-07-01_0", "2026-07-01_0", "2026-07-01_1", "2027-01-01_0", "2026-08-01_0"}
    assert t["2026-08-01_0"]["deleted"] == 1
    # Herziene publicatie vervangt de eerdere voor dezelfde geldigheidsperiode
    assert t["2026-07-01_1"]["actueel"] == 1 and t["2026-07-01_0"]["actueel"] == 0
    assert t["2027-01-01_0"]["actueel"] == 1 and t["2025-07-01_0"]["actueel"] == 1
    reg = rows(conn, "SELECT * FROM regelingen")[0]
    assert reg["citeertitel"] == "Wetboek van Strafrecht" and reg["soort"] == "wet"
    # Ongewijzigde artikelen delen één tekstregel over versies heen
    n_art1 = conn.execute(
        "SELECT count(DISTINCT text_id) FROM nodes WHERE path='/BoekEerste/TiteldeelI/Artikel1'").fetchone()[0]
    assert n_art1 == 2  # actuele tekst + de afwijkende eerdere publicatie


def test_sru_vereist_accept_header_en_delta_zonder_wijzigingen(fake, conn):
    sync.run("full", conn=conn)
    before = len(fake.requests)
    res = sync.run("delta", conn=conn)
    assert res["status"] == "ok" and res["nieuw"] == 0 and res["bijgewerkt"] == 0
    # Alleen SRU + manifest; geen nieuwe downloads
    assert not any("/xml/" in u for u in fake.requests[before:])


def test_gewijzigde_hash_wordt_opnieuw_geladen(fake, conn):
    sync.run("full", conn=conn)
    fake.files["2027-01-01_0"] = fake.files["2027-01-01_0"].replace(b"Nieuw artikel per 2027.",
                                                                   b"Nieuw artikel per 2027 (gerectificeerd).")
    res = sync.run("delta", conn=conn)
    assert res["bijgewerkt"] == 1
    txt = conn.execute(
        "SELECT t.plain FROM nodes n JOIN texts t ON t.id=n.text_id JOIN toestanden s ON s.id=n.toestand_id"
        " WHERE s.label='2027-01-01_0' AND n.path LIKE '%Artikel4a'").fetchone()[0]
    assert "gerectificeerd" in txt


def test_corrupte_download_behoudt_oude_tekst_en_waarschuwt(fake, conn):
    sync.run("full", conn=conn)
    fake.files["2026-07-01_1"] = fake.files["2026-07-01_1"] + b"\n"  # nieuwe hash in manifest
    fake.tamper.add("2026-07-01_1")                                  # maar download klopt niet
    res = sync.run("delta", conn=conn)
    assert res["status"] == "partial" and res["fouten"] == 1
    row = rows(conn, "SELECT * FROM toestanden WHERE label='2026-07-01_1'")[0]
    assert row["status"] == "ok" and "SHA-512" in row["error"]
    plain = conn.execute(
        "SELECT t.plain FROM nodes n JOIN texts t ON t.id=n.text_id WHERE n.toestand_id=? AND n.path LIKE '%Artikel1'",
        (row["id"],)).fetchone()[0]
    assert "Geen feit is strafbaar" in plain
    assert fake.alerts and fake.alerts[-1][1].startswith("Synchronisatie deels mislukt")


def test_sru_onbereikbaar_run_mislukt_met_waarschuwing(fake, conn):
    sync.run("full", conn=conn)
    fake.sru_down = True
    res = sync.run("delta", conn=conn)
    assert res["status"] == "failed"
    assert fake.alerts[-1][1] == "Synchronisatie mislukt"


def test_ingetrokken_door_koop(fake, conn):
    sync.run("full", conn=conn)
    fake.deleted_extra.add("2025-07-01_0")
    res = sync.run("delta", conn=conn)
    assert res["ingetrokken"] == 1
    assert conn.execute("SELECT count(*) FROM nodes n JOIN toestanden s ON s.id=n.toestand_id"
                        " WHERE s.label='2025-07-01_0'").fetchone()[0] == 0


def test_steekproef_wetten_ok(fake, conn):
    sync.run("full", conn=conn)
    res = verify.run_all(conn)
    assert res["integriteit"]["afwijking"] == 0 and res["integriteit"]["ok"] >= 1
    assert res["wetten"] == {"ok": 3, "afwijking": 0, "pending": 0, "fout": 0, "overgeslagen": 0}
    ua = [u for u in fake.requests if "wetten.overheid.nl/BWBR" in u]
    assert all("/2026-07-01/1/" in u for u in ua)


def test_steekproef_challenge_wordt_niet_omzeild(fake, conn):
    sync.run("full", conn=conn)
    fake.challenge = True
    res = verify.run_all(conn)
    assert res["wetten"]["ok"] == 0 and res["wetten"]["pending"] == 3
    # Na de eerste challenge geen verdere verzoeken
    assert len([u for u in fake.requests if "wetten.overheid.nl/BWBR" in u]) == 1
    assert fake.alerts[-1][0] == "warning"


def test_steekproef_403_is_pending_en_geen_fout(fake, conn):
    sync.run("full", conn=conn)
    fake.forbidden = True
    res = verify.run_all(conn)
    assert res["wetten"]["fout"] == 0 and res["wetten"]["pending"] == 3
    assert len([u for u in fake.requests if "wetten.overheid.nl/BWBR" in u]) == 1
    rows = conn.execute("SELECT result, detail FROM checks WHERE kind='wetten' ORDER BY id").fetchall()
    assert {r["result"] for r in rows} == {"pending"} and "HTTP 403" in rows[0]["detail"]


def test_oude_weigeringen_worden_pending(fake, conn):
    from app import db
    conn.execute("INSERT INTO checks (created, kind, result, detail) VALUES"
                 " ('2026-12-09', 'wetten', 'fout', 'HTTP 403 voor https://wetten.overheid.nl/x'),"
                 " ('2026-12-09', 'wetten', 'fout', 'Artikel niet gevonden op de pagina'),"
                 " ('2026-12-09', 'wetten', 'geblokkeerd', 'challenge')")
    db.init(conn)
    assert [r[0] for r in conn.execute("SELECT result FROM checks ORDER BY id")] == ["pending", "fout", "pending"]


def test_steekproef_detecteert_afwijking(fake, conn):
    sync.run("full", conn=conn)
    conn.execute("UPDATE texts SET plain=replace(plain, 'Geen feit', 'Geen enkel feit')")
    conn.commit()
    res = verify.check_wetten(conn)
    assert res["afwijking"] == 1
    detail = conn.execute("SELECT detail FROM checks WHERE result='afwijking'").fetchone()[0]
    assert "Eerste verschil" in detail
    integ = verify.check_integrity(conn)
    assert integ["afwijking"] >= 1  # reparse merkt de gewijzigde database op


def test_koop_manifest_beschrijft_ander_bestand_wordt_met_identiteitscontrole_geladen(fake, conn):
    # Echt KOOP-patroon (Grondwet 2017-11-17_0): manifest 36.640 bytes, bestand 470.902 bytes
    fake.stale_manifest.add("2025-07-01_0")
    res = sync.run("full", conn=conn)
    assert res["status"] == "ok", res
    row = rows(conn, "SELECT * FROM toestanden WHERE label='2025-07-01_0'")[0]
    assert row["status"] == "ok" and row["integriteit"] == "identiteit"
    assert rows(conn, "SELECT integriteit FROM toestanden WHERE label='2026-07-01_1'")[0]["integriteit"] == "sha512"
    integ = verify.check_integrity(conn, n=50)
    assert integ["afwijking"] == 0


def test_verkeerd_bestand_wordt_ook_zonder_hash_geweigerd(fake, conn):
    fake.stale_manifest.add("2025-07-01_0")
    fake.files["2025-07-01_0"] = fake.files["2027-01-01_0"]  # server levert een andere versie
    res = sync.run("full", conn=conn)
    assert res["status"] == "partial"
    row = rows(conn, "SELECT * FROM toestanden WHERE label='2025-07-01_0'")[0]
    assert row["status"] == "error" and "IdentityError" in row["error"]


def test_steekproef_negeert_meldingen_en_punt_na_nummer():
    from app.verify import compare_variants, extract_article_text, site_variants
    html = """<div class="artikel" id="TiteldeelI_Artikel1a"><div class="article__header--law artikel">
      <h4>Artikel 1a </h4><p>[Wijziging(en) zonder datum inwerkingtreding aanwezig. Zie het
      <a href="#">wijzigingenoverzicht</a>.]</p></div><p class="al">Economische delicten zijn eveneens:</p></div>"""
    site = extract_article_text(html, "TiteldeelI_Artikel1a")
    unit = {"plain": "Artikel 1a\nEconomische delicten zijn eveneens:", "kop": "Artikel 1a", "nr": "1a",
            "titel": None, "status": "goed", "inwerking": "2020-01-01"}
    assert compare_variants(site_variants(unit), site)[0]
    unit2 = {"plain": "Artikel 5.1.14 (uitreiking van stukken)\n1 Het betekenen", "kop": "Artikel 5.1.14 (uitreiking van stukken)",
             "nr": "5.1.14", "titel": "(uitreiking van stukken)", "status": "goed", "inwerking": "2020-01-01"}
    assert compare_variants(site_variants(unit2), "Artikel 5.1.14. (uitreiking van stukken) 1 Het betekenen")[0]
    assert not compare_variants(site_variants(unit2), "Artikel 5.1.14. (uitreiking van stukken) 1 Het betekend")[0]


def test_redactionele_tekst_tussen_red_haken_is_geen_verschil():
    page = ('<div id="Artikel435b"><p>Artikel 435b</p><ul><li><p class="lid"><span class="lidnr">2 </span>'
            ' [Red: Vervallen.] </p></li></ul></div>')
    site = verify.extract_article_text(page, "Artikel435b")
    assert verify.compare("Artikel 435b 2 Vervallen.", site) == (True, "")


def test_eerder_verschil_wordt_opnieuw_vergeleken_en_hersteld(fake, conn):
    sync.run("full", conn=conn)
    conn.execute("UPDATE texts SET plain=replace(plain, 'Geen feit', 'Geen enkel feit')")
    conn.commit()
    assert verify.check_wetten(conn)["afwijking"] == 1
    conn.execute("UPDATE texts SET plain=replace(plain, 'Geen enkel feit', 'Geen feit')")
    conn.commit()
    res = verify.check_wetten(conn, n=1)
    assert res["afwijking"] == 0
    oud = conn.execute("SELECT result, detail FROM checks WHERE kind='wetten' ORDER BY id").fetchall()
    assert "afwijking" not in [r["result"] for r in oud]
    assert any(r["result"] == "hersteld" and "opnieuw vergeleken" in r["detail"] for r in oud)


def test_nog_niet_in_werking_valt_buiten_steekproef_en_eerder_verschil_is_hersteld(fake, conn):
    sync.run("full", conn=conn)
    t = conn.execute("SELECT label FROM toestanden WHERE actueel=1 AND geldig_van<=date('now') AND geldig_tot>=date('now')"
                     " AND deleted=0").fetchone()[0]
    path = conn.execute("SELECT n.path FROM nodes n JOIN toestanden s ON s.id=n.toestand_id"
                        " WHERE s.label=? AND n.type='artikel' LIMIT 1", (t,)).fetchone()[0]
    conn.execute("UPDATE nodes SET status='nogniet' WHERE path=?", (path,))
    conn.execute("INSERT INTO checks (created, kind, bwb_id, label, path, result, detail) VALUES"
                 " (datetime('now'), 'wetten', ?, ?, ?, 'fout', 'Artikel niet gevonden op de pagina')", (BWB, t, path))
    conn.commit()
    assert path not in [u["path"] for u in verify.sample_units(conn, 50)]
    verify.check_wetten(conn)
    assert conn.execute("SELECT result FROM checks WHERE path=? ORDER BY id LIMIT 1", (path,)).fetchone()[0] == "hersteld"
