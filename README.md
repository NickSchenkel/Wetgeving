# Wetgeving

Zelf-gehoste webapp om Nederlandse wetgeving te doorzoeken en te lezen. De app gebruikt data uit het
Basiswettenbestand (BWB) van KOOP:

- **SRU-zoekservice** (`zoekservice.overheid.nl/sru/Search`, `x-connection=BWB`): welke regelingen zijn gewijzigd
- **Repository** (`repository.officiele-overheidspublicaties.nl/bwb/…`): manifest en toestand-XML per versie

> Aan deze weergave kunnen geen rechten worden ontleend. Alleen de bekendmaking in het Staatsblad, de
> Staatscourant of een ander officieel publicatieblad is de officiële, rechtsgeldige versie. Deze disclaimer
> staat onderaan elke pagina.

## Hoe de eisen zijn ingevuld

| Eis | Uitwerking |
|---|---|
| Letterlijke brontekst | De parser voegt niets toe en laat niets weg. Bij elke import wordt gecontroleerd dat alle tekst uit `<wetgeving>` (zonder meta-data), op witruimte na, teken voor teken in de opgeslagen eenheden staat, en dat de HTML-weergave exact dezelfde tekst bevat. Wijkt iets af, dan faalt de import van die versie en blijft de vorige staan. Ook tikfouten uit de bron blijven staan (zie test `dorsalisen`). Redactionele tekst van KOOP (`<redactie>`, bv. „Vervallen”) wordt als zodanig gemarkeerd. |
| Link en versiedatum | Elk artikel toont „Bron op wetten.overheid.nl” (de JCI-permalink uit de XML), de publicatie in Staatsblad/Staatscourant (link naar officielebekendmakingen.nl als KOOP die meelevert) en de geldigheidsperiode van de versie. Het complete bronbestand is op te vragen via „XML (SHA-512 gecontroleerd)” en per artikel via „Toon XML”. |
| Alle versies met geldigheidsdatums | Alle expressies uit het manifest worden opgeslagen, inclusief herziene publicaties (`_1`, `_2`, …) en door KOOP ingetrokken versies (`_deleted="true"`). Per regeling een tijdbalk, een versiekeuze, „geldend op datum” en een tabel met alle versies (geldigheids- en zichtperiode). Per artikel een historie met perioden van gelijke tekst. |
| Dagelijkse sync met waarschuwing | Ingebouwde planner (standaard 05:40) of cron/systemd. Delta via SRU (`dcterms.modified`, met 3 dagen overlap). Bij een selectie van regelingen wordt daarnaast elke dag van élke regeling het manifest opgevraagd met `If-None-Match`: ongewijzigd kost dat alleen een 304, gewijzigd (andere SHA-512 bij een versie) wordt de versie opnieuw geladen, ook als SRU niets meldt. Wekelijks worden alle manifesten onvoorwaardelijk nagelopen. Downloads worden met de SHA-512 uit het manifest gecontroleerd. Bij een mislukte of gedeeltelijke run: banner in de app, `/api/health` geeft 503, en optioneel webhook en/of e-mail. Een uurlijkse controle waarschuwt ook als de sync helemaal niet draait. |
| Structuur behouden | Boeken, delen, hoofdstukken, titels, afdelingen, paragrafen, artikelen, leden, onderdelen, bijlagen (met tabellen) en afbeeldingen. Paden en ankers volgen `bwb-ng-variabel-deel`, net als wetten.overheid.nl. Artikelnummers worden overal als tekst opgeslagen („7a”, „6:3:3”, „1.2”) en nooit als getal gesorteerd; de volgorde is de documentvolgorde. |
| Vervallen/toekomstig gelabeld | Vervallen artikelen en structuuronderdelen („Vervallen per …”) worden standaard niet in zoekresultaten getoond (wel met „Ook vervallen artikelen”). Toekomstige versies zijn gemarkeerd. In de geldende versie krijgen artikelen die in de eerstvolgende toekomstige versie wijzigen of vervallen een label, en nieuwe artikelen worden apart vermeld. |
| Steekproef tegen wetten.overheid.nl | Na elke sync: (1) SHA-512 van álle opgeslagen bronbestanden opnieuw controleren, ook van historische versies, (2) van álle teksten in de database de SHA-256 van het XML-fragment opnieuw berekenen, (3) een steekproef van bronbestanden opnieuw parsen en tekst en HTML vergelijken met de database, (4) een steekproef van al opgeslagen versies opnieuw bij KOOP downloaden en vergelijken met de lokale kopie (`REDOWNLOAD_SAMPLE`, de helft versies waarvoor KOOP geen bruikbare hash levert); een verschil wordt gemeld en niet overschreven, (5) een steekproef van geldende artikelen (helft recent gewijzigd) tekstueel vergelijken met wetten.overheid.nl. Zie de kanttekening hieronder. |
| Disclaimer | Onderaan elke pagina en in de API-antwoorden. |

