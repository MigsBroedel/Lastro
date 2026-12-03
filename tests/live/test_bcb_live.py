"""Calls the real BCB API. Run with: uv run pytest -m live"""

from datetime import date

import httpx2
import pytest

from lastro.connectors.bcb import fetch_series
from lastro.domain.macro import CATALOG, SeriesAlias

pytestmark = pytest.mark.live


@pytest.mark.parametrize("alias", CATALOG)
def test_series_still_exists(alias: SeriesAlias) -> None:
    with httpx2.Client(timeout=30) as http:
        [chunk] = fetch_series(http, CATALOG[alias].sgs_code, date(2024, 1, 1), date(2024, 12, 31))
    assert len(chunk.observations) >= 12
