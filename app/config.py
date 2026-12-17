"""Configuratie via omgevingsvariabelen (zie .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Amsterdam")

SRU_URL = "https://zoekservice.overheid.nl/sru/Search"
REPO_URL = "https://repository.officiele-overheidspublicaties.nl/bwb"
WETTEN_URL = "https://wetten.overheid.nl"
BEKENDMAKINGEN_URL = "https://zoek.officielebekendmakingen.nl"


def _load_dotenv(path: Path = Path(".env")) -> None:
    """Minimale .env-lader (ook zonder Docker). Bestaande omgevingsvariabelen winnen."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()


def _num(name: str, default, cast=int):
    raw = os.getenv(name, "").strip()
    return cast(raw) if raw else default


def _list(value: str) -> list[str]:
    return [v.strip() for v in value.replace("\n", ",").split(",") if v.strip()]


def _bool(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "ja", "yes", "on"}


# Wetboeken op de homepage, in volgorde van belang voor de politie (BWB-id's geverifieerd
# via SRU, december 2026). Afkortingen zijn de gangbare; omschrijvingen zijn eigen tekst.
POLITIE_WETTEN = [
    ("BWBR0001854", "Sr", "Wetboek van Strafrecht", "Strafbare feiten, straffen en maatregelen"),
    ("BWBR0001903", "Sv", "Wetboek van Strafvordering", "Opsporing, dwangmiddelen en het strafproces"),
    ("BWBR0006622", "WVW 1994", "Wegenverkeerswet 1994", "Rijbewijs, rijden onder invloed, verkeersmisdrijven"),
    ("BWBR0004825", "RVV 1990", "Reglement verkeersregels en verkeerstekens 1990", "Verkeersregels en verkeersborden"),
    ("BWBR0001941", "Opw", "Opiumwet", "Harddrugs, softdrugs en verboden handelingen"),
    ("BWBR0008804", "WWM", "Wet wapens en munitie", "Wapens, munitie en vergunningen"),
    ("CVDR11313", "APV Den Haag", "Algemene plaatselijke verordening voor de gemeente Den Haag", "Openbare orde, overlast en evenementen in Den Haag (gemeentelijk)"),
    ("BWBR0031788", "Pw 2012", "Politiewet 2012", "Taak, organisatie en bevoegdheden van de politie"),
    ("BWBR0006589", "Ambtsinstructie", "Ambtsinstructie voor de politie, de Koninklijke marechaussee en andere opsporingsambtenaren", "Geweldgebruik, boeien en fouilleren"),
    ("BWBR0006297", "WID", "Wet op de identificatieplicht", "Identificatieplicht en geldige documenten"),
    ("BWBR0004581", "Wahv", "Wet administratiefrechtelijke handhaving verkeersvoorschriften", "Verkeersboetes (Mulder)"),
    ("BWBR0006763", "Awbi", "Algemene wet op het binnentreden", "Binnentreden van woningen"),
    ("BWBR0038936", "BADGV", "Besluit alcohol, drugs en geneesmiddelen in het verkeer", "Grenswaarden alcohol, drugs en geneesmiddelen in het verkeer"),
    ("BWBR0039687", "RADGV", "Regeling alcohol, drugs en geneesmiddelen in het verkeer", "Uitvoering van blaas-, speeksel- en bloedonderzoek"),
    ("BWBR0030613", "RMRG 2011", "Regeling maatregelen rijvaardigheid en geschiktheid 2011", "Onderzoek naar rijvaardigheid of geschiktheid, EMA en LEMA"),
    ("BWBR0008074", "Rr", "Reglement rijbewijzen", "Rijbewijscategorieën, examens, geldigheid en ongeldigverklaring"),
    ("BWBR0011362", "REG 2000", "Regeling eisen geschiktheid 2000", "Medische eisen om een motorrijtuig te mogen besturen"),
    ("BWBR0002458", "Alcoholwet", "Alcoholwet", "Verkoop en schenken van alcohol"),
    ("BWBR0024649", "Wth", "Wet tijdelijk huisverbod", "Tijdelijk huisverbod bij huiselijk geweld"),
    ("BWBR0040635", "Wvggz", "Wet verplichte geestelijke gezondheidszorg", "Crisismaatregel, zorgmachtiging en verplichte zorg"),
    ("BWBR0034925", "Jw", "Jeugdwet", "Jeugdhulp, jeugdbescherming en jeugdreclassering"),
    ("BWBR0030250", "Wet dieren", "Wet dieren", "Dierenwelzijn, dierenmishandeling en verwaarlozing"),
    ("BWBR0022463", "Wpg", "Wet politiegegevens", "Verwerken van politiegegevens"),
    ("BWBR0040940", "UAVG", "Uitvoeringswet Algemene verordening gegevensbescherming", "Nederlandse aanvulling op de AVG (niet voor politiegegevens: zie Wpg)"),
    ("BWBR0011823", "Vw 2000", "Vreemdelingenwet 2000", "Toezicht op vreemdelingen"),
    ("BWBR0002063", "WED", "Wet op de economische delicten", "Economische delicten"),
    ("BWBR0014194", "Wjsg", "Wet justitiële en strafvorderlijke gegevens", "Justitiële en strafvorderlijke gegevens"),
    ("BWBR0005537", "Awb", "Algemene wet bestuursrecht", "Algemeen bestuursrecht"),
    ("BWBR0005416", "Gemw", "Gemeentewet", "Gemeente, burgemeester en openbare orde"),
    ("BWBR0001840", "Gw", "Grondwet", "Grondrechten en staatsinrichting"),
]
# APV's van alle gemeenten in de politie-eenheid Den Haag (Haaglanden en Hollands Midden).
# Op de homepage één kaart "APV"; de gemeente kies je op de APV-pagina (per apparaat bewaard).
# CVDR-id's van de geldende APV, gecontroleerd op lokaleregelgeving.overheid.nl (december 2026).
# Stelt een gemeente een nieuwe APV vast (nieuw CVDR-id), dan wordt de oude hier 'ingetrokken'
# getoond; vervang dan het id.
APV_DEFAULT = "CVDR11313"
APV_GEMEENTEN = [
    ("CVDR733345", "Alphen aan den Rijn"),
    ("CVDR436906", "Bodegraven-Reeuwijk"),
    ("CVDR185002", "Delft"),
    ("CVDR11313", "Den Haag"),
    ("CVDR738422", "Gouda"),
    ("CVDR710712", "Hillegom"),
    ("CVDR153405", "Kaag en Braassem"),
    ("CVDR333496", "Katwijk"),
    ("CVDR759616", "Krimpenerwaard"),
    ("CVDR645899", "Leiden"),
    ("CVDR647349", "Leiderdorp"),
    ("CVDR33359", "Leidschendam-Voorburg"),
    ("CVDR712438", "Lisse"),
    ("CVDR769179", "Midden-Delfland"),  # stelt elk jaar een nieuwe APV vast (nieuw id)
    ("CVDR224536", "Nieuwkoop"),
    ("CVDR648196", "Noordwijk"),
    ("CVDR669577", "Oegstgeest"),
    ("CVDR602413", "Pijnacker-Nootdorp"),
    ("CVDR728359", "Rijswijk"),
    ("CVDR710710", "Teylingen"),
    ("CVDR640781", "Voorschoten"),
    ("CVDR654493", "Waddinxveen"),
    ("CVDR725819", "Wassenaar"),
    ("CVDR631146", "Westland"),
    ("CVDR129535", "Zoetermeer"),
    ("CVDR642453", "Zoeterwoude"),
    ("CVDR386407", "Zuidplas"),
]
WET_INFO = {b: {"afkorting": a, "officiele_naam": n, "omschrijving": o, "prioriteit": i}
            for i, (b, a, n, o) in enumerate(POLITIE_WETTEN)}
