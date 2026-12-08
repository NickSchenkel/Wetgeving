import pytest
from fastapi.testclient import TestClient

from app import sync, verify
from tests.conftest import BWB


@pytest.fixture
def client(fake, conn, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "run_scheduler", False)
    sync.run("full", conn=conn)
    verify.run_all(conn)
    from app.api import app
    with TestClient(app) as c:
        yield c


def test_geldende_versie_met_bron_en_labels(client):
    r = client.get(f"/api/regeling/{BWB}").json()
    v = r["versie"]
    assert v["label"] == "2026-07-01_1" and v["staat"] == "geldend"
    assert v["geldig_van"] == "2026-07-01" and v["geldig_tot"] == "2026-12-31"
    assert "Staatsblad" in r["disclaimer"]
    nodes = {n["path"]: n for n in r["nodes"]}
    a1 = nodes["/BoekEerste/TiteldeelI/Artikel1"]
    assert a1["wetten_url"].startswith("https://wetten.overheid.nl/jci1.3:c:BWBR0001854&boek=Eerste")
    assert a1["nr"] == "1"
    assert nodes["/BoekEerste/TiteldeelII/Artikel11"]["status"] == "vervallen"
    # toekomstige versie per 2027-01-01: art. 4 wijzigt, art. 4a is nieuw
    assert r["toekomstige_versie"]["geldig_van"] == "2027-01-01"
    assert nodes["/BoekEerste/TiteldeelI/Artikel4"]["toekomst"] == "gewijzigd"
    assert a1["toekomst"] is None
    assert [n["path"] for n in r["toekomstig_nieuw"]] == ["/BoekEerste/TiteldeelI/Artikel4a"]


def test_peildatum_en_toekomstige_versie(client):
    old = client.get(f"/api/regeling/{BWB}?datum=2025-12-01").json()
    assert old["versie"]["label"] == "2025-07-01_0" and old["versie"]["staat"] == "historisch"
    fut = client.get(f"/api/regeling/{BWB}?datum=2027-02-01").json()
    assert fut["versie"]["staat"] == "toekomstig"
    assert client.get(f"/api/regeling/{BWB}?label=2026-08-01_0").status_code == 410


def test_alle_versies_met_datums(client):
    vs = client.get(f"/api/regeling/{BWB}/versies").json()
    by = {v["label"]: v for v in vs}
    assert by["2026-07-01_0"]["herzien"] is True
    assert by["2026-08-01_0"]["deleted"] == 1
    assert {v["staat"] for v in vs} >= {"historisch", "geldend", "toekomstig"}


def test_historie_per_artikel(client):
    h = client.get(f"/api/regeling/{BWB}/historie", params={"pad": "/BoekEerste/TiteldeelII/Artikel11"}).json()
    ps = h["perioden"]
    assert ps[0]["geldig_van"] == "2025-07-01" and "Oude tekst" in ps[0]["plain"]
    assert ps[1]["status"] == "vervallen" and ps[1]["geldig_van"] == "2026-07-01"
    nieuw = client.get(f"/api/regeling/{BWB}/historie", params={"pad": "/BoekEerste/TiteldeelI/Artikel4a"}).json()
    assert len(nieuw["perioden"]) == 1 and nieuw["perioden"][0]["staat"] == "toekomstig"


def test_zoeken(client):
    r = client.get("/api/zoek", params={"q": "voorafgegane strafbepaling"}).json()
    assert r["resultaten"][0]["path"] == "/BoekEerste/TiteldeelI/Artikel1"
    assert "[[" in r["resultaten"][0]["fragment"]
    assert r["regelingen"] == []
    # vervallen artikelen standaard niet, wel op verzoek
    assert not client.get("/api/zoek", params={"q": "Vervallen"}).json()["resultaten"]
    assert client.get("/api/zoek", params={"q": "Vervallen", "vervallen": True}).json()["resultaten"]
    # peildatum: oude tekst van artikel 11 alleen in 2025
    assert client.get("/api/zoek", params={"q": "\"Oude tekst\"", "datum": "2025-12-01"}).json()["resultaten"]
    assert not client.get("/api/zoek", params={"q": "\"Oude tekst\""}).json()["resultaten"]
    # injectie in FTS-syntaxis faalt niet
    assert client.get("/api/zoek", params={"q": 'NEAR( " OR * )'}).status_code == 200
    assert client.get("/api/zoek", params={"q": "Strafrecht"}).json()["regelingen"][0]["bwb_id"] == BWB


def test_status_en_health(client):
    s = client.get("/api/status").json()
    assert s["laatste_geslaagde_sync"]["status"] == "ok"
    assert s["aantallen"]["versies"] == 4
    assert client.get("/api/health").status_code == 200
    assert client.get(f"/api/regeling/{BWB}/xml", params={"label": "2026-07-01_1"}).text.startswith("<?xml")


def test_health_meldt_mislukte_sync(client, fake):
    fake.sru_down = True
    sync.run("delta")
    h = client.get("/api/health")
    assert h.status_code == 503 and "mislukt" in h.json()["problemen"][0]


def test_resolve_jci(client):
    r = client.get("/api/resolve", params={"jci": "jci1.3:c:BWBR0001854&boek=Eerste&titeldeel=I&artikel=4"}).json()
    assert r["pad"] == "/BoekEerste/TiteldeelI/Artikel4"


def test_frontend(client):
    assert "Wetgeving" in client.get("/").text


def test_wetboeken_politie_eerst(client, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "scope", "all")
    ws = client.get("/api/regelingen").json()
    assert [w["afkorting"] for w in ws[:4]] == ["Sr", "Sv", "WVW 1994", "RVV 1990"]
    sr = ws[0]
    assert sr["aanwezig"] and sr["artikelen"] == 2 and sr["volgende_wijziging"] == "2027-01-01"
    sv = ws[1]
    assert not sv["aanwezig"] and sv["naam"] == "Wetboek van Strafvordering"


def test_niet_indexeerbaar(client):
    assert client.get("/").headers["x-robots-tag"] == "noindex, nofollow"
    assert "Disallow: /" in client.get("/robots.txt").text
