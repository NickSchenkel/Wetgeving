"""Thema's: artikelen uit meerdere wetboeken rond één onderwerp.

De thema's staan in static/themas.json (eigen toelichting, geen wettekst). De wettekst zelf komt
altijd uit de database: elke verwijzing wordt opgezocht in de geldende versie van het wetboek, op
dezelfde manier als /api/regeling. Een verwijzing die niet (meer) bestaat, blijft zichtbaar als
'niet gevonden' en telt mee in de controle, zodat een vernummering niet stil verdwijnt.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .config import WET_INFO

FILE = Path(__file__).resolve().parent.parent / "static" / "themas.json"


def load(path: Path | None = None) -> dict:
    return json.loads((path or FILE).read_text(encoding="utf-8"))


def validate(data: dict) -> list[str]:
    """Vormfouten in het themabestand (los van de wettekst)."""
    errs, ids = [], set()
    secties = data.get("secties", [])
    for t in data.get("themas", []):
        tid = t.get("id", "?")
        if tid in ids:
            errs.append(f"{tid}: dubbel id")
        ids.add(tid)
        for k in ("titel", "samenvatting", "onderdelen"):
            if not t.get(k):
                errs.append(f"{tid}: '{k}' ontbreekt")
        volgorde = [secties.index(o["sectie"]) if o.get("sectie") in secties else -1 for o in t.get("onderdelen", [])]
        if -1 in volgorde:
            errs.append(f"{tid}: onbekende sectie")
        elif volgorde != sorted(volgorde):
            errs.append(f"{tid}: secties niet in vaste volgorde")
        for o in t.get("onderdelen", []):
            for a in o.get("artikelen", []):
                if a.get("wet") not in WET_INFO:
                    errs.append(f"{tid}: {a.get('wet')} is geen wetboek uit de app")
                if not isinstance(a.get("nr"), str) or not a["nr"]:
                    errs.append(f"{tid}: artikelnummer moet tekst zijn")
                if not a.get("toelichting"):
                    errs.append(f"{tid}: art. {a.get('nr')} zonder toelichting")
    return errs


def _find(nodes: list[dict], nr: str) -> dict | None:
    x = nr.lower()
    hits = [n for n in nodes if n.get("type") == "artikel" and (n.get("nr") or "").lower() == x]
    return next((n for n in hits if n.get("status") != "vervallen"), hits[0] if hits else None)


def _leden(html: str) -> set[str]:
    """Lidnummers in een artikel. '2' en '2.' (CVDR schrijft een punt) zijn hetzelfde lid."""
    return {x.rstrip(".") for x in re.findall(r'class="x-lidnr"[^>]*>\s*([^<\s]+)\s*<', html or "")}


def _wet(bwb: str, reg: dict | None) -> dict:
    info = WET_INFO.get(bwb, {})
    naam = (reg or {}).get("citeertitel") or (reg or {}).get("titel") or info.get("officiele_naam") or bwb
    return {"bwb": bwb, "afkorting": info.get("afkorting") or naam, "naam": naam}


def build(data: dict, get_regeling) -> tuple[list[dict], dict[str, dict]]:
    """Overzicht + volledige thema's. get_regeling(bwb) geeft de payload van /api/regeling (geldend)."""
    cache: dict[str, dict | None] = {}

    def reg(bwb):
        if bwb not in cache:
            try:
                cache[bwb] = get_regeling(bwb)
            except Exception:  # wetboek (nog) niet opgehaald
                cache[bwb] = None
        return cache[bwb]

    overzicht, volledig = [], {}
    for t in data.get("themas", []):
        wetten: dict[str, dict] = {}
        onderdelen, aantal, missend = [], 0, []
        for o in t["onderdelen"]:
            arts = []
            for a in o["artikelen"]:
                r = reg(a["wet"])
                w = wetten.setdefault(a["wet"], {**_wet(a["wet"], r and r.get("regeling")), "aantal": 0})
                w["aantal"] += 1
                n = _find(r["nodes"], a["nr"]) if r and r.get("versie") else None
                leden = [str(x) for x in a.get("leden", [])]
                item = {"wet": a["wet"], "nr": a["nr"], "leden": leden, "toelichting": a["toelichting"],
                        "gevonden": bool(n)}
                if n:
                    bekend = _leden(n.get("html"))
                    onbekend = [x for x in leden if x not in bekend]
                    if onbekend:
                        item["gevonden"] = False
                        missend.append(f"art. {a['nr']} {w['afkorting']}: lid {', '.join(onbekend)} bestaat niet")
                    item.update({k: n.get(k) for k in ("path", "anchor", "html", "status", "inwerking", "toekomst",
                                                       "wetten_url", "kop", "titel")})
                    item["versie"] = r["versie"]["label"]
                    if n.get("status") == "vervallen":
                        missend.append(f"art. {a['nr']} {w['afkorting']} is vervallen")
                else:
                    missend.append(f"art. {a['nr']} {w['afkorting']} niet gevonden")
                arts.append(item)
                aantal += 1
            onderdelen.append({"sectie": o["sectie"], "artikelen": arts})
        kop = {k: t.get(k) for k in ("id", "titel", "samenvatting", "trefwoorden", "letop")}
        kop.update({"wetten": list(wetten.values()), "artikelen": aantal, "problemen": missend})
        overzicht.append(kop)
        volledig[t["id"]] = {**kop, "onderdelen": onderdelen,
                             "toekomstig": {b: (cache[b] or {}).get("toekomstige_versie") for b in wetten}}
    return overzicht, volledig
