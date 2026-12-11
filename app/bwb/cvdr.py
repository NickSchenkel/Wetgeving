"""Lokale regelgeving uit de CVDR (Centrale Voorziening Decentrale Regelgeving), zoals een APV.

Verschillen met het BWB, en hoe de app ze opvangt:
- Er is geen manifest. De versies komen uit de SRU-zoekservice (x-connection=cvdr): per
  versie `CVDR{id}_{n}` met datum van inwerkingtreding, datum van uitwerkingtreding en de
  URL van het XML-bestand. Label in de app: `{inwerkingtreding}_{n}`.
- KOOP levert geen hash. Elke download wordt op identiteit gecontroleerd (het bestand moet
  zelf zeggen welke versie het is) en de tekstinvariant van de parser geldt onverkort.
  Integriteit van de opgeslagen kopie: SHA-512 bij het opslaan (hash_lokaal).
- De XML lijkt op het BWB-formaat (kop/label/nr/titel, artikel, lid/lidnr, lijst/li, al,
  tabellen), maar heeft geen paden. `to_toestand` zet het bestand om naar de vorm die de
  parser kent en geeft elk structuuronderdeel een pad op basis van label en nummer
  (/Hoofdstuk2/Afdeling1/Artikel2:1/Lid2). Er wordt geen tekst toegevoegd of weggelaten,
  met één uitzondering die uit de bron zelf komt: het onderdeelnummer van een lijstitem
  staat in CVDR als attribuut (`<li nr="a.">`) en wordt als tekst getoond.
"""
from __future__ import annotations

import copy
import re
from datetime import date, timedelta

from lxml import etree

from ..config import SRU_URL
from . import http
from .repository import Expression, Manifest

LOKAAL_URL = "https://lokaleregelgeving.overheid.nl"
ID_RE = re.compile(r"^CVDR\d+$")
STRUCT = {"boek", "deel", "titeldeel", "hoofdstuk", "afdeling", "sub-afdeling", "paragraaf", "sub-paragraaf",
          "artikel", "bijlage"}
NADRUK = {"cursief": "cur", "vet": "vet", "onderstreept": "ondlijn"}
SRU_NS = {"srw": "http://www.loc.gov/zing/srw/", "dcterms": "http://purl.org/dc/terms/"}


def is_cvdr(regeling_id: str) -> bool:
    return bool(ID_RE.match(regeling_id or ""))


def version_url(cvdr_id: str, label: str) -> str:
    return f"{LOKAAL_URL}/{cvdr_id}/{label.rsplit('_', 1)[1]}"


# ------------------------------------------------------------------- versies

def _local(el, name):
    for e in el.iter():
        if isinstance(e.tag, str) and etree.QName(e).localname == name:
            return (e.text or "").strip() or None
    return None


def _minus_day(d: str) -> str:
    return (date.fromisoformat(d) - timedelta(days=1)).isoformat()


def parse_sru(xml: bytes, cvdr_id: str) -> tuple[int, list[Expression]]:
    root = etree.fromstring(xml)
    total = int(root.findtext("srw:numberOfRecords", "0", SRU_NS))
    out = []
    for rec in root.iterfind(".//srw:recordData", SRU_NS):
        ident = _local(rec, "identifier") or ""
        m = re.fullmatch(rf"{cvdr_id}_(\d+)", ident)
        if not m:
            continue  # bv. CVDR113131_1 bij een zoekopdracht op CVDR11313_*
        van = _local(rec, "inwerkingtredingDatum")
        uit = _local(rec, "uitwerkingtredingDatum")
        tot = _minus_day(uit) if uit else "9999-12-31"
        out.append(Expression(
            label=f"{van}_{m.group(1)}", geldig_van=van, geldig_tot=max(tot, van),
            # Versies met dezelfde ingangsdatum: de laatst gewijzigde (hoogste nummer) is de geldende
            zicht_van=_local(rec, "modified"), zicht_tot=None, laatste_wijziging=_local(rec, "modified"),
            hashcode=None, size=None, item=_local(rec, "publicatieurl_xml"), deleted=False))
    return total, out


def fetch_manifest(cvdr_id: str) -> Manifest:
    exprs, start, total = [], 1, None
    while total is None or start <= total:
        r = http.get(SRU_URL, accept="application/xml", params={
            "x-connection": "cvdr", "operation": "searchRetrieve", "version": "1.2",
            "maximumRecords": "100", "startRecord": str(start), "query": f"dcterms.identifier={cvdr_id}_*"})
        total, page = parse_sru(r.content, cvdr_id)
        exprs += page
        start += 100
    if not exprs:
        raise ValueError(f"Geen versies gevonden voor {cvdr_id} in de CVDR")
    exprs.sort(key=lambda e: e.volgnummer)
    if any(not e.item for e in exprs):
        raise ValueError(f"Versie zonder XML-URL voor {cvdr_id}")
    return Manifest(bwb_id=cvdr_id, datum_inwerkingtreding=exprs[0].geldig_van, datum_intrekking=None,
                    gegenereerd=max(e.laatste_wijziging or "" for e in exprs) or None, expressions=exprs)


def fetch_toestand(ex: Expression) -> tuple[bytes, str]:
    """Download één versie. CVDR levert geen hash: integriteit 'geen-hash', de aanroeper
    controleert de identiteit uit het bestand zelf."""
    return http.get(ex.item, accept="application/xml").content, "geen-hash"


# --------------------------------------------------------------- omzetting

def _clean_nr(s: str | None) -> str:
    return re.sub(r"\s+", "", s or "").rstrip(".:")


