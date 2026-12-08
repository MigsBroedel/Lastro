"""Inflation adjustment, with the BCB API replaced by the recorded IPCA of 2024."""

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import anyio
import httpx2
import pytest
from mcp import Client

from lastro.domain.inflation import MissingMonths, MonthlyRate, factor, period_factor
from lastro.mcp_server.server import create_server

IPCA_2024 = (Path(__file__).parents[1] / "fixtures" / "bcb_sgs" / "ipca_433_2024.body").read_bytes()
RATES = [MonthlyRate(date(2024, month, 1), Decimal(1)) for month in range(1, 13)]


def adjust(**arguments: Any) -> dict[str, Any]:
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(200, content=IPCA_2024)

    async def run() -> dict[str, Any]:
        http = httpx2.Client(transport=httpx2.MockTransport(handler))
        async with Client(create_server(http, Path("unused"))) as client:
            result = await client.call_tool("adjust_for_inflation", arguments)
        if result.is_error:
            return {"error": "".join(getattr(block, "text", "") for block in result.content)}
        assert result.structured_content
        return {**result.structured_content, "requests": requests}

    return anyio.run(run)


def test_a_year_of_ipca_matches_the_official_figure() -> None:
    # IBGE: IPCA of 2024 was 4.83%.
    content = adjust(values=[{"date": "2023-12-31", "value": 1000}], base_month="2024-12-01")
    [value] = content["data"]["values"]
    assert round(value["factor"], 4) == 1.0483
    assert value["real"] == round(1000 * value["factor"], 2)


def test_base_month_defaults_to_the_latest_published() -> None:
    content = adjust(values=[{"date": "2024-06-30", "value": 100}])
    assert content["data"]["base_month"] == "2024-12-01"
    assert content["as_of"] == "2024-12-01"


def test_value_in_the_base_month_is_unchanged() -> None:
    [value] = adjust(values=[{"date": "2024-12-31", "value": 100}])["data"]["values"]
    assert (value["factor"], value["real"]) == (1, 100)


def test_cites_the_bcb_series() -> None:
    content = adjust(values=[{"date": "2023-12-31", "value": 100}])
    assert {source["dataset"] for source in content["provenance"]} == {"SGS 433 (IPCA - variação mensal)"}
    assert len(content["provenance"]) == len(content["requests"])


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ({"values": [{"date": "2024-12-31", "value": 1}], "base_month": "2024-06-01"}, "later base_month"),
        ({"values": [{"date": "2024-12-31", "value": 1}], "base_month": "2025-03-01"}, "2025-01"),
        ({"values": [{"period_start": "2024-07-01", "date": "2024-03-31", "value": 1}]}, "after it ends"),
    ],
)
def test_impossible_adjustments_are_explained(arguments: dict[str, Any], expected: str) -> None:
    assert expected in adjust(**arguments)["error"]


def test_only_months_after_the_value_count() -> None:
    assert factor(RATES, date(2024, 10, 1), date(2024, 12, 1)) == Decimal("1.01") ** 2


def test_a_missing_month_is_never_skipped() -> None:
    with pytest.raises(MissingMonths, match="2024-06"):
        factor([rate for rate in RATES if rate.month != date(2024, 6, 1)], date(2024, 1, 1), date(2024, 12, 1))


def test_a_period_total_is_taken_at_its_average_price_level() -> None:
    # 1% a month: with December as 1, October to December are at 1/1.01**2, 1/1.01 and 1.
    average_level = (1 / Decimal("1.01") ** 2 + 1 / Decimal("1.01") + 1) / 3
    result = period_factor(RATES, date(2024, 10, 1), date(2024, 12, 1), date(2024, 12, 1))
    assert result == pytest.approx(1 / average_level)


def test_a_one_month_period_is_the_same_as_a_date() -> None:
    month, base = date(2024, 5, 1), date(2024, 12, 1)
    assert period_factor(RATES, month, month, base) == pytest.approx(factor(RATES, month, base))


def test_a_year_total_differs_from_an_amount_at_its_end() -> None:
    content = adjust(
        values=[{"date": "2024-12-31", "value": 1000}, {"period_start": "2024-01-01", "date": "2024-12-31", "value": 1000}],
        base_month="2024-12-01",
    )
    balance, total = content["data"]["values"]
    assert (balance["real"], balance["period_start"]) == (1000, None)
    # Between no adjustment and the whole year's 4.83%, since the money came in all year long.
    assert 1.015 < total["factor"] < 1.035
    assert total["period_start"] == "2024-01-01"
