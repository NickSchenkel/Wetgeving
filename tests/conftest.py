"""Nep-BWB: SRU, repository en wetten.overheid.nl via httpx.MockTransport.

Varianten van het WvSr-fragment (echte tekst, december 2026) simuleren:
- 2025-07-01_0  historisch; artikel 11 bestond nog
- 2026-07-01_0  eerdere publicatie (zicht t/m 2026-07-09), met afwijkend lid
- 2026-07-01_1  herziene, actuele publicatie = de echte tekst
- 2026-08-01_0  door KOOP ingetrokken (_deleted="true")
- 2027-01-01_0  toekomstig: onderdeel f van artikel 4 gewijzigd + nieuw artikel 4a
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

import httpx
import pytest

FX = Path(__file__).parent / "fixtures"
BWB = "BWBR0001854"
os.environ.setdefault("APP_TODAY", "2026-12-08")


def _variants() -> dict[str, bytes]:
    base = (FX / "WvSr_excerpt.xml").read_bytes()
    old11 = base.replace(
        b'effect="vervallen" ondertekening_bron="2017-02-22" publicatie_bron="2017-03-09" '
        b'publicatie_iwt="2019-12-24" status="vervallen">',
        b'effect="wijziging" status="goed">').replace(
        b'<al><redactie type="vervanging">Vervallen</redactie></al>',
        b'<al>Oude tekst van artikel 11.</al>').replace(
        b'inwerkingtreding="2026-07-01"', b'inwerkingtreding="2025-07-01"')
    v0 = base.replace(b"gunstigste bepalingen toegepast.", b"gunstigste bepalingen toegepast (oud).")
    future = base.replace(
        b"aan het misdrijf omschreven in <intref",
        b"aan de misdrijven omschreven in <intref").replace(
        b'inwerkingtreding="2026-07-01"', b'inwerkingtreding="2027-01-01"').replace(
        b"        </titeldeel>\n        <titeldeel bwb-ng-variabel-deel=\"/BoekEerste/TiteldeelII\"",
        b'<artikel bwb-ng-variabel-deel="/BoekEerste/TiteldeelI/Artikel4a" inwerking="2027-01-01" '
        b'label="Artikel 4a" status="goed"><kop><label>Artikel</label><nr status="officieel">4a</nr></kop>'
        b"<al>Nieuw artikel per 2027.</al></artikel>\n"
        b"        </titeldeel>\n        <titeldeel bwb-ng-variabel-deel=\"/BoekEerste/TiteldeelII\"")
    assert future != base and b"Artikel4a" in future
    out = {"2025-07-01_0": old11, "2026-07-01_0": v0, "2026-07-01_1": base, "2027-01-01_0": future}
    for label, data in out.items():  # bwb-ng-vast-deel volgt het label, zoals bij KOOP
        d, n = label.split("_")
        out[label] = data.replace(b"/BWBR0001854/2026-07-01/0", f"/BWBR0001854/{d}/{n}".encode())
    return out


class FakeBWB:
    def __init__(self):
        self.files = _variants()
        self.sru_down = False
        self.challenge = False
        self.forbidden = False  # wetten.overheid.nl antwoordt 403
        self.tamper: set[str] = set()     # labels waarvan de download corrupt is
        self.deleted_extra: set[str] = set()
        self.stale_manifest: set[str] = set()  # labels waarvoor het manifest een ánder (klein) bestand beschrijft
        self.requests: list[str] = []
        self.silent_edit: set[str] = set()  # bestand bij KOOP gewijzigd, manifest niet
        self.not_modified = 0               # aantal 304-antwoorden op het manifest
        self.modified_since: list[str] = [BWB]

    # ---------------------------------------------------------------- manifest
    def manifest(self) -> bytes:
        meta = {
            "2025-07-01_0": ("2025-07-01", "2026-06-30", "2025-07-01", "9999-12-31"),
            "2026-07-01_0": ("2026-07-01", "2026-12-31", "2026-07-01", "2026-07-09"),
            "2026-07-01_1": ("2026-07-01", "2026-12-31", "2026-07-10", "9999-12-31"),
            "2027-01-01_0": ("2027-01-01", "9999-12-31", "2026-12-01", "9999-12-31"),
        }
        parts = [f'<?xml version="1.0" encoding="utf-8"?><work label="{BWB}" gegenereerd="2026-12-08T04:11:44">'
                 '<metadata><datum_inwerkingtreding>1886-01-30</datum_inwerkingtreding></metadata>']
        for label, (gv, gt, zv, zt) in meta.items():
            data = self.files[label]
            if label in self.stale_manifest:
                data = b"<oude kleine variant>"
            deleted = "true" if label in self.deleted_extra else "false"
            parts.append(
                f'<expression label="{label}"><metadata><datum_inwerkingtreding>{gv}</datum_inwerkingtreding>'
                f"<einddatum>{gt}</einddatum><zichtdatum_start>{zv}</zichtdatum_start>"
                f"<zichtdatum_eind>{zt}</zichtdatum_eind><tijdstip_laatste_wijziging>2026-12-01T05:00:00+01:00"
                f'</tijdstip_laatste_wijziging></metadata><manifestation label="xml"><metadata>'
                f"<hashcode>{hashlib.sha512(data).hexdigest()}</hashcode><size>{len(data)}</size></metadata>"
                f'<item label="{BWB}_{label}.xml" _deleted="{deleted}" /></manifestation></expression>')
        parts.append(
            '<expression label="2026-08-01_0"><metadata><datum_inwerkingtreding>2026-08-01</datum_inwerkingtreding>'
            "<einddatum>9999-12-31</einddatum></metadata><manifestation label=\"xml\"><metadata>"
            f"<hashcode>{'0' * 128}</hashcode></metadata><item label=\"{BWB}_2026-08-01_0.xml\" _deleted=\"true\" />"
            "</manifestation></expression></work>")
        return "".join(parts).encode()

    def sru(self, query: str) -> bytes:
        ids = self.modified_since if query.startswith("dcterms.modified") else [BWB]
        recs = "".join(
            f"""<record><recordData><gzd xmlns="http://standaarden.overheid.nl/sru"
            xmlns:dcterms="http://purl.org/dc/terms/" xmlns:overheid="http://standaarden.overheid.nl/owms/terms/"
            xmlns:overheidbwb="http://standaarden.overheid.nl/bwb/terms/"><originalData><overheidbwb:meta>
            <owmskern><dcterms:identifier>{i}</dcterms:identifier><dcterms:title>Wetboek van Strafrecht</dcterms:title>
            <dcterms:type>wet</dcterms:type><overheid:authority>Veiligheid en Justitie</overheid:authority>
            <dcterms:modified>2026-12-01</dcterms:modified></owmskern><bwbipm>
            <overheidbwb:rechtsgebied>Strafrecht</overheidbwb:rechtsgebied>
            <overheidbwb:geldigheidsperiode_startdatum>2026-07-01</overheidbwb:geldigheidsperiode_startdatum>
            <overheidbwb:geldigheidsperiode_einddatum>9999-12-31</overheidbwb:geldigheidsperiode_einddatum>
            </bwbipm></overheidbwb:meta></originalData></gzd></recordData></record>""" for i in ids)
        return (f'<?xml version="1.0"?><searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/">'
                f"<version>1.2</version><numberOfRecords>{len(ids)}</numberOfRecords><records>{recs}</records>"
                "</searchRetrieveResponse>").encode()

    # ----------------------------------------------------------------- handler
    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.requests.append(url)
        host, path = request.url.host, request.url.path
        if host == "zoekservice.overheid.nl":
            if self.sru_down:
                return httpx.Response(503)
            if request.headers.get("accept") != "application/xml":
                return httpx.Response(406)
            return httpx.Response(200, content=self.sru(request.url.params["query"]))
        if host == "repository.officiele-overheidspublicaties.nl":
            if path.endswith("/manifest.xml"):
                body = self.manifest()
                etag = f'"{hashlib.sha256(body).hexdigest()[:16]}"'  # zoals nginx: wijzigt met de inhoud
                if request.headers.get("if-none-match") == etag:
                    self.not_modified += 1
                    return httpx.Response(304, headers={"ETag": etag})
                return httpx.Response(200, content=body, headers={"ETag": etag})
            label = path.split("/")[3]
            data = self.files.get(label)
            if data is None:
                return httpx.Response(404)
            if label in self.silent_edit:
                data = data.replace(b"Geen feit", b"Geen enkel feit")
            if label in self.tamper:
                data = data.replace(b"Geen feit", b"Geen  feit!")
            return httpx.Response(200, content=data)
        if host == "wetten.overheid.nl":
            if path == "/robots.txt":
                return httpx.Response(200, text="User-agent: *\nDisallow: /zoeken/zoekresultaat\nAllow: /\n")
            if self.forbidden:
                return httpx.Response(403)
            name = "wetten_challenge.html" if self.challenge else "wetten_WvSr_2026-07-01.html"
            return httpx.Response(200, text=(FX / name).read_text())
        return httpx.Response(404)


@pytest.fixture
def fake(tmp_path, monkeypatch):
    from app import alerts
    from app.bwb import http
    from app.config import settings

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "scope", [BWB])
    monkeypatch.setattr(settings, "sample_size", 3)
    monkeypatch.setattr(settings, "redownload_sample", 2)
    monkeypatch.setattr(settings, "download_concurrency", 2)
    sent = []
    monkeypatch.setattr(alerts, "send", lambda title, text, level="error": sent.append((level, title, text)))
    f = FakeBWB()
    f.alerts = sent
    http.set_transport(httpx.MockTransport(f), no_sleep=True)
    yield f
    http.set_transport(None)


@pytest.fixture
def conn(fake):
    from app import db
    c = db.connect()
    db.init(c)
    yield c
    c.close()