### Kanttekening bij de steekproef tegen wetten.overheid.nl

wetten.overheid.nl staat achter een bot-controle (Anubis). **De app omzeilt die niet.** De steekproef stuurt een
herkenbare User-Agent (zet `CONTACT_EMAIL`), respecteert robots.txt en wacht 30 seconden tussen verzoeken. Krijgt
hij de bot-controle te zien, dan wordt de controle als **geblokkeerd** vastgelegd (nooit als „ok”) en stopt hij.
Op de statuspagina staat per artikel een link om zelf te vergelijken. De hash-, herparse- en herdownloadcontroles draaien altijd.
Wil je de automatische vergelijking laten werken, vraag KOOP dan om je server toe te laten.

## Gratis online (GitHub Pages)

De map `.github/workflows/publiceer.yml` laat GitHub elke nacht:
1. de wetten bijwerken uit het BWB (de database van de vorige nacht wordt in de Actions-cache bewaard),
2. alle controles draaien (SHA-512, SHA-256, herparse, herdownload, steekproef),
3. een statische versie van de app bouwen (`python -m app.cli build-static`) en publiceren op GitHub Pages.

Er draait dan geen server: de site bestaat uit gecomprimeerde JSON-bestanden en zoeken gebeurt in de browser.
De tekst is identiek aan die van de server-versie (dezelfde code maakt de bestanden).

- Eenmalig: *Settings → Pages → Source: GitHub Actions*.
- Mislukt een nachtelijke update, dan blijft de vorige versie online, toont de statusknop "Probleem" zodra de
  gegevens ouder zijn dan 30 uur, en stuurt GitHub je een e-mail.
- Handmatig bijwerken: tabblad *Actions → Wetgeving bijwerken en publiceren → Run workflow*.
- Elke nacht wordt `status/laatste-update.json` gecommit. Dat houdt de planning actief: GitHub schakelt geplande
  taken in publieke repositories uit na 60 dagen zonder activiteit.

## Op je eigen pc (Windows)

`Start Wetgeving.bat` bouwt en start de app in Docker Desktop en maakt via Tailscale een link voor je eigen apparaten.
`Delen aan.bat` / `Delen uit.bat` zetten openbaar delen via Tailscale Funnel aan of uit.

## Starten

### Met Docker

```bash
cp .env.example .env        # pas BWB_SCOPE, CONTACT_EMAIL en waarschuwingen aan
docker compose up -d --build
```

Open http://localhost:8000. Bij een lege database start direct een volledige sync.

### Zonder Docker (Python 3.11+)

```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.api:app --port 8000
```

### Eerste sync: wat te verwachten

| Scope | Omvang (indicatie) |
|---|---|
| Standaard (8 regelingen) | ca. 850 versies; ca. 2,5 GB downloaden, na compressie en ontdubbeling enkele honderden MB opslag; 15–45 minuten |
| `BWB_SCOPE=all` | ca. 150.000 versies, tientallen GB, uren tot een dag |

Dit zijn schattingen; de standaardselectie is niet in deze omgeving end-to-end tegen de echte servers gedraaid.

## Configuratie

Alle instellingen staan in `.env.example`. De belangrijkste:

