"""Gedeelde HTTP-client met retries. In tests wordt een httpx.MockTransport ingeprikt."""
from __future__ import annotations

import logging
import time

import httpx

from ..config import settings

log = logging.getLogger(__name__)

_transport: httpx.BaseTransport | None = None
_sleep = time.sleep


def set_transport(transport: httpx.BaseTransport | None, *, no_sleep: bool = False) -> None:
    """Voor tests: vervang het netwerk door een nep-transport."""
    global _transport, _sleep
    _transport = transport
    _sleep = (lambda s: None) if no_sleep else time.sleep


def sleep(seconds: float) -> None:
    _sleep(seconds)


def client() -> httpx.Client:
    return httpx.Client(
        timeout=settings.http_timeout,
        headers={"User-Agent": settings.full_user_agent},
        follow_redirects=True,
        transport=_transport,
    )


class FetchError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def get(url: str, *, params: dict | None = None, accept: str | None = None,
        retries: int = 4, http: httpx.Client | None = None,
        headers: dict | None = None) -> httpx.Response:
    """GET met exponentiële backoff bij netwerkfouten, 429 en 5xx.

    Andere 4xx-fouten worden direct teruggegeven: opnieuw proberen helpt dan niet.
    Een 304 (bij `If-None-Match`) is geen fout en komt gewoon terug.
    """
    headers = {**(headers or {}), **({"Accept": accept} if accept else {})}
    own = http is None
    c = http or client()
    try:
        delay = 2.0
        for attempt in range(retries + 1):
            try:
                r = c.get(url, params=params, headers=headers)
            except httpx.TransportError as e:
                err = FetchError(f"Netwerkfout voor {url}: {e}")
            else:
                if r.status_code < 400:
                    return r
                err = FetchError(f"HTTP {r.status_code} voor {r.url}", r.status_code)
                if r.status_code != 429 and r.status_code < 500:
                    raise err
            if attempt == retries:
                raise err
            log.warning("Poging %s mislukt (%s), opnieuw over %.0fs", attempt + 1, err, delay)
            sleep(delay)
            delay *= 2
        raise AssertionError("onbereikbaar")
    finally:
        if own:
            c.close()
