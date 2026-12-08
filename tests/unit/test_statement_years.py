"""get_financial_statement with split_by='year': several years in one call, one value per year."""

from decimal import Decimal
from pathlib import Path

from test_company_tools import answer, call, error

from lastro.domain.accounts import Selection
from lastro.domain.statements import Account, Statement
from lastro.mcp_server.company_tools import _account_rows

TWO_YEARS = {"company": "PETR4", "start": "2023-01-01", "end": "2024-12-31", "split_by": "year"}


def test_each_year_gets_its_own_value(database: Path) -> None:
    content = answer(call(database, "get_financial_statement", statement="income_statement", **TWO_YEARS))
    data = content["data"]
    assert data["periods"] == [
        {"start": "2023-01-01", "end": "2023-12-31"},
        {"start": "2024-01-01", "end": "2024-12-31"},
    ]
    revenue = next(a for a in data["accounts"] if a["code"] == "3.01")
    assert revenue["values"][1] == 490_829_000_000
    assert revenue["values"][0] and revenue["values"][0] != revenue["values"][1]
    assert {s["period_end"] for s in content["provenance"]} == {"2023-12-31", "2024-12-31"}


def test_the_same_years_in_one_call_match_one_call_per_year(database: Path) -> None:
    together = answer(call(database, "get_financial_statement", statement="income_statement", **TWO_YEARS))
    one = answer(
        call(
            database,
            "get_financial_statement",
            company="PETR4",
            statement="income_statement",
            start="2023-01-01",
            end="2023-12-31",
        )
    )
    assert {a["code"]: a["values"][0] for a in together["data"]["accounts"] if a["values"][0] is not None} == {
        a["code"]: a["values"][0] for a in one["data"]["accounts"]
    }


def test_a_balance_sheet_by_year_is_each_year_end(database: Path) -> None:
    content = answer(call(database, "get_financial_statement", statement="balance_sheet", max_depth=1, **TWO_YEARS))
    assert [p["end"] for p in content["data"]["periods"]] == ["2023-12-31", "2024-12-31"]
    assert all(p["start"] is None for p in content["data"]["periods"])
    [assets] = content["data"]["accounts"]
    assert None not in assets["values"]


def test_a_year_without_a_filing_is_null_and_named(database: Path) -> None:
    arguments = {**TWO_YEARS, "start": "2021-01-01"}
    content = answer(call(database, "get_financial_statement", statement="income_statement", **arguments))
    revenue = next(a for a in content["data"]["accounts"] if a["code"] == "3.01")
    assert revenue["values"][:2] == [None, None]
    assert any(w["message"].startswith("Not filed for 2021, 2022") for w in content["warnings"])


def test_years_need_a_start(database: Path) -> None:
    message = error(
        call(
            database,
            "get_financial_statement",
            company="PETR4",
            statement="balance_sheet",
            end="2024-12-31",
            split_by="year",
        )
    )
    assert "needs `start`" in message


def test_a_reused_code_never_shares_a_row() -> None:
    def statement(name: str) -> Statement:
        return Statement(accounts=[Account("3.04.09", name, Decimal(1), "BRL")], parts=[], omitted=0)

    rows, _ = _account_rows([statement("Outras despesas"), statement("Impairment")], Selection(), 6, True)
    assert [(r.name, r.values) for r in rows] == [("Impairment", [None, 1]), ("Outras despesas", [1, None])]
