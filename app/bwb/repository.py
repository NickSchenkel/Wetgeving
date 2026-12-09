"""Manifest en toestand-XML uit repository.officiele-overheidspublicaties.nl.

Het manifest is de gezaghebbende lijst van versies (expressies) per regeling:
- label `JJJJ-MM-DD_N`: geldigheidsdatum + volgnummer. Meerdere volgnummers per
  datum zijn herziene publicaties van dezelfde geldigheidsperiode; ze verschillen
  in zichtperiode (zichtdatum_start/zichtdatum_eind).
- `hashcode` is de SHA-512 van het XML-bestand; die controleren we na download.
- `_deleted="true"` betekent dat KOOP de toestand heeft ingetrokken.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

from lxml import etree

from ..config import REPO_URL
from . import http


@dataclass
class Expression:
    label: str
    geldig_van: str
    geldig_tot: str
    zicht_van: str | None
    zicht_tot: str | None
    laatste_wijziging: str | None
    hashcode: str | None
    size: int | None
    item: str | None
    deleted: bool

    @property
    def volgnummer(self) -> int:
        return int(self.label.rsplit("_", 1)[1])


@dataclass
class Manifest:
    bwb_id: str
    datum_inwerkingtreding: str | None
    datum_intrekking: str | None
    gegenereerd: str | None
    expressions: list[Expression]


def _t(el, tag):
    f = el.find(tag)
    return f.text.strip() if f is not None and f.text else None


def parse_manifest(xml: bytes) -> Manifest:
    root = etree.fromstring(xml)
    if root.tag != "work":
        raise ValueError(f"Onverwacht manifest-element: {root.tag}")
    meta = root.find("metadata")
    exprs = []
    for ex in root.iterfind("expression"):
        md = ex.find("metadata")
        man = ex.find("manifestation[@label='xml']")
        item = man.find("item") if man is not None else None
        mmd = man.find("metadata") if man is not None else None
        exprs.append(Expression(
            label=ex.get("label"),
            geldig_van=_t(md, "datum_inwerkingtreding"),
            geldig_tot=_t(md, "einddatum") or "9999-12-31",
            zicht_van=_t(md, "zichtdatum_start"),
            zicht_tot=_t(md, "zichtdatum_eind"),
            laatste_wijziging=_t(md, "tijdstip_laatste_wijziging"),
            hashcode=(_t(mmd, "hashcode") or "").lower() or None if mmd is not None else None,
            size=int(_t(mmd, "size")) if mmd is not None and _t(mmd, "size") else None,
            item=item.get("label") if item is not None else None,
            deleted=(item is not None and item.get("_deleted") == "true") or item is None,
        ))
    return Manifest(
        bwb_id=root.get("label"),
        datum_inwerkingtreding=_t(meta, "datum_inwerkingtreding") if meta is not None else None,
        datum_intrekking=_t(meta, "datum_intrekking") if meta is not None else None,
        gegenereerd=root.get("gegenereerd"),
        expressions=exprs,
    )


def manifest_url(bwb_id: str) -> str:
    return f"{REPO_URL}/{bwb_id}/manifest.xml"


def toestand_url(bwb_id: str, ex: Expression) -> str:
    return _toestand_url(bwb_id, ex.label, ex.item)


def _toestand_url(bwb_id: str, label: str, item: str | None = None) -> str:
    return f"{REPO_URL}/{bwb_id}/{label}/xml/{item or f'{bwb_id}_{label}.xml'}"


def fetch_manifest(bwb_id: str) -> Manifest:
    return parse_manifest(http.get(manifest_url(bwb_id), accept="application/xml").content)


def fetch_manifest_if_changed(bwb_id: str, etag: str | None) -> tuple[Manifest | None, str | None]:
    """Manifest ophalen met `If-None-Match`. Geeft (None, etag) als de server 304 antwoordt:
    het manifest is dan byte voor byte gelijk aan het manifest dat we eerder verwerkten."""
    r = http.get(manifest_url(bwb_id), accept="application/xml",
                 headers={"If-None-Match": etag} if etag else None)
    if r.status_code == 304:
        return None, etag
    return parse_manifest(r.content), r.headers.get("etag")


def download_toestand(bwb_id: str, label: str) -> bytes:
    """Het bronbestand zoals KOOP het nu aanbiedt, zonder controle (voor verify)."""
    return http.get(_toestand_url(bwb_id, label), accept="application/xml").content


class IntegrityError(RuntimeError):
    pass


def fetch_toestand(bwb_id: str, ex: Expression) -> tuple[bytes, str]:
    """Download één toestand. Geeft (data, integriteit):

    - "sha512": SHA-512 uit het manifest klopt.
    - "identiteit": de KOOP-hash én -grootte horen aantoonbaar bij een ánder bestand
      (bekend bij oudere versies: het manifest beschrijft een variant die ≥3x kleiner is).
      De aanroeper MOET dan de identiteit uit de XML zelf controleren (bwb-id, datum,
      volgnummer); de tekstinvariant van de parser geldt onverkort.
    Klopt de grootte wel maar de hash niet, dan is het bestand beschadigd: IntegrityError.
    """
    data = http.get(toestand_url(bwb_id, ex), accept="application/xml").content
    try:
        verify_hash(data, ex)
        return data, "sha512"
    except IntegrityError:
        # Alleen het bekende KOOP-patroon: manifest beschrijft een veel kleinere variant
        # (bij oudere versies ca. 10-15x). Kleine verschillen of afgebroken downloads blijven fout.
        if ex.size and len(data) >= 3 * ex.size:
            return data, "identiteit"
        raise


def verify_hash(data: bytes, ex: Expression) -> None:
    if not ex.hashcode:
        raise IntegrityError(f"Geen hashcode in manifest voor {ex.label}")
    actual = hashlib.sha512(data).hexdigest()
    if actual != ex.hashcode:
        raise IntegrityError(
            f"SHA-512 komt niet overeen voor {ex.label}: manifest {ex.hashcode[:16]}…, "
            f"download {actual[:16]}… (grootte {len(data)}, manifest {ex.size})")