_apv_prio = WET_INFO[APV_DEFAULT]["prioriteit"]
WET_INFO[APV_DEFAULT].update(groep="apv", gemeente="Den Haag")
for _id, _gem in APV_GEMEENTEN:
    if _id not in WET_INFO:
        WET_INFO[_id] = {"afkorting": f"APV {_gem}", "officiele_naam": f"Algemene plaatselijke verordening {_gem}",
                         "omschrijving": f"Openbare orde, overlast en evenementen in {_gem} (gemeentelijk)",
                         "prioriteit": _apv_prio, "groep": "apv", "gemeente": _gem}

# Standaardselectie als BWB_SCOPE niet gezet is. Kies "all" voor het hele BWB
# (ca. 150.000 toestanden; reken op tientallen GB en een lange eerste sync).
DEFAULT_SCOPE = list(WET_INFO)


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("DATA_DIR", "./data")))
    scope: list[str] | str = field(
        default_factory=lambda: (
            "all" if os.getenv("BWB_SCOPE", "").strip().lower() == "all"
            else (_list(os.getenv("BWB_SCOPE", "")) or DEFAULT_SCOPE)
        )
    )
    # Dagelijkse sync (lokale tijd Europe/Amsterdam), formaat HH:MM
    sync_time: str = field(default_factory=lambda: os.getenv("SYNC_TIME", "").strip() or "05:40")
    run_scheduler: bool = field(default_factory=lambda: _bool(os.getenv("RUN_SCHEDULER", "1")))
    # Waarschuwen als de laatste geslaagde sync ouder is dan dit aantal uren
    stale_after_hours: int = field(default_factory=lambda: _num("STALE_AFTER_HOURS", 30))
    # Overlap bij delta-sync (dagen) om gemiste wijzigingen op te vangen
    delta_overlap_days: int = field(default_factory=lambda: _num("DELTA_OVERLAP_DAYS", 3))
    # Elke N dagen alle manifesten binnen scope opnieuw controleren
    full_reconcile_days: int = field(default_factory=lambda: _num("FULL_RECONCILE_DAYS", 7))

    # HTTP
    user_agent: str = field(default_factory=lambda: os.getenv(
        "USER_AGENT", "wetgeving-app/1.0 (zelf-gehoste BWB-viewer; contact: zie CONTACT_EMAIL)"))
    contact_email: str = field(default_factory=lambda: os.getenv("CONTACT_EMAIL", ""))
    http_timeout: float = field(default_factory=lambda: _num("HTTP_TIMEOUT", 60, float))
    download_concurrency: int = field(default_factory=lambda: _num("DOWNLOAD_CONCURRENCY", 4))

    # Steekproef tegen wetten.overheid.nl
    sample_size: int = field(default_factory=lambda: _num("SAMPLE_SIZE", 5))
    sample_crawl_delay: float = field(default_factory=lambda: _num("SAMPLE_CRAWL_DELAY", 30, float))
    # Pas vanaf zoveel afwijkingen (7 dagen) geldt de steekproef als probleem
    afwijking_drempel: int = field(default_factory=lambda: _num("AFWIJKING_DREMPEL", 2))
    sample_enabled: bool = field(default_factory=lambda: _bool(os.getenv("SAMPLE_ENABLED", "1")))
    # Per run zoveel al opgeslagen versies opnieuw downloaden en met de lokale kopie vergelijken
    redownload_sample: int = field(default_factory=lambda: _num("REDOWNLOAD_SAMPLE", 3))

    # Waarschuwingen
    alert_webhook_url: str = field(default_factory=lambda: os.getenv("ALERT_WEBHOOK_URL", ""))
    smtp_host: str = field(default_factory=lambda: os.getenv("SMTP_HOST", ""))
    smtp_port: int = field(default_factory=lambda: _num("SMTP_PORT", 587))
    smtp_user: str = field(default_factory=lambda: os.getenv("SMTP_USER", ""))
    smtp_password: str = field(default_factory=lambda: os.getenv("SMTP_PASSWORD", ""))
    alert_email_to: str = field(default_factory=lambda: os.getenv("ALERT_EMAIL_TO", ""))
    alert_email_from: str = field(default_factory=lambda: os.getenv("ALERT_EMAIL_FROM", ""))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "wetgeving.sqlite3"

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def full_user_agent(self) -> str:
        if self.contact_email and "CONTACT_EMAIL" in self.user_agent:
            return self.user_agent.replace("zie CONTACT_EMAIL", self.contact_email)
        return self.user_agent


def today() -> date:
    """Vandaag in Nederlandse tijd (bepaalt wat 'geldend' en 'toekomstig' is).
    APP_TODAY=JJJJ-MM-DD overschrijft dit (voor tests en demo's)."""
    override = os.getenv("APP_TODAY")
    if override:
        return date.fromisoformat(override)
    return datetime.now(TZ).date()


def now_iso() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


settings = Settings()
