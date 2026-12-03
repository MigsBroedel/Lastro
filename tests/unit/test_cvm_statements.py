"""Tests on real CVM rows. See tests/fixtures/cvm/README.md for what each company covers."""

from collections.abc import Callable
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from lastro.domain.statements import (
    Concept,
    as_reported,
    select_concept,
    select_revenue,
    statement_for_period,
    value_for_period,
)
from lastro.storage.cvm import Company, StatementLine, statement_lines

FIXTURES = Path(__file__).parents[1] / "fixtures" / "cvm"
PETROBRAS, BANCO_DO_BRASIL, BANCO_NACIONAL = "009512", "001023", "001350"
BB_SEGURIDADE, CPX, CELPAR, JALLES, AUTOMOB = "023159", "027839", "016675", "025496", "027707"

Of = Callable[..., list[StatementLine]]


@pytest.fixture
def of(connection: duckdb.DuckDBPyConnection) -> Of:
    """Consolidated lines of some companies: income statement unless told otherwise."""

    def lines(*cvm_codes: str, group: str = "3") -> list[StatementLine]:
        company = Company("", "", "", None, None, None, list(cvm_codes), [], [])
        return statement_lines(connection, company, "consolidated", [group])

    return lines


def account(lines: list[StatementLine], code: str) -> list[StatementLine]:
    return [line for line in lines if line.account_code == code]


def test_repeated_rows_are_kept_once(of: Of) -> None:
    raw = (FIXTURES / "dfp_DRE_con_2024.csv").read_text(encoding="latin-1").splitlines()
    assert sum(f";{CPX};" in row and ";3.01;" in row for row in raw) == 4
    assert len(account(of(CPX), "3.01")) == 2  # current and previous year


def test_conflicting_rows_are_reported_and_never_chosen(connection: duckdb.DuckDBPyConnection, of: Of) -> None:
    query = "SELECT candidates FROM statement_conflict WHERE cd_cvm = ? AND account_code = '3.02' AND period_end = ?"
    [(candidates,)] = connection.execute(query, [AUTOMOB, date(2023, 12, 31)]).fetchall()
    assert set(candidates) == {Decimal(-2411531000), Decimal(-2144531000)}
    assert account(of(AUTOMOB), "3.02") == []
    assert account(of(AUTOMOB), "3.01") != []


def test_scale_applies_to_money_but_not_to_earnings_per_share(of: Of) -> None:
    lines = of(PETROBRAS)
    revenue = account(lines, "3.01")
    assert Decimal(490_829_000_000) in {line.value for line in revenue}
    eps = account(lines, "3.99.01.01")
    assert (Decimal("2.84"), "BRL_per_share") in {(line.value, line.unit) for line in eps}
    assert account(lines, "3.99") == []  # a heading, not "EPS = 0"


def test_unit_scale_is_not_multiplied(of: Of) -> None:
    raw = (FIXTURES / "dfp_DRE_con_2024.csv").read_text(encoding="latin-1").splitlines()
    row = next(row.split(";") for row in raw if f";{CELPAR};" in row and ";3.11;" in row)
    assert row[7] == "UNIDADE"
    values = {line.value for line in account(of(CELPAR), "3.11")}
    assert Decimal(row[13]) in values


@pytest.mark.parametrize(
    ("company", "code"),
    [(PETROBRAS, "3.11"), (BANCO_DO_BRASIL, "3.11"), (BANCO_NACIONAL, "3.09"), (BB_SEGURIDADE, "3.13")],
)
def test_net_income_is_found_in_every_sector(of: Of, company: str, code: str) -> None:
    lines = select_concept(of(company), Concept.NET_INCOME)
    assert {line.account_code for line in lines} == {code}


def test_banks_have_no_comparable_revenue(of: Of) -> None:
    assert select_revenue(of(BANCO_DO_BRASIL)) == []


def test_quarter_and_year_to_date_are_not_confused(of: Of) -> None:
    revenue = select_revenue(of(PETROBRAS))
    quarter = value_for_period(revenue, date(2024, 4, 1), date(2024, 6, 30))
    half = value_for_period(revenue, date(2024, 1, 1), date(2024, 6, 30))
    assert quarter and quarter.value == 122_258_000_000 and not quarter.is_derived
    assert half and half.value == 239_979_000_000


def test_fourth_quarter_is_derived(of: Of) -> None:
    revenue = select_revenue(of(PETROBRAS))
    result = value_for_period(revenue, date(2024, 10, 1), date(2024, 12, 31))
    assert result and result.value == 121_268_000_000 and result.is_derived


def test_second_quarter_cash_flow_is_derived(of: Of) -> None:
    cash = account(of(PETROBRAS, group="6"), "6.01")
    result = value_for_period(cash, date(2024, 4, 1), date(2024, 6, 30))
    assert result and result.value == 93_651_000_000 - 46_481_000_000


def test_companies_with_different_fiscal_years_are_compared_over_the_same_dates(of: Of) -> None:
    window = date(2024, 1, 1), date(2024, 12, 31)
    december = value_for_period(select_revenue(of(PETROBRAS)), *window)
    march = value_for_period(select_revenue(of(JALLES)), *window)
    assert december and march
    assert (december.start, december.end) == (march.start, march.end) == window
    # Year to March 2024, minus Apr-Dec 2023, plus Apr-Dec 2024.
    assert march.value == (1_909_528 - 1_406_851 + 1_684_321) * 1000


def test_unknown_period_returns_nothing(of: Of) -> None:
    revenue = select_revenue(of(PETROBRAS))
    assert value_for_period(revenue, date(2024, 1, 1), date(2024, 1, 31)) is None


def test_earnings_per_share_is_never_derived(of: Of) -> None:
    eps = account(of(PETROBRAS), "3.99.01.01")
    assert value_for_period(eps, date(2024, 10, 1), date(2024, 12, 31)) is None


def test_mixed_companies_are_rejected(of: Of) -> None:
    with pytest.raises(ValueError, match="mix"):
        value_for_period(select_revenue(of(PETROBRAS, JALLES)), date(2024, 1, 1), date(2024, 12, 31))


def test_statement_combines_only_accounts_with_the_same_code_and_name(of: Of) -> None:
    quarter = statement_for_period(of(PETROBRAS), date(2024, 10, 1), date(2024, 12, 31))
    assert quarter
    values = {account.name: account.value for account in quarter.accounts}
    assert values["Receita de Venda de Bens e/ou Serviços"] == 121_268_000_000
    assert {account.unit for account in quarter.accounts} == {"BRL"}


def test_later_filing_replaces_the_original_value(of: Of) -> None:
    year = date(2024, 1, 1), date(2024, 12, 31)
    original = [line for line in account(of(PETROBRAS), "3.01") if (line.period_start, line.period_end) == year]
    corrected = [replace(line, reference_date=date(2025, 12, 31), value=Decimal(1)) for line in original]
    latest = value_for_period(original + corrected, *year)
    first = value_for_period(as_reported(original + corrected), *year)
    assert latest and latest.value == 1
    assert first and first.value == 490_829_000_000
