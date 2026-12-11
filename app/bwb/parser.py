"""Toestand-XML (BWB-toestand 2016-1) → structuurknopen met letterlijke tekst.

Invariant (afgedwongen in `parse_toestand`): de tekst van alle getoonde eenheden
en koppen samen is, op witruimte na, teken-voor-teken gelijk aan alle tekst in
<wetgeving> (exclusief <meta-data>). Er wordt dus nooit tekst weggelaten,
toegevoegd of verplaatst. Lukt dat niet, dan faalt de import (ParseError) en
blijft de vorige versie in de database staan.

Knooptypen:
- container: structuur met kop (boek, deel, hoofdstuk, titeldeel, afdeling,
  paragraaf, …). Alleen de kop wordt als tekst opgeslagen.
- unit: zelfstandig leesbaar stuk (artikel, bijlage, intitule, aanhef,
  slotformulier, …). Bevat de volledige tekst inclusief leden/onderdelen.
- sub: onderdeel binnen een unit (lid, onderdeel/li, divisie in bijlage) —
  voor ankers, deeplinks en historie per lid.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from lxml import etree, html as lhtml

from ..config import REPO_URL, WETTEN_URL

CONTAINERS = {
    "boek", "deel", "hoofdstuk", "titeldeel", "afdeling", "sub-afdeling",
    "paragraaf", "sub-paragraaf", "sub-sub-paragraaf", "verdragtekst-deel",
}
# Elementen die als container gelden als ze artikelen bevatten
MAYBE_CONTAINERS = {"divisie", "circulaire.divisie"}
INLINE = {
    "nadruk", "intref", "extref", "sup", "inf", "redactie", "noot-ref", "nootref",
    "afkorting", "datum", "naam", "voornaam", "achternaam", "functie", "plaats",
    "label", "nr", "titel", "li.nr", "lidnr", "br", "illustratie", "inline",
}
SKIP = {"meta-data"}
# Verwijzingen dragen óók bwb-ng-variabel-deel (van het doel) — dat zijn geen knopen
REFS = {"intref", "extref"}
# Na deze nummers volgt de tekst op dezelfde regel ("1 Geen feit…", "a. aan…")
NUMBERS = {"lidnr", "li.nr"}
VD = "bwb-ng-variabel-deel"
NADRUK = {"cur": ("em",), "vet": ("strong",), "ondlijn": ("u",), "vet-cur": ("strong", "em"),
          "schuin": ("em",), "dun": ("span",)}
WS = re.compile(r"\s+")


class ParseError(RuntimeError):
    pass


@dataclass
class Node:
    path: str
    parent_path: str | None
    ord: int
    depth: int
    kind: str          # container | unit | sub
    type: str          # XML-elementnaam
    label: str | None  # attribuut label, bv. "Artikel 1", "Eerste Boek"
    nr: str | None     # artikelnummer e.d., ALTIJD tekst
    titel: str | None
    kop: str | None
    status: str | None
    inwerking: str | None
    bron: str | None
    effect: str | None
    jci: str | None
    bronnen: list[dict] = field(default_factory=list)
    plain: str = ""
    html: str = ""
    xml: str = ""

    @property
    def anchor(self) -> str:
        return path_to_anchor(self.path)


@dataclass
class ParsedToestand:
    bwb_id: str
    inwerkingtreding: str | None
    soort: str | None
    citeertitel: str | None
    intitule: str | None
    nodes: list[Node]
    vast_deel: str | None = None


def path_to_anchor(path: str) -> str:
    """Zelfde ankerconventie als wetten.overheid.nl: /BoekEerste/Artikel1 → BoekEerste_Artikel1."""
    return path.strip("/").replace("/", "_")


def strip_ws(s: str) -> str:
    return "".join(s.split())


def source_text(el) -> str:
    """Alle tekst onder `el`, zonder meta-data, zonder iets toe te voegen."""
    parts: list[str] = []

    def walk(e):
        if e.tag in SKIP:
            return
        if e.text:
            parts.append(e.text)
        for c in e:
            if isinstance(c.tag, str):
                walk(c)
            if c.tail:
                parts.append(c.tail)
    walk(el)
    return "".join(parts)


def _norm_lines(raw: str) -> str:
    lines = (WS.sub(" ", ln).strip() for ln in raw.split("\n"))
    return "\n".join(ln for ln in lines if ln)


def plain_text(el) -> str:
    """Leesbare platte tekst: blokken op eigen regel, verder letterlijk."""
    parts: list[str] = []
    glue = {"on": False}

    def walk(e):
        if e.tag in SKIP:
            return
        block = e.tag not in INLINE
        if block:
            parts.append(" " if glue["on"] else "\n")
            glue["on"] = False
        if e.text:
            parts.append(e.text.replace("\n", " "))
        for c in e:
            if isinstance(c.tag, str):
                walk(c)
            if c.tail:
                parts.append(c.tail.replace("\n", " "))
            if c.tag in NUMBERS:
                glue["on"] = True
            elif isinstance(c.tag, str) and strip_ws(source_text(c)):
                glue["on"] = False
        if block:
            parts.append("\n")
            glue["on"] = False
    walk(el)
    return _norm_lines("".join(parts))


# ---------------------------------------------------------------- HTML-weergave

def _jci_url(doc: str) -> str | None:
    if doc.startswith("jci"):
        return f"{WETTEN_URL}/{doc}"
    if re.fullmatch(r"\d{5}[A-Z]\d{4}", doc or ""):  # Celex-nummer
        return f"https://eur-lex.europa.eu/legal-content/NL/TXT/?uri=CELEX:{doc}"
    if doc.startswith("http://") or doc.startswith("https://"):
        return doc
    return None


def _render(e, bwb_id: str, sub_paths: set[str]):
    """XML-element → lxml.html-element. Voegt nooit tekst toe."""
    tag = e.tag
    attrs: dict[str, str] = {"class": "x-" + tag.replace(".", "-")}
    vd = e.get("bwb-ng-variabel-deel")
    if vd and vd in sub_paths and tag not in REFS:
        attrs["id"] = path_to_anchor(vd)
        attrs["data-pad"] = vd
    if e.get("status") in {"vervallen", "redactioneel"}:
        attrs["data-status"] = e.get("status")

    if tag == "nadruk":
        tags = NADRUK.get(e.get("type", "cur"), ("em",))
        out = inner = lhtml.Element(tags[0], attrs)
        for t in tags[1:]:
            inner = etree.SubElement(inner, t)
        _fill(inner, e, bwb_id, sub_paths)
        return out
    if tag in {"sup", "inf"}:
        out = lhtml.Element("sup" if tag == "sup" else "sub", attrs)
    elif tag == "intref":
        out = lhtml.Element("a", attrs)
        target = e.get("bwb-ng-variabel-deel")
        ref_id = e.get("bwb-id") or bwb_id
        if target:
            out.set("data-bwb", ref_id)
            out.set("data-pad", target)
        url = _jci_url(e.get("doc", ""))
        out.set("href", url or "#")
    elif tag == "extref":
        out = lhtml.Element("a", attrs)
        url = _jci_url(e.get("doc", ""))
        if url:
            out.set("href", url)
            out.set("rel", "noopener")
            out.set("target", "_blank")
        if e.get("bwb-id"):
            out.set("data-bwb", e.get("bwb-id"))
            out.set("data-jci", e.get("doc", ""))
    elif tag == "br":
        return lhtml.Element("br")
    elif tag == "illustratie":
        # Afbeelding uit de bron (bv. verkeersborden in het RVV). De frontend vult src in
        # met de map van de bekeken versie: {REPO}/{bwb}/{versie}/xml/{naam}.
        out = lhtml.Element("img", attrs)
        out.set("data-naam", e.get("naam", ""))
        out.set("alt", "Afbeelding uit de officiële bron")
        out.set("loading", "lazy")
        return out
    elif tag == "table":
        out = lhtml.Element("table", attrs)
        _render_table(out, e, bwb_id, sub_paths)
        return out
    elif tag == "lijst":
        out = lhtml.Element("ul", attrs)
    elif tag == "li":
        out = lhtml.Element("li", attrs)
    elif tag == "al":
        out = lhtml.Element("p", attrs)
    elif tag == "kop":
        out = lhtml.Element("div", attrs)
    elif tag in INLINE:
        out = lhtml.Element("span", attrs)
    else:
        out = lhtml.Element("div", attrs)
    _fill(out, e, bwb_id, sub_paths)
    return out


def _fill(out, e, bwb_id, sub_paths):
    last = None
    if e.text:
        out.text = e.text
    for c in e:
        if not isinstance(c.tag, str) or c.tag in SKIP:
            # commentaar of meta-data: alleen de tail behouden
            if c.tail:
                if last is None:
                    out.text = (out.text or "") + c.tail
                else:
                    last.tail = (last.tail or "") + c.tail
            continue
        child = _render(c, bwb_id, sub_paths)
        child.tail = c.tail
        out.append(child)
        last = child


def _render_table(out, table, bwb_id, sub_paths):
    """CALS-tabel → HTML-tabel (colspan/rowspan uit namest/nameend/morerows)."""
    for tgroup in table.iterfind("tgroup"):
        cols = [c.get("colname") for c in tgroup.iterfind("colspec")]
        for section in tgroup:
            if section.tag not in {"thead", "tbody", "tfoot"}:
                continue
            sec = etree.SubElement(out, section.tag)
            for row in section.iterfind("row"):
                tr = etree.SubElement(sec, "tr")
                for entry in row.iterfind("entry"):
                    cell = etree.SubElement(tr, "th" if section.tag == "thead" else "td")
                    st, en = entry.get("namest"), entry.get("nameend")
                    if st in cols and en in cols:
                        span = cols.index(en) - cols.index(st) + 1
                        if span > 1:
                            cell.set("colspan", str(span))
                    if entry.get("morerows", "0") not in {"0", ""}:
                        cell.set("rowspan", str(int(entry.get("morerows")) + 1))
                    if entry.get("align"):
                        cell.set("class", "align-" + entry.get("align"))
                    _fill(cell, entry, bwb_id, sub_paths)
        # tekst in tgroup buiten secties (zeldzaam) — controle vangt het op
    title = table.find("title")
    if title is not None:
        cap = lhtml.Element("caption")
        _fill(cap, title, bwb_id, sub_paths)
        out.insert(0, cap)


def render_html(el, bwb_id: str, sub_paths: set[str]) -> str:
    return lhtml.tostring(_render(el, bwb_id, sub_paths), encoding="unicode", method="html")


def html_text(fragment: str) -> str:
    return lhtml.fromstring(fragment).text_content() if fragment.strip() else ""


# ------------------------------------------------------------------- metadata

def _jci_from_meta(el) -> str | None:
    md = el.find("meta-data")
    if md is None:
        return None
    for jci in md.iterfind("jcis/jci"):
        if jci.get("versie") == "1.3" and jci.get("verwijzing"):
            return jci.get("verwijzing")
    return None


def _bronnen(el) -> list[dict]:
    md = el.find("meta-data")
    out, seen = [], set()
    if md is None:
        return out
    for kind in ("oorspronkelijk", "inwerkingtreding"):
        for pub in md.iterfind(f"brondata/{kind}/publicatie"):
            key = (pub.get("soort"), pub.findtext("publicatiejaar"), pub.findtext("publicatienr"), kind)
            if key in seen:
                continue
            seen.add(key)
            out.append({
                "rol": kind,
                "soort": pub.get("soort"),
                "jaar": pub.findtext("publicatiejaar"),
                "nr": pub.findtext("publicatienr"),
                "urlid": pub.get("urlidentifier") or None,
                "effect": pub.get("effect"),
            })
    return out


def _kop_parts(el):
    kop = el.find("kop")
    if kop is None:
        return None, None, None
    nr = kop.find("nr")
    titel = kop.find("titel")
    joined = " ".join(WS.sub(" ", source_text(c)).strip() for c in kop if isinstance(c.tag, str) and c.tag not in SKIP)
    return (
        WS.sub(" ", joined).strip() or _norm_lines(source_text(kop)).replace("\n", " ") or None,
        WS.sub(" ", source_text(nr)).strip() if nr is not None else None,
        WS.sub(" ", source_text(titel)).strip() if titel is not None else None,
    )


def _xml_fragment(el) -> str:
    c = etree.fromstring(etree.tostring(el))
    for md in c.iter("meta-data"):
        parent = md.getparent()
        if parent is not None:
            tail = md.tail
            parent.remove(md)
            if tail:
                prev = parent[-1] if len(parent) else None
                if prev is not None:
                    prev.tail = (prev.tail or "") + tail
                else:
                    parent.text = (parent.text or "") + tail
    return etree.tostring(c, encoding="unicode")


# ---------------------------------------------------------------------- parse

def _has_desc(el, tags: set[str]) -> bool:
    return any(d.tag in tags for d in el.iterdescendants() if isinstance(d.tag, str))


def is_node(e) -> bool:
    return isinstance(e.tag, str) and e.tag not in REFS and bool(e.get(VD))


def _has_node_desc(el) -> bool:
    return any(is_node(d) for d in el.iterdescendants())


def _in_meta(e) -> bool:
    return any(a.tag in SKIP for a in e.iterancestors())


def parse_toestand(xml: bytes) -> ParsedToestand:
    try:
        root = etree.fromstring(xml)
    except etree.XMLSyntaxError as e:
        raise ParseError(f"Ongeldige XML: {e}") from e
    if isinstance(root.tag, str) and etree.QName(root).localname == "cvdr":
        from . import cvdr  # lokale regelgeving: eerst omzetten naar de toestandvorm
        try:
            root = cvdr.to_toestand(root)
        except ValueError as e:
            raise ParseError(str(e)) from e
    if root.tag != "toestand":
        raise ParseError(f"Onverwacht root-element: {root.tag}")
    bwb_id = root.get("bwb-id")
    wetgeving = root.find("wetgeving")
    if wetgeving is None:
        raise ParseError("Geen <wetgeving> in toestand")

    nodes: list[Node] = []
    covered: list[str] = []  # brontekst die we tonen, in documentvolgorde
    used_paths: set[str] = set()
    counter = {"ord": 0, "anon": 0}

    def unique(path: str) -> str:
        p, i = path, 2
        while p in used_paths:
            p, i = f"{path}#{i}", i + 1
        used_paths.add(p)
        return p

    def make(el, kind, path, parent, depth) -> Node:
        counter["ord"] += 1
        kop, nr, titel = _kop_parts(el)
        return Node(
            path=path, parent_path=parent, ord=counter["ord"], depth=depth, kind=kind,
            type=el.tag, label=el.get("label"), nr=nr, titel=titel, kop=kop,
            status=el.get("status"), inwerking=el.get("inwerking"), bron=el.get("bron"),
            effect=el.get("effect"), jci=_jci_from_meta(el), bronnen=_bronnen(el),
        )

    def add_unit(el, path, parent, depth):
        n = make(el, "unit", unique(path), parent, depth)
        subs = [d for d in el.iterdescendants() if is_node(d) and not _in_meta(d)]
        sub_paths = {d.get("bwb-ng-variabel-deel") for d in subs}
        n.plain = plain_text(el)
        n.html = render_html(el, bwb_id, sub_paths)
        n.xml = _xml_fragment(el)
        src = source_text(el)
        if strip_ws(n.plain) != strip_ws(src):
            raise ParseError(f"Platte tekst wijkt af van bron in {path}")
        if strip_ws(html_text(n.html)) != strip_ws(src):
            raise ParseError(f"HTML-weergave wijkt af van bron in {path}")
        covered.append(src)
        nodes.append(n)
        for d in subs:
            # sub-knopen: ankers + eigen tekst voor deeplinks en historie per lid
            sub_parent = n.path
            for a in d.iterancestors():
                if a is el:
                    break
                if a.get("bwb-ng-variabel-deel") in sub_paths:
                    sub_parent = a.get("bwb-ng-variabel-deel")
                    break
            s = make(d, "sub", unique(d.get("bwb-ng-variabel-deel")), sub_parent, depth + 1)
            s.plain = plain_text(d)
            nodes.append(s)

    def walk(el, parent, depth):
        """Loop door kinderen van een container of transparante wrapper."""
        for c in el:
            if not isinstance(c.tag, str) or c.tag in SKIP or c.tag == "kop":
                continue
            vd = c.get(VD) if is_node(c) else None
            is_container = c.tag in CONTAINERS or (
                c.tag in MAYBE_CONTAINERS and _has_desc(c, {"artikel"}))
            if vd and is_container:
                n = make(c, "container", unique(vd), parent, depth)
                kop = c.find("kop")
                if kop is not None:
                    n.plain = plain_text(kop)
                    n.html = render_html(kop, bwb_id, set())
                    n.xml = _xml_fragment(kop)
                    covered.append(source_text(kop))
                nodes.append(n)
                walk(c, n.path, depth + 1)
            elif vd:
                add_unit(c, vd, parent, depth)
            elif _has_node_desc(c):
                kop = c.find("kop")  # kop van een omhulling zonder eigen pad: als losse regel tonen
                if kop is not None and strip_ws(source_text(kop)):
                    counter["anon"] += 1
                    add_unit(kop, f"{parent or ''}/kop#{counter['anon']}", parent, depth)
                walk(c, parent, depth)  # transparante wrapper (wettekst, regeling, …)
            elif strip_ws(source_text(c)):
                counter["anon"] += 1  # tekst zonder eigen pad: toch tonen
                add_unit(c, f"{parent or ''}/{c.tag}#{counter['anon']}", parent, depth)

    walk(wetgeving, None, 0)

    total = strip_ws(source_text(wetgeving))
    shown = strip_ws("".join(covered))
    if total != shown:
        i = next((k for k, (a, b) in enumerate(zip(total, shown)) if a != b), min(len(total), len(shown)))
        raise ParseError(
            f"Tekstdekking onvolledig in {bwb_id}: bron {len(total)} tekens, getoond {len(shown)}; "
            f"eerste verschil rond …{total[max(0, i-30):i+30]}… (bron) / …{shown[max(0, i-30):i+30]}… (getoond)")

    cit = wetgeving.find("citeertitel")
    intit = wetgeving.find("intitule")
    return ParsedToestand(
        bwb_id=bwb_id,
        inwerkingtreding=root.get("inwerkingtreding"),
        soort=wetgeving.get("soort"),
        citeertitel=WS.sub(" ", source_text(cit)).strip() if cit is not None else None,
        intitule=WS.sub(" ", source_text(intit)).strip() if intit is not None else None,
        nodes=nodes,
        vast_deel=root.get("bwb-ng-vast-deel"),
    )


def bronnen_json(n: Node) -> str:
    return json.dumps(n.bronnen, ensure_ascii=False)


def source_url(bwb_id: str, label: str) -> str:
    """URL van het bronbestand bij KOOP (alleen BWB; voor CVDR staat de URL bij de versie)."""
    return f"{REPO_URL}/{bwb_id}/{label}/xml/{bwb_id}_{label}.xml"


def wetten_url(bwb_id: str, label: str, path: str | None = None, jci: str | None = None) -> str:
    """Link naar dezelfde versie (en evt. hetzelfde artikel) op wetten.overheid.nl,
    of voor lokale regelgeving (CVDR) naar de versie op lokaleregelgeving.overheid.nl."""
    if bwb_id.startswith("CVDR"):
        return f"https://lokaleregelgeving.overheid.nl/{bwb_id}/{label.rsplit('_', 1)[1]}"
    if jci:
        return f"{WETTEN_URL}/{jci}"
    datum, volg = label.rsplit("_", 1)
    url = f"{WETTEN_URL}/{bwb_id}/{datum}/{volg}"
    if path and not path.startswith("/#") and "#" not in path:
        url += path
    return url
