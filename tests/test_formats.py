"""Parsers tegen letterlijk opgehaalde KOOP-responsen (december 2026)."""
import hashlib
from pathlib import Path

import pytest

from app.bwb import repository, sru

FX = Path(__file__).parent / "fixtures"

# Letterlijk manifest van BWBR0052939 (3 expressies, waarvan 2 ingetrokken door KOOP)
MANIFEST_0052939 = b'''<?xml version="1.0" encoding="utf-8"?><work xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xsd="http://www.w3.org/2001/XMLSchema" label="BWBR0052939" gegenereerd="2026-09-16T05:19:04.6399804+02:00" _latestItem="2026-07-30_0/xml/BWBR0052939_2026-07-30_0.xml"><metadata><datum_inwerkingtreding>2026-07-30</datum_inwerkingtreding><datum_intrekking>2026-11-27</datum_intrekking><datum_terugwerking_iwt>2026-07-30</datum_terugwerking_iwt><scope_terugwerking_iwt>tot-en-met</scope_terugwerking_iwt><tijdstip_wti_toegevoegd>2026-08-05T04:20:39+02:00</tijdstip_wti_toegevoegd><tijdstip_laatste_wijziging_wti>2026-09-16T05:17:10+02:00</tijdstip_laatste_wijziging_wti><wti_locatie>BWBR0052939.WTI</wti_locatie></metadata><expression label="2026-08-04_0"><metadata><datum_inwerkingtreding>2026-08-04</datum_inwerkingtreding><einddatum>9999-12-31</einddatum><zichtdatum_start>2026-08-04</zichtdatum_start><zichtdatum_eind>9999-12-31</zichtdatum_eind><tijdstip_toegevoegd>2026-08-05T04:21:06+02:00</tijdstip_toegevoegd><tijdstip_laatste_wijziging>2026-08-05T04:21:06+02:00</tijdstip_laatste_wijziging></metadata><manifestation label="xml"><metadata><size>25250</size><hashcode>b908118ebdc29c71d84a01bf8394ee2b241e051ccdb9475d3e8f029cf9e5c84b6860dbd7f1442d0aa307edf8f114d39a060e6e3a7d6eb2c5cab67b79823bd923</hashcode></metadata><item label="BWBR0052939_2026-08-04_0.xml" _deleted="true" /></manifestation></expression><expression label="2026-07-30_1"><metadata><datum_inwerkingtreding>2026-07-30</datum_inwerkingtreding><einddatum>2026-08-03</einddatum><zichtdatum_start>2026-08-04</zichtdatum_start><zichtdatum_eind>9999-12-31</zichtdatum_eind><tijdstip_toegevoegd>2026-08-05T04:21:06+02:00</tijdstip_toegevoegd><tijdstip_laatste_wijziging>2026-08-05T04:21:06+02:00</tijdstip_laatste_wijziging></metadata><manifestation label="xml"><metadata><size>29811</size><hashcode>b8601c3d1866188604489eb7e9c773eaf5d26bc8e6a36912b5fc1bc840aea15cd8401794e1a5f583907895db16a94078eb3e27426a5229d83b51880eefcf753b</hashcode></metadata><item label="BWBR0052939_2026-07-30_1.xml" _deleted="true" /></manifestation></expression><expression label="2026-07-30_0"><metadata><datum_inwerkingtreding>2026-07-30</datum_inwerkingtreding><einddatum>2026-11-26</einddatum><zichtdatum_start>2026-07-30</zichtdatum_start><zichtdatum_eind>9999-12-31</zichtdatum_eind><tijdstip_toegevoegd>2026-09-16T05:17:45+02:00</tijdstip_toegevoegd><tijdstip_laatste_wijziging>2026-11-27T04:22:17+01:00</tijdstip_laatste_wijziging></metadata><manifestation label="xml"><metadata><size>24054</size><hashcode>fbdddc15934f23c3d003be4965ffd79dc15e445766d56f19614e3fc8fd7df3e5ef6b82e04e14b5e145449d75fc1feb4bfc35d34d96b5c9c8a807136a6eb274ca</hashcode></metadata><item label="BWBR0052939_2026-07-30_0.xml" _deleted="false" /></manifestation></expression></work>'''


def test_sru_echte_respons():
    total, recs, nxt = sru.parse_response((FX / "sru_BWBR0001854.xml").read_bytes())
    assert total == 126 and nxt == 2
    r = recs[0]
    assert (r.bwb_id, r.title, r.type, r.authority) == (
        "BWBR0001854", "Wetboek van Strafrecht", "wet", "Veiligheid en Justitie")
    assert (r.geldig_van, r.geldig_tot) == ("2002-04-01", "2002-05-28")
    assert r.rechtsgebieden == ["Strafrecht", "Strafrecht (algemeen)"]
    assert r.manifest_url.endswith("/BWBR0001854/manifest.xml")


def test_manifest_echt_met_ingetrokken_en_intrekking():
    m = repository.parse_manifest(MANIFEST_0052939)
    assert m.bwb_id == "BWBR0052939" and m.datum_intrekking == "2026-11-27"
    by = {e.label: e for e in m.expressions}
    assert by["2026-08-04_0"].deleted and by["2026-07-30_1"].deleted
    live = by["2026-07-30_0"]
    assert not live.deleted and live.geldig_tot == "2026-11-26" and live.volgnummer == 0
    assert len(live.hashcode) == 128 and live.size == 24054


def test_hashcontrole():
    ex = repository.Expression("x_0", "", "", None, None, None,
                               hashlib.sha512(b"abc").hexdigest(), 3, None, False)
    repository.verify_hash(b"abc", ex)
    with pytest.raises(repository.IntegrityError):
        repository.verify_hash(b"abd", ex)
