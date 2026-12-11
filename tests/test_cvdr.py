"""Lokale regelgeving (CVDR), zoals de APV van Den Haag."""
from pathlib import Path

import httpx
import pytest

from app import sync, verify
from app.bwb import cvdr, http, parser

FX = Path(__file__).parent / "fixtures"
APV = "CVDR11313"
V72 = (FX / "cvdr_apv_denhaag_72.xml").read_bytes()
V71 = (V72.replace(b"CVDR11313_72", b"CVDR11313_71")
          .replace(b"<overheidrg:inwerkingtredingDatum>2026-10-20", b"<overheidrg:inwerkingtredingDatum>2026-10-13")
          .replace(b"zoals een ketting, knuppel, helm of bivakmuts", b"zoals een ketting of knuppel"))


def sru_record(n, van, uit, modified):
    return f"""<record><recordData><gzd xmlns="http://standaarden.overheid.nl/sru"
      xmlns:dcterms="http://purl.org/dc/terms/"><originalData>
      <overheidrg:meta xmlns:overheidrg="http://standaarden.overheid.nl/cvdr/terms/"><owmskern>
      <dcterms:identifier>{APV}_{n}</dcterms:identifier><dcterms:modified>{modified}</dcterms:modified></owmskern>
      <cvdripm><overheidrg:inwerkingtredingDatum>{van}</overheidrg:inwerkingtredingDatum>
      {f'<overheidrg:uitwerkingtredingDatum>{uit}</overheidrg:uitwerkingtredingDatum>' if uit else ''}
      </cvdripm></overheidrg:meta></originalData><enrichedData>
      <publicatieurl_xml>https://repository.officiele-overheidspublicaties.nl/cvdr/{APV}/{n}/xml/{APV}_{n}.xml</publicatieurl_xml>
      </enrichedData></gzd></recordData></record>"""


class Lokaal:
    def __init__(self, fake):
        self.fake = fake
        self.files = {"71": V71, "72": V72}
        self.records = [sru_record(71, "2026-10-13", "2026-10-20", "2026-10-13"),
                        sru_record(72, "2026-10-20", None, "2026-10-20"),
                        sru_record(1, "2009-02-10", "2010-01-01", "2009-08-10").replace(f"{APV}_1<", "CVDR113131_1<")]
        self.calls = []

    def __call__(self, request):
        if request.url.params.get("x-connection") == "cvdr":
            assert request.url.params["query"] == f"dcterms.identifier={APV}_*"
            body = (f'<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/"><numberOfRecords>{len(self.records)}'
                    f"</numberOfRecords><records>{''.join(self.records)}</records></searchRetrieveResponse>")
            return httpx.Response(200, content=body.encode())
        if request.url.path.startswith("/cvdr/"):
            self.calls.append(request.url.path)
            return httpx.Response(200, content=self.files[request.url.path.split("/")[3]])
        return self.fake(request)


@pytest.fixture
def lokaal(fake, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "scope", [APV])
    lk = Lokaal(fake)
    http.set_transport(httpx.MockTransport(lk), no_sleep=True)
    return lk


def test_omzetting_houdt_alle_tekst_en_geeft_paden():
    p = parser.parse_toestand(V72)
    assert (p.bwb_id, p.inwerkingtreding, p.vast_deel) == (APV, "2026-10-20", f"/{APV}/2026-10-20/72")
    paths = {n.path: n for n in p.nodes}
    art = paths["/Hoofdstuk2/Afdeling1/Artikel2:1"]
    assert art.nr == "2:1" and art.titel == "Samenscholing en ongeregeldheden"
    assert "/Hoofdstuk2/Afdeling1/Artikel2:1/Lid2" in paths
    # Lijstnummer uit het attribuut wordt getoond
    assert "a. met ten hoogste drie personen" in paths["/Hoofdstuk2/Afdeling4/Artikel2:9"].plain
    # 'Artikel4:10' zonder <nr>, en een nummer met spaties eromheen
    assert paths["/Hoofdstuk4/Afdeling2/Artikel4:10"].nr == "4:10"
    assert paths["/Hoofdstuk2/Afdeling7/Artikel2:25C"].nr == "2:25C"
    assert "<em" in paths["/Hoofdstuk2/Afdeling4/Artikel2:9"].html  # <cursief>
    # 'Deel' zonder nummer of titel om de hoofdstukken heen: losse regel, geen extra niveau
    assert paths["/Deel"].kind == "unit" and paths["/Deel"].plain == "Deel"


def test_oudere_bestanden_met_deel_en_onbekende_omhulling():
    # Versies uit 2016-2017 gebruiken <deel> voor hoofdstukken; elk element met een kop is structuur
    xml = V72.replace(b"<regeling-tekst><hoofdstuk>", b"<regeling-tekst><deel>", 1).replace(
        b"</artikel></hoofdstuk><hoofdstuk>", b"</artikel></deel><hoofdstuk>", 1)
    xml = xml.replace(b"<sub-paragraaf>", b"<onbekend>").replace(b"</sub-paragraaf>", b"</onbekend>")
    p = parser.parse_toestand(xml)
    paths = {n.path for n in p.nodes}
    assert {n.path: n.kind for n in p.nodes}["/Hoofdstuk3/Afdeling3/Paragraaf3.1"] == "container"
    assert "/Hoofdstuk1/Artikel1:1" in paths and "/Hoofdstuk3/Afdeling3/Paragraaf3.1/Artikel3:10" in paths


