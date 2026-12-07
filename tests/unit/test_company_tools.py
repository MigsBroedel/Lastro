"""The company tools as an MCP client sees them, on the small test database."""

from pathlib import Path
from typing import Any

import anyio
import httpx2
import pytest
from mcp import Client
from mcp_types import CallToolResult

from lastro.mcp_server.server import create_server

YEAR_2024 = {"start": "2024-01-01", "end": "2024-12-31"}


def call(database: Path, tool: str, **arguments: Any) -> CallToolResult:
    async def run() -> CallToolResult:
        async with Client(create_server(httpx2.Client(), database)) as client:
            return await client.call_tool(tool, arguments)

    return anyio.run(run)


def answer(result: CallToolResult) -> dict[str, Any]:
    assert not result.is_error, result.content
    assert result.structured_content
    return result.structured_content


def error(result: CallToolResult) -> str:
    assert result.is_error
    return "".join(getattr(block, "text", "") for block in result.content)


@pytest.mark.parametrize("query", ["PETR4", "petr3", "33.000.167/0001-01", "33000167", "9512", "petroleo brasileiro"])
def test_company_is_found_by_any_identifier(database: Path, query: str) -> None:
    [company] = answer(call(database, "search_companies", query=query))["data"]
    assert company["company_id"] == "cnpj:33000167"
    assert company["tickers"] == ["PETR3", "PETR4"]


def test_company_missing_from_the_registry_is_still_found(database: Path) -> None:
    [company] = answer(call(database, "search_companies", query="jalles machado"))["data"]
    assert company["is_active"] is None


def test_text_that_is_not_a_ticker_is_ignored(database: Path) -> None:
    assert answer(call(database, "search_companies", query="NÃO HÁ"))["data"] == []


def test_filings_are_listed_newest_first(database: Path) -> None:
    filings = answer(call(database, "list_filings", company="PETR4"))["data"]["filings"]
    assert [(f["kind"], f["reference_date"]) for f in filings[:2]] == [("DFP", "2024-12-31"), ("ITR", "2024-09-30")]


def test_statement_cites_the_filing_it_came_from(database: Path) -> None:
    arguments = {"company": "PETR4", "statement": "income_statement", **YEAR_2024}
    content = answer(call(database, "get_financial_statement", **arguments))
    revenue = next(a for a in content["data"]["accounts"] if a["code"] == "3.01")
    assert (revenue["values"], revenue["unit"]) == ([490_829_000_000], "BRL")
    [source] = content["provenance"]
    assert source["dataset"] == "DFP 2024-12-31"
    assert "rad.cvm.gov.br" in source["filing_url"]


def test_calculated_quarter_says_how_it_was_calculated(database: Path) -> None:
    arguments = {"company": "PETR4", "statement": "income_statement", "start": "2024-10-01", "end": "2024-12-31"}
    content = answer(call(database, "get_financial_statement", **arguments))
    assert content["warnings"][0]["code"] == "derived_value"
    assert "- (2024-01-01 to 2024-09-30)" in content["warnings"][0]["message"]
    assert len(content["provenance"]) == 2


def test_balance_sheet_takes_one_date(database: Path) -> None:
    arguments = {"company": "PETR4", "statement": "balance_sheet", "end": "2024-12-31", "max_depth": 1}
    [assets] = answer(call(database, "get_financial_statement", **arguments))["data"]["accounts"]
    assert assets["name"] == "Ativo Total"


def test_conflicting_accounts_are_named(database: Path) -> None:
    arguments = {"company": "027707", "statement": "income_statement", "start": "2023-01-01", "end": "2023-12-31"}
    [warning] = answer(call(database, "get_financial_statement", **arguments))["warnings"]
    assert warning["code"] == "partial_data" and "3.02" in warning["message"]


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ({"company": "PETR4", "statement": "income_statement", "end": "2024-12-31"}, "needs `start`"),
        ({"company": "XPTO9", "statement": "balance_sheet", "end": "2024-12-31"}, "search_companies"),
        ({"company": "banco", "statement": "balance_sheet", "end": "2024-12-31"}, "BBAS3"),
        ({"company": "PETR4", "statement": "balance_sheet", "end": "2024-12-30"}, "Latest filed: 2024-12-31"),
        (
            {"company": "PETR4", "statement": "balance_sheet", "end": "2024-12-31", "basis": "individual"},
            "consolidated",
        ),
    ],
)
def test_errors_tell_the_model_what_to_do(database: Path, arguments: dict[str, Any], expected: str) -> None:
    assert expected in error(call(database, "get_financial_statement", **arguments))


def test_missing_database_explains_how_to_create_it(tmp_path: Path) -> None:
    assert "lastro-ingest" in error(call(tmp_path / "none.duckdb", "search_companies", query="PETR4"))


def test_delisted_company_has_no_current_ticker(database: Path) -> None:
    # Cielo's forms since 2024 leave the ticker empty.
    [company] = answer(call(database, "search_companies", query="CIEL3"))["data"]
    assert (company["tickers"], company["former_tickers"]) == ([], ["CIEL3"])


def test_search_cites_the_registry_and_the_form_with_the_tickers(database: Path) -> None:
    sources = answer(call(database, "search_companies", query="PETR4"))["provenance"]
    assert [s["dataset"] for s in sources] == ["Company registry", "Registration forms: securities and tickers 2024"]


def test_filings_cite_the_filing_indexes(database: Path) -> None:
    sources = answer(call(database, "list_filings", company="PETR4"))["provenance"]
    assert {s["dataset"] for s in sources} == {"Index of annual filings 2024", "Index of quarterly filings 2024"}
    assert all(s["url"].endswith("_2024.zip") for s in sources)


def test_period_only_filed_as_a_comparative_suggests_the_latest_view(database: Path) -> None:
    arguments = {"company": "PETR4", "statement": "income_statement", "start": "2023-01-01", "end": "2023-12-31"}
    assert answer(call(database, "get_financial_statement", **arguments))["data"]["accounts"]
    assert "view='latest'" in error(call(database, "get_financial_statement", view="as_reported", **arguments))


def test_disclosures_are_listed_newest_first_with_links(database: Path) -> None:
    content = answer(call(database, "list_disclosures", company="PETR4", limit=100))
    disclosures = content["data"]["disclosures"]
    assert len(disclosures) == 100
    dates = [d["received_at"] for d in disclosures]
    assert dates == sorted(dates, reverse=True)
    assert all(d["url"].startswith("https://www.rad.cvm.gov.br/") for d in disclosures)
    assert [s["dataset"] for s in content["provenance"]] == ["Index of disclosures (IPE) 2024"]


def test_disclosures_can_be_filtered_by_words_and_dates(database: Path) -> None:
    arguments = {"company": "PETR4", "text": "fato relevante", "limit": 100}
    facts = answer(call(database, "list_disclosures", **arguments))["data"]["disclosures"]
    assert facts and {d["category"] for d in facts} == {"Fato Relevante"}
    november = answer(call(database, "list_disclosures", start="2024-11-01", end="2024-11-30", **arguments))
    assert [d["received_at"][:7] for d in november["data"]["disclosures"]] == ["2024-11"] * 6