- `BWB_SCOPE`: komma-gescheiden BWB-id's of `all`. Een BWB-id vind je in de URL op wetten.overheid.nl.
- `SYNC_TIME`: tijdstip van de dagelijkse sync (Nederlandse tijd).
- `STALE_AFTER_HOURS`: na hoeveel uur zonder geslaagde sync de app waarschuwt.
- `REDOWNLOAD_SAMPLE`: hoeveel opgeslagen versies per run opnieuw bij KOOP worden gedownload ter controle (standaard 3, 0 = uit).
- `ALERT_WEBHOOK_URL`: krijgt `{"title","text","level"}` als JSON-POST; werkt met o.a. ntfy, Slack- of Teams-webhooks.
- `SMTP_*`, `ALERT_EMAIL_TO`: waarschuwing per e-mail.

### Sync via cron of systemd in plaats van de ingebouwde planner

Zet `RUN_SCHEDULER=0` en plan:

```cron
40 5 * * *  cd /pad/naar/wetgeving-app && .venv/bin/python -m app.cli daily
```

`daily` = sync + controles en eindigt met exitcode 1 als de sync mislukt, zodat ook je cron-mail afgaat.

Overige opdrachten:

```bash
python -m app.cli sync                 # delta
python -m app.cli sync --full          # alle manifesten binnen scope
python -m app.cli sync BWBR0001854     # één regeling
python -m app.cli verify               # alleen controles
python -m app.cli status               # status en waarschuwingen
```

## API

Interactieve documentatie op `/api/docs`.

| Endpoint | Doel |
|---|---|
| `GET /api/zoek?q=&datum=&regeling=&soort=&vervallen=` | Zoeken (FTS5, bm25). `"zin"` voor een exacte zin, `woord*` voor een woorddeel. |
| `GET /api/regeling/{bwb}?datum=` of `?label=` | Versie geldend op datum, of een specifieke versie, met structuur en tekst |
| `GET /api/regeling/{bwb}/versies` | Alle versies met geldigheids- en zichtperiode |
| `GET /api/regeling/{bwb}/historie?pad=` | Historie van één artikel of onderdeel |
| `GET /api/regeling/{bwb}/xml?label=` | Het originele bronbestand |
| `GET /api/status`, `GET /api/health` | Status; health geeft 503 bij verouderde of mislukte sync (voor uptime-monitoring) |
| `POST /api/sync?kind=delta\|full` | Handmatige sync (`Authorization: Bearer $ADMIN_TOKEN`) |

## Hoe versies werken

Een BWB-versie heeft een label `JJJJ-MM-DD_N`:

- **Geldigheidsperiode** (`datum_inwerkingtreding` t/m `einddatum`): wanneer de tekst gold.
- **Zichtperiode** (`zichtdatum_start` t/m `zichtdatum_eind`): wanneer KOOP deze publicatie toonde. Bij een
  correctie publiceert KOOP voor dezelfde geldigheidsperiode een nieuw volgnummer (`_1`, `_2`).

Standaard toont de app per geldigheidsperiode de publicatie die nu zichtbaar is. Eerdere publicaties blijven
bekijkbaar en zijn gelabeld als „Eerdere publicatie”.

Toekomstige versies verschijnen pas als KOOP ze in het BWB plaatst. wetten.overheid.nl kan al eerder melden dat
er een wijziging is voorzien; die aankondiging zit niet in de toestand-XML.

## Beperkingen

- De wetstechnische informatie (WTI-bestanden, bij grote wetten tientallen MB per dag) wordt niet gebruikt.
  Aangekondigde wijzigingen zonder toestand verschijnen dus niet.
- Afbeeldingen (bv. verkeersborden in het RVV 1990) worden rechtstreeks uit de KOOP-repository geladen.
- De zoekindex is per tekstfragment; een zoekopdracht vindt woorden binnen één artikel, niet over artikelen heen.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
python -m tests.demo_server      # demo met nep-BWB op http://127.0.0.1:8765
```

De fixtures zijn letterlijk overgenomen uit echte KOOP-responsen (december 2026): een SRU-respons, het manifest
van BWBR0052939 (met ingetrokken versies), de toestand-XML van BWBR0052939 (meta-data ingekort) en een fragment
van het Wetboek van Strafrecht met de bijbehorende HTML van wetten.overheid.nl en de bot-challengepagina.
De nep-server in `tests/conftest.py` simuleert historische, herziene, ingetrokken en toekomstige versies.