def test_sru_versies_en_geldigheid():
    total, exprs = cvdr.parse_sru(("<searchRetrieveResponse xmlns='http://www.loc.gov/zing/srw/'><numberOfRecords>2"
                                   "</numberOfRecords><records>" + sru_record(5, "2017-01-01", "2017-01-01", "2016-12-22")
                                   + sru_record(6, "2017-01-01", "2017-06-08", "2016-12-23")
                                   + "</records></searchRetrieveResponse>").encode(), APV)
    assert [(e.label, e.geldig_tot) for e in exprs] == [("2017-01-01_5", "2017-01-01"), ("2017-01-01_6", "2017-06-07")]
    assert cvdr.version_url(APV, "2017-01-01_6") == "https://lokaleregelgeving.overheid.nl/CVDR11313/6"


def test_sync_en_controles(lokaal, conn):
    res = sync.run("full", conn=conn)
    assert res["status"] == "ok", res
    rows = conn.execute("SELECT label, actueel, integriteit, geldig_tot, bron_url FROM toestanden ORDER BY label").fetchall()
    assert [r["label"] for r in rows] == ["2026-10-13_71", "2026-10-20_72"]  # CVDR113131 niet meegenomen
    assert {r["integriteit"] for r in rows} == {"geen-hash"}
    assert rows[0]["geldig_tot"] == "2026-10-19" and rows[1]["geldig_tot"] == "9999-12-31"
    assert rows[1]["bron_url"].endswith("/cvdr/CVDR11313/72/xml/CVDR11313_72.xml")
    # Ongewijzigd: geen nieuwe downloads
    n = len(lokaal.calls)
    sync.run("full", conn=conn)
    assert len(lokaal.calls) == n
    # Controles: hashes, herparse, herdownload; geen steekproef tegen wetten.overheid.nl
    out = verify.run_all(conn)
    assert out["integriteit"]["afwijking"] == 0 and out["integriteit"]["fout"] == 0
    assert out["upstream"]["ok"] == 2 and out["wetten"]["ok"] == 0
    assert not [u for u in lokaal.fake.requests if "wetten.overheid.nl/CVDR" in u]


def test_verkeerde_versie_wordt_geweigerd(lokaal, conn):
    lokaal.files["71"] = V72  # bestand zegt dat het versie 72 is
    res = sync.run("full", conn=conn)
    assert res["status"] == "partial"
    err = conn.execute("SELECT error FROM toestanden WHERE label='2026-10-13_71'").fetchone()["error"]
    assert "IdentityError" in err


def test_api_en_thema(lokaal, conn, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api import app
    sync.run("full", conn=conn)
    c = TestClient(app)
    r = c.get(f"/api/regeling/{APV}").json()
    assert r["versie"]["label"] == "2026-10-20_72"
    art = next(n for n in r["nodes"] if n.get("nr") == "2:1")
    assert art["wetten_url"] == "https://lokaleregelgeving.overheid.nl/CVDR11313/72"
    assert r["versie"]["bron_xml_url"].endswith("CVDR11313_72.xml")
    hits = c.get("/api/zoek", params={"q": "bivakmuts"}).json()
    assert any(h["bwb_id"] == APV for h in hits["resultaten"])
    # Zonder keuze zoekt de app in de APV van Den Haag; met een andere gemeente gekozen niet
    hits = c.get("/api/zoek", params={"q": "bivakmuts", "apv": "CVDR185002"}).json()
    assert not any(h["bwb_id"] == APV for h in hits["resultaten"])
    hits = c.get("/api/zoek", params={"q": "bivakmuts", "regeling": APV, "apv": "CVDR185002"}).json()
    assert any(h["bwb_id"] == APV for h in hits["resultaten"])
    w = next(x for x in c.get("/api/regelingen").json() if x["bwb_id"] == APV)
    assert (w["groep"], w["gemeente"]) == ("apv", "Den Haag")


def test_apv_gemeenten_eenheid_den_haag():
    from app.config import APV_DEFAULT, APV_GEMEENTEN, DEFAULT_SCOPE, WET_INFO
    ids = [i for i, _ in APV_GEMEENTEN]
    assert len(ids) == len(set(ids)) == 27  # 9 Haaglanden + 18 Hollands Midden
    assert APV_DEFAULT in ids and all(cvdr.is_cvdr(i) for i in ids)
    assert all(i in DEFAULT_SCOPE and WET_INFO[i]["groep"] == "apv" for i in ids)
    assert len({WET_INFO[i]["prioriteit"] for i in ids}) == 1  # één plek in de lijst


def test_koppen_zonder_label_en_nummer_blijven_zichtbaar():
    # Afdeling met alles in <titel>, en een toelichting met een kop en genummerde onderdelen
    xml = V72.replace(b"<regeling-tekst>", b"""<regeling-tekst><afdeling><kop><titel>Afdeling 1. Voorkomen of bestrijden
      van ongeregeldheden</titel></kop><artikel><kop><label>Artikel</label><nr>9:1</nr><titel>Proef</titel></kop>
      <al>Tekst.</al></artikel></afdeling><toelichting><kop><titel>Toelichting</titel></kop>
      <lijst><li nr="a.">eerste</li></lijst></toelichting>""", 1)
    p = parser.parse_toestand(xml)
    paths = {n.path: n for n in p.nodes}
    assert paths["/Afdeling1"].kind == "container" and paths["/Afdeling1"].label == "Afdeling 1"
    assert "/Afdeling1/Artikel9:1" in paths
    assert "Toelichting" in paths["/Toelichting"].plain
