from pathlib import Path

import pytest

from app.bwb.parser import ParseError, html_text, parse_toestand, strip_ws, source_text

FX = Path(__file__).parent / "fixtures"


def load(name):
    return (FX / name).read_bytes()


def test_wvsr_structuur_en_nummers_als_tekst():
    p = parse_toestand(load("WvSr_excerpt.xml"))
    assert p.bwb_id == "BWBR0001854"
    assert p.citeertitel == "Wetboek van Strafrecht"
    by = {n.path: n for n in p.nodes}
    boek = by["/BoekEerste"]
    assert boek.kind == "container" and boek.kop == "Eerste Boek Algemene bepalingen"
    assert boek.nr == "Eerste"
    t1 = by["/BoekEerste/TiteldeelI"]
    assert t1.parent_path == "/BoekEerste" and t1.titel == "Omvang van de werking van de strafwet"
    a1 = by["/BoekEerste/TiteldeelI/Artikel1"]
    assert a1.kind == "unit" and a1.nr == "1" and isinstance(a1.nr, str)
    assert a1.parent_path == "/BoekEerste/TiteldeelI"
    assert a1.plain.splitlines() == [
        "Artikel 1",
        "1 Geen feit is strafbaar dan uit kracht van een daaraan voorafgegane wettelijke strafbepaling.",
        "2 Bij verandering in de wetgeving na het tijdstip waarop het feit begaan is, worden de voor "
        "de verdachte gunstigste bepalingen toegepast.",
    ]
    assert a1.jci.startswith("jci1.3:c:BWBR0001854&boek=Eerste&titeldeel=I&artikel=1")
    lid2 = by["/BoekEerste/TiteldeelI/Artikel1/Lid2"]
    assert lid2.kind == "sub" and lid2.parent_path == a1.path
    assert 'id="BoekEerste_TiteldeelI_Artikel1_Lid2"' in a1.html


def test_vervallen_artikel_gelabeld_en_tekst_letterlijk():
    p = parse_toestand(load("WvSr_excerpt.xml"))
    a11 = next(n for n in p.nodes if n.path.endswith("Artikel11"))
    assert a11.status == "vervallen" and a11.inwerking == "2020-01-01"
    assert a11.plain == "Artikel 11\nVervallen"
    assert 'class="x-redactie"' in a11.html


def test_lijst_en_verwijzingen():
    p = parse_toestand(load("WvSr_excerpt.xml"))
    a4 = next(n for n in p.nodes if n.path.endswith("Artikel4"))
    assert "a. aan een van de misdrijven omschreven in de artikelen 92 tot en met 96, 97a," in a4.plain
    assert 'data-pad="/BoekTweede/TiteldeelI/Artikel92"' in a4.html
    subs = [n for n in p.nodes if n.parent_path == a4.path]
    assert [s.path.rsplit("/", 1)[1] for s in subs] == [f"Onderdeel{c}" for c in "abcdef"]


def test_bijlage_tabel_en_inline_typo_blijft_letterlijk():
    p = parse_toestand(load("BWBR0052939_2026-07-30_0.xml"))
    by = {n.path: n for n in p.nodes}
    assert p.soort == "ministeriele-regeling"
    a1 = by["/Artikel1"]
    # In de bron staat "dorsalis</nadruk>en" zonder spatie: niet "verbeteren"
    assert "Scirtothrips dorsalisen Scirtothrips auranti in" in a1.plain
    bijl = by["/Bijlage"]
    assert bijl.kind == "unit" and bijl.titel == "Wettelijk Gebruiksvoorschrift Gazelle (12809 N)"
    assert "<table" in bijl.html and "<th" in bijl.html and "462 g/ha" in bijl.html
    assert by["/Bijlage/Divisie_2"].parent_path == "/Bijlage"
    assert by["/SlotformulierEnOndertekening"].kind == "unit"
    assert a1.bronnen[0]["urlid"] == "stcrt-2026-28102"


@pytest.mark.parametrize("name", ["WvSr_excerpt.xml", "BWBR0052939_2026-07-30_0.xml"])
def test_invariant_alle_tekst_getoond_niets_toegevoegd(name):
    from lxml import etree
    p = parse_toestand(load(name))
    wet = etree.fromstring(load(name)).find("wetgeving")
    shown = "".join(n.plain for n in p.nodes if n.kind in {"unit", "container"})
    assert strip_ws(shown) == strip_ws(source_text(wet))
    for n in p.nodes:
        if n.kind == "unit":
            assert strip_ws(html_text(n.html)) == strip_ws(n.plain)


def test_tekst_buiten_eenheden_wordt_niet_stil_weggegooid():
    xml = load("WvSr_excerpt.xml").replace(
        b"<wettekst>", b"<wettekst><al>Losse tekst zonder pad</al>")
    p = parse_toestand(xml)
    anon = [n for n in p.nodes if "Losse tekst" in n.plain]
    assert len(anon) == 1 and anon[0].kind == "unit"


def test_ongeldige_xml_faalt_hard():
    with pytest.raises(ParseError):
        parse_toestand(b"<toestand><wetgeving>")


def test_illustratie_wordt_afbeelding_zonder_extra_tekst():
    xml = load("WvSr_excerpt.xml").replace(
        b"<al> Geen feit",
        b'<plaatje><illustratie id="219037" formaat="png" naam="219037.png"/></plaatje><al> Geen feit')
    a1 = next(n for n in parse_toestand(xml).nodes if n.path.endswith("Artikel1"))
    assert '<img class="x-illustratie" data-naam="219037.png"' in a1.html
