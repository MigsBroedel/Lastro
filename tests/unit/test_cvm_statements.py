"""Tests on real CVM rows. See tests/fixtures/cvm/README.md for what each company covers."""

from collections.abc import Callable
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from lastro.domain.indicators import read_income
from lastro.domain.statements import Statement, as_reported, statement_at, statement_for_period
from lastro.storage.cvm import Basis, Company, StatementLine, scale_conflicts, statement_lines

FIXTURES = Path(__file__).parents[1] / "fixtures" / "cvm"
PETROBRAS, BANCO_DO_BRASIL, BANCO_NACIONAL = "009512", "001023", "001350"
BB_SEGURIDADE, CPX, CELPAR, JALLES, AUTOMOB = "023159", "027839", "016675", "025496", "027707"
RAIA, SERENA = "005258", "023426"
YEAR_2024 = date(2024, 1, 1), date(2024, 12, 31)

Of = Callable[..., list[StatementLine]]


@pytest.fixture
def of(connection: duckdb.DuckDBPyConnection) -> Of:
    """Consolidated lines of some companies: income statement unless told otherwise."""

    def lines(*cvm_codes: str, group: str = "3", basis: Basis = "consolidated") -> list[StatementLine]:
        company = Company("", "", "", None, None, None, list(cvm_codes), [], [])
        return statement_lines(connection, company, basis, [group])

    return lines


def account(lines: list[StatementLine], code: str) -> list[StatementLine]:
    return [line for line in lines if line.account_code == code]


def value(statement: Statement | None, code: str) -> Decimal | None:
    assert statement
    return next((a.value for a in statement.accounts if a.code == code), None)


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
    year = statement_for_period(of(company), *YEAR_2024)
    assert year and read_income(year.accounts, []).net_income == value(year, code) is not None


def test_banks_have_no_comparable_revenue(of: Of) -> None:
    year = statement_for_period(of(BANCO_DO_BRASIL), *YEAR_2024)
    assert year
    income = read_income(year.accounts, [])
    assert income.is_bank_or_insurer and income.revenue is None


def test_quarter_and_year_to_date_are_not_confused(of: Of) -> None:
    quarter = statement_for_period(of(PETROBRAS), date(2024, 4, 1), date(2024, 6, 30))
    half = statement_for_period(of(PETROBRAS), date(2024, 1, 1), date(2024, 6, 30))
    assert quarter and value(quarter, "3.01") == 122_258_000_000 and len(quarter.parts) == 1
    assert value(half, "3.01") == 239_979_000_000


def test_fourth_quarter_is_derived(of: Of) -> None:
    result = statement_for_period(of(PETROBRAS), date(2024, 10, 1), date(2024, 12, 31))
    assert result and value(result, "3.01") == 121_268_000_000 and len(result.parts) == 2


def test_second_quarter_cash_flow_is_derived(of: Of) -> None:
    result = statement_for_period(of(PETROBRAS, group="6"), date(2024, 4, 1), date(2024, 6, 30))
    assert value(result, "6.01") == 93_651_000_000 - 46_481_000_000


def test_companies_with_different_fiscal_years_are_compared_over_the_same_dates(of: Of) -> None:
    december = statement_for_period(of(PETROBRAS), *YEAR_2024)
    march = statement_for_period(of(JALLES), *YEAR_2024)
    assert december and march
    assert {(p.sample.period_start, p.sample.period_end) for p in december.parts} == {YEAR_2024}
    # Year to March 2024, minus Apr-Dec 2023, plus Apr-Dec 2024.
    assert value(march, "3.01") == (1_909_528 - 1_406_851 + 1_684_321) * 1000


def test_unknown_period_returns_nothing(of: Of) -> None:
    assert statement_for_period(of(PETROBRAS), date(2024, 1, 1), date(2024, 1, 31)) is None


def test_earnings_per_share_is_never_derived(of: Of) -> None:
    year = statement_for_period(of(PETROBRAS), *YEAR_2024)
    quarter = statement_for_period(of(PETROBRAS), date(2024, 10, 1), date(2024, 12, 31))
    assert value(year, "3.99.01.01") is not None
    assert value(quarter, "3.99.01.01") is None


def test_mixed_bases_are_rejected(of: Of) -> None:
    consolidated = of(PETROBRAS)
    individual = [replace(line, basis="individual") for line in consolidated]
    with pytest.raises(ValueError, match="mix"):
        statement_for_period(consolidated + individual, *YEAR_2024)


