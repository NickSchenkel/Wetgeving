import json

from app import themas
from tests.test_api import client  # noqa: F401  (fixture)


def test_themabestand_is_geldig():
    data = themas.load()
    assert themas.validate(data) == []
    ids = [t["id"] for t in data["themas"]]
    assert {"rijden-onder-invloed", "voertuigcontrole", "overlast", "fouilleren"} <= set(ids)
    assert len(ids) >= 10


def test_validatie_vangt_fouten():
    bad = {"secties": ["A", "B"], "themas": [
        {"id": "x", "titel": "X", "samenvatting": "s", "onderdelen": [
            {"sectie": "B", "artikelen": [{"wet": "BWBR0001854", "nr": "1", "toelichting": "t"}]},
            {"sectie": "A", "artikelen": [{"wet": "BWBR9999999", "nr": 5, "toelichting": ""}]}]},
        {"id": "x", "titel": "", "samenvatting": "s", "onderdelen": []}]}
    errs = " | ".join(themas.validate(bad))
    for part in ("dubbel id", "vaste volgorde", "geen wetboek", "moet tekst zijn", "zonder toelichting", "'titel' ontbreekt"):
        assert part in errs


def test_thema_met_wettekst(client, tmp_path, monkeypatch):  # noqa: F811
    f = tmp_path / "themas.json"
    f.write_text(json.dumps({"secties": ["Wat is strafbaar"], "themas": [
        {"id": "proef", "titel": "Proef", "samenvatting": "Test", "onderdelen": [
            {"sectie": "Wat is strafbaar", "artikelen": [
                {"wet": "BWBR0001854", "nr": "1", "toelichting": "Eigen uitleg"},
                {"wet": "BWBR0001854", "nr": "999", "toelichting": "Bestaat niet"},
                {"wet": "BWBR0001903", "nr": "27", "toelichting": "Niet opgehaald"}]}]}]}))
    monkeypatch.setattr(themas, "FILE", f)
    lijst = client.get("/api/themas").json()
    assert lijst[0]["id"] == "proef" and lijst[0]["artikelen"] == 3
    assert [w["afkorting"] for w in lijst[0]["wetten"]] == ["Sr", "Sv"]
    assert len(lijst[0]["problemen"]) == 2
    t = client.get("/api/thema/proef").json()
    a1, a999, sv = t["onderdelen"][0]["artikelen"]
    assert a1["gevonden"] and a1["html"] and a1["versie"] == "2026-07-01_1"
    assert a1["wetten_url"].startswith("https://wetten.overheid.nl/")
    assert a1["toelichting"] == "Eigen uitleg"
    assert not a999["gevonden"] and not sv["gevonden"]
    assert t["toekomstig"]["BWBR0001854"]["geldig_van"] == "2027-01-01"
    assert client.get("/api/thema/bestaat-niet").status_code == 404


def test_statische_export_bevat_themas(client, conn, tmp_path):  # noqa: F811
    import gzip
    from app import static_build
    out = tmp_path / "site"
    static_build.build(out, conn=conn)
    overzicht = json.loads((out / "data" / "themas.json").read_text())
    assert {t["id"] for t in overzicht} == {t["id"] for t in themas.load()["themas"]}
    t = json.loads(gzip.decompress((out / "data" / "t" / "fouilleren.json.gz").read_bytes()))
    assert t["onderdelen"] and (out / "static" / "themas.json").exists()
    html = (out / "index.html").read_text()
    assert 'static/app.js?v=' in html and 'static/styles.css?v=' in html and 'static/config.js?v=' in html