def _segment(el) -> str | None:
    """Padsegment uit de kop, bv. 'Artikel2:1'. Een kop zonder tekst → geen pad (transparant)."""
    kop = el.find("kop")
    if kop is None:
        return el.tag.capitalize() if el.tag == "bijlage" else None
    label_el, nr_el = kop.find("label"), kop.find("nr")
    label = re.sub(r"\s+", " ", label_el.text or "").strip() if label_el is not None else ""
    nr = _clean_nr("".join(nr_el.itertext())) if nr_el is not None else ""
    if label and not nr:
        # 'Artikel4:10' zonder <nr>: nummer staat in het label → splitsen (alleen witruimte verschilt)
        m = re.fullmatch(r"([A-Za-z]+)\s*(\d\S*)", label)
        if m:
            label, nr = m.group(1), _clean_nr(m.group(2))
            label_el.text = m.group(1)
            new = etree.Element("nr")
            new.text = m.group(2).strip()
            new.tail = " "
            label_el.addnext(new)
    word = re.sub(r"[^\w:.]", "", (label or "").strip().capitalize())
    if not nr:
        return word or None  # bv. <kop><label>Deel</label><nr/>: kop met tekst, zonder nummer
    return f"{word or el.tag.capitalize()}{nr}"


_KOPWOORD = re.compile(r"\s*(hoofdstuk|afdeling|sub-?afdeling|paragraaf|sub-?paragraaf|titel|deel|boek|bijlage|artikel)"
                      r"\s*([0-9IVXLC][\w.:]*)", re.I)


def _segment_uit_tekst(el) -> tuple[str, str] | None:
    """Kop zonder <label>/<nr>, met alles in <titel> ('Afdeling 1. Voorkomen of …'): woord en nummer
    uit de tekst halen. Anders het elementnaam als padsegment ('Toelichting'), zodat de kop zichtbaar blijft."""
    kop = el.find("kop")
    tekst = re.sub(r"\s+", " ", "".join(kop.itertext())).strip() if kop is not None else ""
    if not tekst:
        return None
    m = _KOPWOORD.match(tekst)
    if m:
        woord = m.group(1).capitalize()
        return f"{woord}{_clean_nr(m.group(2))}", f"{woord} {_clean_nr(m.group(2))}"
    return el.tag.capitalize(), ""


def to_toestand(root):
    """CVDR-XML → toestand-achtige XML voor de parser (zie moduledocstring)."""
    root = copy.deepcopy(root)
    for e in root.iter():
        if isinstance(e.tag, str):
            e.tag = etree.QName(e).localname
    etree.cleanup_namespaces(root)
    ident = _local(root, "identifier") or ""
    m = re.fullmatch(r"(?:CVDR)?(\d+)_(\d+)", ident)
    if not m:
        raise ValueError(f"Onbekende CVDR-identificatie: {ident!r}")
    cvdr_id, volg = f"CVDR{m.group(1)}", m.group(2)
    inw = _local(root, "inwerkingtredingDatum")
    body = root.find("body")
    if body is None:
        raise ValueError("Geen <body> in CVDR-bestand")

    t = etree.Element("toestand", {"bwb-id": cvdr_id, "inwerkingtreding": inw or "",
                                   "bwb-ng-vast-deel": f"/{cvdr_id}/{inw}/{volg}"})
    wet = etree.SubElement(t, "wetgeving", {"soort": "gemeentelijke regeling"})
    wet.text = body.text
    for c in list(body):
        wet.append(c)

    used: set[str] = set()

    def put(el, path):
        p, i = path, 2
        while p in used:
            p, i = f"{path}-{i}", i + 1
        used.add(p)
        el.set("bwb-ng-variabel-deel", p)
        return p

    def walk(el, parent):
        for c in el:
            if not isinstance(c.tag, str):
                continue
            path = parent
            if c.tag in NADRUK:
                typ = NADRUK[c.tag]
                c.tag = "nadruk"
                c.set("type", typ)
            elif c.tag in STRUCT or c.find("kop") is not None:  # alles met een eigen kop is structuur
                if c.tag not in STRUCT and c.find(".//artikel") is not None:
                    c.tag = "divisie"  # onbekende omhulling met artikelen: container voor de parser
                seg = _segment(c)
                kop = c.find("kop")
                afgeleid = None
                if not seg:
                    afgeleid = _segment_uit_tekst(c)
                    seg = afgeleid[0] if afgeleid else None
                if seg and not afgeleid and c.tag != "artikel" and not re.search(r"\d", seg) and kop is not None and not "".join(
                        kop.find("titel").itertext() if kop.find("titel") is not None else "").strip():
                    # Kop met alleen een woord (bv. 'Deel' zonder nummer of titel) om alle hoofdstukken heen:
                    # de omhulling blijft transparant, de kop wordt een losse regel (tekst blijft zichtbaar)
                    kop.tag = "kopregel"
                    put(kop, f"{parent}/{seg}")
                elif seg:
                    path = put(c, f"{parent}/{seg}")
                    nr = c.find("kop/nr")
                    lab = c.find("kop/label")
                    c.set("label", afgeleid[1] if afgeleid else " ".join(x for x in (
                        (lab.text or "").strip() if lab is not None else "",
                        _clean_nr(nr.text) if nr is not None else "") if x))
            elif c.tag == "lid":
                nr = _clean_nr(c.findtext("lidnr"))
                if nr:
                    path = put(c, f"{parent}/Lid{nr}")
            elif c.tag == "li":
                nr = c.get("nr")
                if nr:
                    num = etree.Element("li.nr")
                    num.text = nr
                    num.tail = c.text
                    c.text = None
                    c.insert(0, num)
                    if _clean_nr(nr):
                        path = put(c, f"{parent}/Onderdeel{_clean_nr(nr)}")
            elif c.tag == "intitule" and parent == "":
                path = put(c, "/Intitule")
            walk(c, path)

    walk(wet, "")
    return t