def test_company_with_several_cvm_codes_is_calculated_across_them(of: Of) -> None:
    # Re-registered companies file under a new CVM code: Q4 can need a year from one and 9 months from the other.
    lines = [replace(line, cd_cvm="999999") if line.kind == "ITR" else line for line in of(PETROBRAS)]
    quarter = statement_for_period(lines, date(2024, 10, 1), date(2024, 12, 31))
    assert value(quarter, "3.01") == 121_268_000_000


def test_same_filing_under_two_cvm_codes_is_taken_from_one(of: Of) -> None:
    year = [line for line in of(PETROBRAS) if (line.period_start, line.period_end) == YEAR_2024]
    copy = [replace(line, cd_cvm="999999", value=Decimal(1)) for line in year]
    for lines in (year + copy, copy + year):
        result = statement_for_period(lines, *YEAR_2024)
        assert result and {part.sample.cd_cvm for part in result.parts} == {"999999"} and value(result, "3.01") == 1


def test_statement_combines_only_accounts_with_the_same_code_and_name(of: Of) -> None:
    quarter = statement_for_period(of(PETROBRAS), date(2024, 10, 1), date(2024, 12, 31))
    assert quarter
    values = {account.name: account.value for account in quarter.accounts}
    assert values["Receita de Venda de Bens e/ou Serviços"] == 121_268_000_000
    assert {account.unit for account in quarter.accounts} == {"BRL"}


def test_later_filing_replaces_the_original_value(of: Of) -> None:
    original = [line for line in of(PETROBRAS) if (line.period_start, line.period_end) == YEAR_2024]
    corrected = [replace(line, reference_date=date(2025, 12, 31), value=Decimal(1)) for line in original]
    assert value(statement_for_period(original + corrected, *YEAR_2024), "3.01") == 1
    assert value(statement_for_period(as_reported(original + corrected), *YEAR_2024), "3.01") == 490_829_000_000


def test_annual_filing_wins_over_quarterly_filing_of_the_same_date_and_version(of: Of) -> None:
    annual = [line for line in of(PETROBRAS) if (line.period_start, line.period_end) == YEAR_2024]
    quarterly = [replace(line, kind="ITR", value=Decimal(1)) for line in annual]
    for lines in (annual + quarterly, quarterly + annual):
        result = statement_for_period(lines, *YEAR_2024)
        assert result and value(result, "3.01") == 490_829_000_000
        assert {part.sample.kind for part in result.parts} == {"DFP"}


def test_fourth_quarter_never_mixes_a_restated_piece_with_an_original_one(of: Of) -> None:
    # The ITR of September 2026 restated January-September 2025; the 2025 annual filing is not restated yet.
    lines = of(RAIA)
    nine_months = {
        line.reference_date: line.value
        for line in account(lines, "3.01")
        if line.period_end == date(2025, 9, 30) and line.period_start == date(2025, 1, 1)
    }
    assert nine_months == {date(2025, 9, 30): 32_146_968_000, date(2026, 9, 30): 29_928_018_000}
    quarter = statement_for_period(lines, date(2025, 10, 1), date(2025, 12, 31))
    assert quarter and quarter.vintage == "original"
    assert value(quarter, "3.01") == 44_250_449_000 - 32_146_968_000


def test_blank_previous_period_does_not_replace_the_filed_one(of: Of) -> None:
    # The 2025 annual filing of Banco do Brasil left its 2024 individual balance sheet as zeros.
    balance = statement_at(of(BANCO_DO_BRASIL, group="1", basis="individual"), date(2024, 12, 31))
    assert value(balance, "1") == 2_395_432_208_000
    assert balance and {(p.sample.kind, p.sample.reference_date) for p in balance.parts} == {
        ("DFP", date(2024, 12, 31))
    }


def test_filings_with_conflicting_scales_are_left_out(connection: duckdb.DuckDBPyConnection, of: Of) -> None:
    # Serena's quarterly filings since 2023 show total assets 1000 times smaller than its annual ones.
    company = Company("", "", "", None, None, None, [SERENA], [], [])
    conflicts = {(c.kind, c.reference_date) for c in scale_conflicts(connection, company)}
    assert ("ITR", date(2025, 3, 31)) in conflicts and ("DFP", date(2025, 12, 31)) in conflicts
    left = {(line.kind, line.reference_date) for line in of(SERENA, group="1")}
    assert not left & conflicts
