"""Ontwikkelserver met de nep-BWB uit de tests (geen netwerk nodig).

    python -m tests.demo_server   →  http://127.0.0.1:8765

Voor de demo wordt naast het echte WvSr-fragment een synthetisch, groter wetboek
gegenereerd (alleen om de navigatie te bekijken; de tekst is opvultekst).
"""
import os
import random
import tempfile
from pathlib import Path

os.environ.setdefault("APP_TODAY", "2026-12-08")
os.environ["RUN_SCHEDULER"] = "0"

import httpx  # noqa: E402
import uvicorn  # noqa: E402

from app import alerts, db, sync, verify  # noqa: E402
from app.bwb import http  # noqa: E402
from app.config import settings  # noqa: E402
from tests.conftest import BWB, FX, FakeBWB  # noqa: E402

ROMAN = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"]


def synthetic(datum: str, change: bool = False, volg: str = "0") -> bytes:
    rnd = random.Random(7)
    real = (FX / "WvSr_excerpt.xml").read_text()
    head = real[:real.index("<wet-besluit>")].replace('inwerkingtreding="2026-07-01"', f'inwerkingtreding="{datum}"').replace("/2026-07-01/0", f"/{datum}/{volg}")
    parts = [head, "<wet-besluit><wettekst>"]
    nr = 0
    for b, bnaam in enumerate(["Eerste", "Tweede", "Derde"]):
        parts.append(f'<boek bwb-ng-variabel-deel="/Boek{bnaam}" label="{bnaam} Boek" status="goed"><kop><nr>{bnaam}</nr>'
                     f'<label>Boek</label><titel>{["Algemene bepalingen", "Misdrijven", "Overtredingen"][b]}</titel></kop>')
        for t in range([10, 12, 6][b]):
            tp = f"/Boek{bnaam}/Titeldeel{ROMAN[t]}"
            parts.append(f'<titeldeel bwb-ng-variabel-deel="{tp}" label="Titel {ROMAN[t]}" status="goed"><kop><label>Titel</label>'
                         f"<nr>{ROMAN[t]}</nr><titel>Voorbeeldtitel {ROMAN[t]} van het {bnaam.lower()} boek</titel></kop>")
            for _ in range(rnd.randint(4, 12)):
                nr += 1
                for suf in [""] + (["a", "b"] if rnd.random() < .15 else []):
                    num = f"{nr}{suf}"
                    verv = rnd.random() < .22 or 30 <= nr <= 41
                    ap = f"{tp}/Artikel{num}"
                    body = ('<al><redactie type="vervanging">Vervallen</redactie></al>' if verv else
                            "".join(f'<lid bwb-ng-variabel-deel="{ap}/Lid{k}"><lidnr>{k}</lidnr><al>Voorbeeldtekst van lid {k} van '
                                    f"artikel {num}{' (gewijzigd per 2027)' if change and num == '3' else ''}"
                                    f"{', zie <intref bwb-id=\"BWBR0001854\" bwb-ng-variabel-deel=\"__ART20__\" doc=\"\">artikel 20</intref>' if num in ('1', '2') else ''}. Dit is opvultekst om de "
                                    f"navigatie te bekijken; de echte tekst komt uit het BWB.</al></lid>" for k in range(1, rnd.randint(2, 4))))
                    parts.append(f'<artikel bwb-ng-variabel-deel="{ap}" label="Artikel {num}" inwerking="{"2020-01-01" if verv else "2014-07-01"}" '
                                 f'status="{"vervallen" if verv else "goed"}"><kop><label>Artikel</label><nr>{num}</nr></kop>{body}</artikel>')
            parts.append("</titeldeel>")
        parts.append("</boek>")
    parts.append("</wettekst></wet-besluit></wetgeving></toestand>")
    xml = "".join(parts)
    import re
    art20 = re.search(r'bwb-ng-variabel-deel="([^"]*/Artikel20)"', xml).group(1)
    return xml.replace("__ART20__", art20).encode()


settings.data_dir = Path(tempfile.mkdtemp())
settings.scope = [BWB]
settings.sample_size = 3
settings.run_scheduler = False
alerts.send = lambda *a, **k: None
fake = FakeBWB()
if os.getenv("DEMO_GROOT", "1") == "1":
    fake.files["2026-07-01_1"] = synthetic("2026-07-01", volg="1")
    fake.files["2026-07-01_0"] = synthetic("2026-07-01")
    fake.files["2027-01-01_0"] = synthetic("2027-01-01", change=True)
http.set_transport(httpx.MockTransport(fake), no_sleep=True)
c = db.connect()
db.init(c)
print(sync.run("full", conn=c))
print(verify.run_all(c))
c.close()
settings.scope = "all"   # zodat het raster ook de (nog niet opgehaalde) andere wetboeken toont

if __name__ == "__main__":
    from app.api import app
    uvicorn.run(app, host="127.0.0.1", port=8765, log_level="warning")
