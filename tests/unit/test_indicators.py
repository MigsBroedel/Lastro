"""Indicator rules, and compare_companies as an MCP client sees it."""

from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import anyio
import httpx2
import pytest
from mcp import Client

from lastro.domain.indicators import Balance, Income, calculate, read_balance, read_income
from lastro.domain.statements import Account
from lastro.mcp_server.server import create_server

YEAR_2025 = {"start": "2025-01-01", "end": "2025-12-31"}
INCOME = Income(False, *map(Decimal, (100, 40, 20, 30, 10)))
BALANCE = Balance(equity=Decimal(50), net_debt=Decimal(60))


def compare(database: Path, companies: list[str], **period: str) -> dict[str, Any]:
    async def run() -> dict[str, Any]:
        async with Client(create_server(httpx2.Client(), database)) as client:
            result = await client.call_tool("compare_companies", {"companies": companies, **period})
            if result.is_error:
                return {"error": "".join(getattr(block, "text", "") for block in result.content)}
            assert result.structured_content
            return result.structured_content

    return anyio.run(run)


def account(code: str, name: str, value: int) -> Account:
    return Account(code, name, Decimal(value), "BRL")


def test_leases_count_as_debt_wherever_they_were_filed(database: Path) -> None:
    content = compare(database, ["004170", "022470"], **YEAR_2025)
    vale, magalu = content["data"]["companies"]
    assert vale["indicators"]["net_debt_to_ebitda"] == 1.25
    assert vale["figures"]["leases_outside_loans"] == 0
    assert magalu["indicators"]["net_debt_to_ebitda"] == 2.03
    assert magalu["figures"]["leases_outside_loans"] == 3_583_872_000


def test_every_company_cites_its_own_filings(database: Path) -> None:
    content = compare(database, ["004170", "022470"], **YEAR_2025)
    vale, magalu = content["data"]["companies"]
    assert vale["source_refs"] and not set(vale["source_refs"]) & set(magalu["source_refs"])
    cited = {*vale["source_refs"], *magalu["source_refs"]}
    assert cited == {source["id"] for source in content["provenance"]}


def test_banks_only_get_comparable_indicators(database: Path) -> None:
    [bank] = compare(database, ["000906"], **YEAR_2025)["data"]["companies"]
    assert set(bank["indicators"]) == {"roe_pct", "net_income_growth_pct"}
    assert "banks" in bank["unavailable"]["net_debt_to_ebitda"]


def test_individual_statements_are_used_when_there_are_no_consolidated_ones(database: Path) -> None:
    [company] = compare(database, ["025097"], **YEAR_2025)["data"]["companies"]
    assert company["basis"] == "individual"
    assert company["indicators"]["net_debt_to_ebitda"] == 8.86


def test_a_quarter_has_no_yearly_indicators(database: Path) -> None:
    [company] = compare(database, ["PETR4"], start="2024-07-01", end="2024-09-30")["data"]["companies"]
    assert "gross_margin_pct" in company["indicators"]
    assert "12-month" in company["unavailable"]["roe_pct"]
    assert "12-month" in company["unavailable"]["net_debt_to_ebitda"]


def test_comparison_fails_if_one_company_lacks_the_period(database: Path) -> None:
    message = compare(database, ["004170", "025496"], **YEAR_2025)["error"]
    assert "JALLES" in message and "VALE" not in message


def test_roe_uses_average_equity_of_the_controlling_shareholders() -> None:
    income = replace(INCOME, owners_income=Decimal(9))
    opening = Balance(equity=Decimal(50), minority_equity=Decimal(10))
    closing = Balance(equity=Decimal(70), minority_equity=Decimal(10))
    assert calculate(income, None, opening, closing, is_year=True)["roe_pct"] == 18


def test_roe_uses_totals_when_net_income_is_not_split() -> None:
    blank = [
        account("3.11", "Lucro/Prejuízo Consolidado do Período", 10),
        account("3.11.01", "Atribuído a Sócios da Empresa Controladora", 0),
        account("3.11.02", "Atribuído a Sócios Não Controladores", 0),
    ]
    income = read_income(blank, [])
    assert income.owners_income is None
    equity = Balance(equity=Decimal(50), minority_equity=Decimal(10))
    assert calculate(income, None, equity, equity, is_year=True)["roe_pct"] == 20


@pytest.mark.parametrize(
    ("income", "balance", "indicator"),
    [
        (INCOME, replace(BALANCE, equity=Decimal(-1)), "roe_pct"),
        (replace(INCOME, ebitda=Decimal(-5)), BALANCE, "net_debt_to_ebitda"),
        (replace(INCOME, revenue=Decimal(0)), BALANCE, "net_margin_pct"),
    ],
)
def test_meaningless_ratios_are_explained_instead(income: Income, balance: Balance, indicator: Any) -> None:
    assert "not positive" in str(calculate(income, None, balance, balance, is_year=True)[indicator])


@pytest.mark.parametrize("filed", [0, 5])
def test_ebitda_needs_plausible_depreciation(filed: int) -> None:
    income = [
        account("3.01", "Receita de Venda de Bens e/ou Serviços", 100),
        account("3.05", "Resultado Antes do Resultado Financeiro e dos Tributos", 20),
    ]
    name = "Depreciação, Amortização e Exaustão"
    assert read_income(income, [account("7.04.01", name, filed)]).ebitda is None
    assert read_income(income, [account("7.04.01", name, -5)]).ebitda == 25


def test_provisions_about_leases_are_not_debt() -> None:
    accounts = [
        account("1.01.01", "Caixa e Equivalentes de Caixa", 10),
        account("1.01.02", "Aplicações Financeiras", 5),
        account("2.01.04", "Empréstimos e Financiamentos", 20),
        account("2.02.01", "Empréstimos e Financiamentos", 30),
        account("2.02.02.02.03", "Passivo de Arrendamento", 7),
        account("2.02.04.02.01", "Provisões Arrendamentos", 100),
        account("2.03", "Patrimônio Líquido Consolidado", 50),
    ]
    assert read_balance(accounts).net_debt == 42


def test_formulas_are_published_as_a_resource(database: Path) -> None:
    async def run() -> str:
        async with Client(create_server(httpx2.Client(), database)) as client:
            result = await client.read_resource("lastro://methodology/indicators")
            return getattr(result.contents[0], "text", "")

    assert "Net debt / EBITDA" in anyio.run(run)


def test_blank_consolidated_statements_give_way_to_individual_ones(database: Path) -> None:
    # TIM files consolidated statements full of zeros next to real individual ones.
    [company] = compare(database, ["024929"], **YEAR_2025)["data"]["companies"]
    assert company["basis"] == "individual"
    assert company["figures"]["revenue"] > 0 and company["figures"]["equity"] > 0


def test_bank_that_changed_layout_keeps_its_net_income(database: Path) -> None:
    # Santander's 2025 annual filing moved net income from 3.09 to 3.11 and renamed it.
    [bank] = compare(database, ["020532"], start="2025-07-01", end="2026-06-30")["data"]["companies"]
    assert bank["figures"]["net_income"] > 0
    assert "banks" in bank["unavailable"]["net_margin_pct"]


def test_company_left_out_for_a_scale_conflict_is_explained(database: Path) -> None:
    message = compare(database, ["023426"], **YEAR_2025)["error"]
    assert "1000 times" in message and "DFP 2025-12-31" in message


def test_restatement_not_yet_complete_is_reported(database: Path) -> None:
    content = compare(database, ["005258"], start="2025-10-01", end="2025-12-31")
    assert any(w["code"] == "restated" and "first filed" in w["message"] for w in content["warnings"])
