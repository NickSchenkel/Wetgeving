"""Client voor de SRU-zoekservice van KOOP (x-connection=BWB).

Let op: zonder `Accept: application/xml` antwoordt de server met HTTP 406.
Elk record is één toestand (versie) van een regeling.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Iterator

from lxml import etree

from ..config import SRU_URL
from . import http

NS = {
    "srw": "http://www.loc.gov/zing/srw/",
    "gzd": "http://standaarden.overheid.nl/sru",
    "dcterms": "http://purl.org/dc/terms/",
    "overheid": "http://standaarden.overheid.nl/owms/terms/",
    "overheidbwb": "http://standaarden.overheid.nl/bwb/terms/",
}
PAGE_SIZE = 1000  # maximum dat de service per pagina teruggeeft
BWB_ID = re.compile(r"^BWB[RV]\d{7}$")


@dataclass
class SruRecord:
    bwb_id: str
    title: str
    type: str
    authority: str | None
    modified: str | None
    geldig_van: str | None
    geldig_tot: str | None
    toestand_url: str | None
    manifest_url: str | None
    rechtsgebieden: list[str] = field(default_factory=list)


def _text(el, path: str) -> str | None:
    found = el.find(path, NS)
    return found.text.strip() if found is not None and found.text else None


def parse_response(xml: bytes) -> tuple[int, list[SruRecord], int | None]:
    root = etree.fromstring(xml)
    diag = root.find(".//{*}diagnostic")
    if diag is not None:
        msg = " ".join(t.strip() for t in diag.itertext() if t.strip())
        raise http.FetchError(f"SRU-diagnose: {msg}")
    total = int(_text(root, "srw:numberOfRecords") or 0)
    nxt = _text(root, "srw:nextRecordPosition")
    records = []
    for gzd in root.iterfind(".//gzd:gzd", NS):
        meta = gzd.find("gzd:originalData/overheidbwb:meta", NS)
        enr = gzd.find("gzd:enrichedData", NS)
        records.append(SruRecord(
            bwb_id=_text(meta, "gzd:owmskern/dcterms:identifier") or "",
            title=_text(meta, "gzd:owmskern/dcterms:title") or "",
            type=_text(meta, "gzd:owmskern/dcterms:type") or "",
            authority=_text(meta, "gzd:owmskern/overheid:authority"),
            modified=_text(meta, "gzd:owmskern/dcterms:modified"),
            geldig_van=_text(meta, "gzd:bwbipm/overheidbwb:geldigheidsperiode_startdatum"),
            geldig_tot=_text(meta, "gzd:bwbipm/overheidbwb:geldigheidsperiode_einddatum"),
            rechtsgebieden=[e.text for e in meta.iterfind("gzd:bwbipm/overheidbwb:rechtsgebied", NS) if e.text],
            toestand_url=_text(enr, "overheidbwb:locatie_toestand") if enr is not None else None,
            manifest_url=_text(enr, "overheidbwb:locatie_manifest") if enr is not None else None,
        ))
    return total, records, int(nxt) if nxt else None


def search(query: str, *, max_pages: int | None = None) -> Iterator[SruRecord]:
    """Alle records voor een CQL-query, pagina voor pagina."""
    start, pages = 1, 0
    while True:
        r = http.get(SRU_URL, accept="application/xml", params={
            "operation": "searchRetrieve", "version": "1.2", "x-connection": "BWB",
            "query": query, "maximumRecords": PAGE_SIZE, "startRecord": start,
        })
        total, records, nxt = parse_response(r.content)
        yield from records
        pages += 1
        if not nxt or nxt > total or not records or (max_pages and pages >= max_pages):
            return
        start = nxt


def changed_since(since: date) -> set[str]:
    """BWB-id's met een toestand die sinds `since` is toegevoegd of gewijzigd."""
    return {r.bwb_id for r in search(f"dcterms.modified>={since.isoformat()}") if BWB_ID.match(r.bwb_id)}


def all_ids() -> set[str]:
    return {r.bwb_id for r in search("cql.allRecords=1") if BWB_ID.match(r.bwb_id)}


def metadata(bwb_id: str) -> SruRecord | None:
    """Metadata van de meest recente toestand van één regeling."""
    if not BWB_ID.match(bwb_id):
        raise ValueError(f"Ongeldig BWB-id: {bwb_id}")
    latest = None
    for rec in search(f"dcterms.identifier=={bwb_id}"):
        if latest is None or (rec.geldig_van or "") >= (latest.geldig_van or ""):
            latest = rec
    return latest
