"""The macro tool as an MCP client sees it, with the BCB API replaced by recorded responses."""

import json
import logging
from datetime import date, datetime
from pathlib import Path
from typing import Any, get_args

import anyio
import httpx2
import pytest
from mcp import Client
from mcp_types import CallToolResult, Tool

from lastro.domain.macro import CATALOG, SeriesAlias
from lastro.mcp_server.server import create_server

IPCA = (Path(__file__).parents[1] / "fixtures" / "bcb_sgs" / "ipca_433_2024.body").read_bytes()


def call(
    arguments: dict[str, Any], status: int = 200, body: bytes = IPCA
) -> tuple[CallToolResult, list[httpx2.Request]]:
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(status, content=body)

    async def run() -> CallToolResult:
        http = httpx2.Client(transport=httpx2.MockTransport(handler))
        async with Client(create_server(http, Path("unused"))) as client:
            return await client.call_tool("get_macro_series", arguments)

    return anyio.run(run), requests


def text(result: CallToolResult) -> str:
    return "".join(getattr(block, "text", "") for block in result.content)


def test_every_series_is_in_the_catalog() -> None:
    assert set(get_args(SeriesAlias)) == set(CATALOG)


def test_tool_declares_its_contract() -> None:
    async def run() -> list[Tool]:
        async with Client(create_server(httpx2.Client(), Path("unused"))) as client:
            return (await client.list_tools()).tools

    tool = next(tool for tool in anyio.run(run) if tool.name == "get_macro_series")
    assert tool.input_schema["required"] == ["series", "start"]
    assert tool.output_schema and "provenance" in tool.output_schema["required"]
    assert "percent_per_month" in (tool.description or "")


def test_answer_is_separate_from_its_sources() -> None:
    result, _ = call({"series": "ipca_monthly", "start": "2024-01-01", "end": "2024-12-31"})
    content = result.structured_content
    assert content
    assert content["data"]["unit"] == "percent_per_month"
    assert content["data"]["observations"][0] == {"date": "2024-01-01", "value": 0.42}
    assert content["provenance"][0]["dataset"] == "SGS 433"
    assert "bcdata.sgs.433" in content["provenance"][0]["url"]
    assert content["as_of"] == "2024-12-01"
    assert content["warnings"] == []


def test_long_series_keeps_the_latest_values_and_says_so() -> None:
    result, _ = call({"series": "ipca_monthly", "start": "2024-01-01", "end": "2024-12-31", "max_points": 2})
    content = result.structured_content
    assert content
    assert [o["date"] for o in content["data"]["observations"]] == ["2024-11-01", "2024-12-01"]
    assert content["warnings"][0]["code"] == "truncated"


def test_only_sources_of_the_values_shown_are_cited() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        day = request.url.params["dataInicial"]
        return httpx2.Response(200, json=[{"data": day, "valor": "1"}])

    async def run() -> CallToolResult:
        http = httpx2.Client(transport=httpx2.MockTransport(handler))
        async with Client(create_server(http, Path("unused"))) as client:
            arguments = {"series": "cdi_daily", "start": "2010-01-01", "end": "2024-12-31", "max_points": 1}
            return await client.call_tool("get_macro_series", arguments)

    content = anyio.run(run).structured_content
    assert content
    assert [source["period_start"] for source in content["provenance"]] == ["2020-01-01"]


def test_future_dates_are_never_requested() -> None:
    _, [request] = call({"series": "selic_target", "start": "2024-01-01", "end": "2030-01-01"})
    assert datetime.strptime(request.url.params["dataFinal"], "%d/%m/%Y").date() <= date.today()


def test_empty_period_is_explained() -> None:
    body = b'{"erro":{"detail":"Value(s) not found"}}'
    result, _ = call({"series": "ipca_monthly", "start": "2024-01-01", "end": "2024-01-31"}, 404, body)
    assert result.structured_content and result.structured_content["warnings"][0]["code"] == "partial_data"


@pytest.mark.parametrize(
    ("arguments", "status", "expected"),
    [
        ({"series": "ipca", "start": "2024-01-01"}, 200, "ipca_monthly"),
        ({"series": "usd_brl", "start": "2024-02-01", "end": "2024-01-01"}, 200, "must not be after"),
        ({"series": "usd_brl", "start": "2024-01-01", "end": "2024-01-31"}, 400, "source_unavailable"),
    ],
)
def test_errors_tell_the_model_what_to_do(arguments: dict[str, Any], status: int, expected: str) -> None:
    result, _ = call(arguments, status)
    assert result.is_error
    assert expected in text(result)


def test_each_call_is_logged_with_its_trace_id(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="lastro.tools"):
        result, _ = call({"series": "ipca_monthly", "start": "2024-01-01", "end": "2024-12-31"})
    [record] = [json.loads(r.message) for r in caplog.records if r.name == "lastro.tools"]
    assert result.structured_content and record["trace_id"] == result.structured_content["trace_id"]
    assert record["values"] == 12


def daily(values: dict[str, str]) -> bytes:
    """A BCB response with these values, keyed by ISO date."""
    rows = [{"data": date.fromisoformat(day).strftime("%d/%m/%Y"), "valor": value} for day, value in values.items()]
    return json.dumps(rows).encode()


DOLLAR = daily({"2023-12-28": "4.8607", "2023-12-29": "4.8413", "2024-06-03": "5.2", "2024-12-31": "6.1923"})


def test_grouping_by_year_keeps_the_last_value_and_its_day() -> None:
    arguments = {"series": "usd_brl", "start": "2023-12-01", "end": "2024-12-31", "group_by": "year"}
    content = call(arguments, body=DOLLAR)[0].structured_content
    assert content and content["data"]["observations"] is None
    assert content["data"]["periods"] == [
        {"period": "2023", "value": 4.8413, "observed_on": "2023-12-29", "points": 2, "partial": True},
        {"period": "2024", "value": 6.1923, "observed_on": "2024-12-31", "points": 2, "partial": False},
    ]


def test_grouping_can_average_the_period() -> None:
    arguments = {
        "series": "usd_brl",
        "start": "2024-01-01",
        "end": "2024-12-31",
        "group_by": "year",
        "aggregate": "mean",
    }
    body = daily({"2024-06-03": "5.2", "2024-12-31": "6.1923"})
    [period] = (call(arguments, body=body)[0].structured_content or {})["data"]["periods"]
    assert (period["value"], period["observed_on"], period["points"]) == (5.6962, None, 2)


def test_grouped_periods_are_truncated_like_values() -> None:
    arguments = {"series": "usd_brl", "start": "2023-01-01", "end": "2024-12-31", "group_by": "year", "max_points": 1}
    content = call(arguments, body=DOLLAR)[0].structured_content
    assert content and [p["period"] for p in content["data"]["periods"]] == ["2024"]
    assert content["warnings"][0]["message"].startswith("Showing the latest 1 of 2 periods")


@pytest.mark.parametrize(("series", "hint"), [("ipca_monthly", "ipca_12_months"), ("selic_daily", "selic_target")])
def test_rates_per_day_or_month_are_never_grouped(series: str, hint: str) -> None:
    result, requests = call({"series": series, "start": "2020-01-01", "group_by": "year"})
    assert result.is_error and hint in text(result)
    assert requests == []
