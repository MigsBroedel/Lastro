"""Reads time series from the Central Bank's SGS API. Quirks: docs/spikes/bcb-sgs.md."""

import time
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation

import httpx2

BASE_URL = "https://api.bcb.gov.br/dados/serie/bcdata.sgs"
_ATTEMPTS = 3
_DATE_FORMAT = "%d/%m/%Y"


class SourceUnavailable(Exception):
    """The source did not give a usable answer."""


@dataclass(frozen=True, slots=True)
class Observation:
    date: date
    value: Decimal


@dataclass(frozen=True, slots=True)
class SeriesChunk:
    """One API request and what it returned."""

    url: str
    start: date
    end: date
    retrieved_at: datetime
    observations: list[Observation]


def fetch_series(client: httpx2.Client, code: int, start: date, end: date) -> list[SeriesChunk]:
    """Fetch a whole period. If any request fails, the call fails: no partial series."""
    return [_fetch_chunk(client, code, first, last) for first, last in split_period(start, end)]


def split_period(start: date, end: date) -> list[tuple[date, date]]:
    """Split a period to fit the API's 10-year limit.

    Cuts fall on 31 December because monthly series return the whole month for any day in it:
    a cut inside a month would return that month twice.
    """
    periods: list[tuple[date, date]] = []
    while start <= end:
        last = min(end, date(start.year + 9, 12, 31))
        periods.append((start, last))
        start = date(last.year + 1, 1, 1)
    return periods


def _fetch_chunk(client: httpx2.Client, code: int, start: date, end: date) -> SeriesChunk:
    params = {
        "formato": "json",
        "dataInicial": start.strftime(_DATE_FORMAT),
        "dataFinal": end.strftime(_DATE_FORMAT),
    }
    response = _get(client, f"{BASE_URL}.{code}/dados", params)
    return SeriesChunk(str(response.url), start, end, datetime.now(UTC), _parse(response))


def _get(client: httpx2.Client, url: str, params: dict[str, str]) -> httpx2.Response:
    problem = ""
    for attempt in range(_ATTEMPTS):
        if attempt:
            time.sleep(attempt)
        try:
            response = client.get(url, params=params)
        except httpx2.TransportError as error:
            problem = type(error).__name__
            continue
        if response.status_code != 429 and response.status_code < 500:
            return response
        problem = f"HTTP {response.status_code}"
    raise SourceUnavailable(f"BCB SGS failed after {_ATTEMPTS} attempts: {problem}")


def _parse(response: httpx2.Response) -> list[Observation]:
    # "No data in this period" and "no such series" are both 404; only the body tells them apart.
    if response.status_code == 404 and "Value(s) not found" in response.text:
        return []
    if response.status_code != 200:
        raise SourceUnavailable(f"BCB SGS answered HTTP {response.status_code}: {response.text[:200]}")
    try:
        observations = [
            Observation(datetime.strptime(row["data"], _DATE_FORMAT).date(), Decimal(row["valor"]))
            for row in response.json()
        ]
    except (ValueError, KeyError, TypeError, InvalidOperation) as error:
        raise SourceUnavailable("BCB SGS answered in an unexpected format") from error
    return sorted(observations, key=lambda observation: observation.date)
