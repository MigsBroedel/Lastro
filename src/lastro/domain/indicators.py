"""Financial indicators with one definition for every company."""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from lastro.domain.statements import Account, Concept, Part, Pieces, Vintage, pieces_for_period, statement_at
from lastro.storage.cvm import StatementLine

FigureName = Literal[
    "revenue", "gross_profit", "ebit", "ebitda", "net_income", "equity", "net_debt", "leases_outside_loans"
]  # fmt: skip
IndicatorName = Literal[
    "gross_margin_pct", "ebit_margin_pct", "ebitda_margin_pct", "net_margin_pct", "roe_pct",
    "net_debt_to_ebitda", "revenue_growth_pct", "net_income_growth_pct",
]  # fmt: skip

METHODOLOGY = """# How Lastro calculates indicators

Values come from the statements filed with CVM: consolidated, or individual when the company has no consolidated ones.

| Indicator | Formula |
|---|---|
| Margins | gross profit, EBIT, EBITDA or net income / revenue |
| EBITDA | EBIT + depreciation, amortization and depletion (from the value added statement) |
| Net debt | loans + leases - cash - short-term financial investments |
| Net debt / EBITDA | only for 12-month periods |
| ROE | net income of the controlling shareholders / average of their equity at the start and end; only for 12-month periods |
| Growth | against the same period one year earlier |

- EBITDA leaves out discontinued operations, as revenue does. CVM's definition (Resolução 156/2022) includes them.
- Many companies file leases outside the loans account. They are found by account name and added, so one with an
  unusual name can be missed. `leases_outside_loans` shows the amount added.
- When a company does not split net income between controlling and other shareholders, ROE uses the totals.
- Banks and insurers only get ROE and net income growth.
- A calculated period (the fourth quarter, the last 12 months) uses the latest values, unless a later filing
  restated some of its pieces but not the others yet: then it uses the values first filed, and says so.
- Filings whose scale (units or thousands) contradicts another filing are not used.
- An indicator that cannot be calculated is listed in `unavailable` with the reason.
"""

NOT_FILED = "a value it needs was not filed"
OTHER_LAYOUT = "not comparable for banks and insurers"
NOT_A_YEAR = "needs a 12-month period"

# Liabilities that mention a lease without being one.
NOT_A_LEASE = ("provis", "multa", "litígio", "concess")


@dataclass(frozen=True, slots=True)
class Analysis:
    figures: dict[FigureName, Decimal]  # BRL
    indicators: dict[IndicatorName, Decimal]
    unavailable: dict[IndicatorName, str]
    parts: list[Part]  # every filed statement used
    vintage: Vintage  # "latest" unless some calculated period had to use original values


@dataclass(frozen=True, slots=True)
class Income:
    is_bank_or_insurer: bool
    revenue: Decimal | None = None
    gross_profit: Decimal | None = None
    ebit: Decimal | None = None
    ebitda: Decimal | None = None
    net_income: Decimal | None = None
    owners_income: Decimal | None = None  # None: the filing does not split net income


@dataclass(frozen=True, slots=True)
class Balance:
    equity: Decimal | None = None
    minority_equity: Decimal = Decimal(0)
    net_debt: Decimal | None = None
    leases_outside_loans: Decimal | None = None


def analyze(lines: Iterable[StatementLine], start: date, end: date) -> Analysis | None:
    """Indicators for exactly [start, end], or None if that income statement cannot be built.

    `lines` must hold account groups 1, 2, 3 and 7 of a single company and basis.
    """
    groups: dict[str, list[StatementLine]] = {"balance": [], "3": [], "7": []}
    for line in lines:
        group = line.account_code[0]
        if group in "12":
            groups["balance"].append(line)
        elif line.is_fixed:
            groups[group].append(line)

    parts: list[Part] = []
    vintages: set[Vintage] = set()

    def use(found: Pieces | None) -> Pieces | None:
        if found:
            parts.extend(Part(piece.sign, piece.lines[0]) for piece in found.pieces)
            vintages.add(found.vintage)
        return found

    def income(first: date, last: date) -> Income | None:
        found = use(pieces_for_period(groups["3"], first, last))
        if found is None:
            return None
        # Each filing is read in its own layout before adding up: banks have renamed and moved accounts.
        total = _add([(piece.sign, read_income(piece.accounts(), [])) for piece in found.pieces])
        value_added = use(pieces_for_period(groups["7"], first, last))
        depreciation = None
        if value_added:
            values = [(piece.sign, _depreciation(piece.accounts())) for piece in value_added.pieces]
            depreciation = _sum(values)
        return _with_ebitda(total, depreciation)

    def balance(day: date) -> Balance:
        statement = statement_at(groups["balance"], day)
        if statement is None:
            return Balance()
        parts.extend(statement.parts)
        return read_balance(statement.accounts)

    current = income(start, end)
    if current is None:
        return None
    previous = income(_year_before(start), _year_before(end + timedelta(days=1)) - timedelta(days=1))
    closing = balance(end)
    opening = balance(start - timedelta(days=1))
    is_year = _year_before(end + timedelta(days=1)) == start

    figures: dict[FigureName, Decimal | None] = {
        "revenue": current.revenue,
        "gross_profit": current.gross_profit,
        "ebit": current.ebit,
        "ebitda": current.ebitda,
        "net_income": current.net_income,
        "equity": closing.equity,
        "net_debt": closing.net_debt,
        "leases_outside_loans": closing.leases_outside_loans,
    }
    results = calculate(current, previous, opening, closing, is_year=is_year)
    return Analysis(
        figures={name: value for name, value in figures.items() if value is not None},
        indicators={name: value for name, value in results.items() if isinstance(value, Decimal)},
        unavailable={name: value for name, value in results.items() if isinstance(value, str)},
        parts=parts,
        vintage="mixed" if "mixed" in vintages else "original" if "original" in vintages else "latest",
    )


def calculate(
    current: Income, previous: Income | None, opening: Balance, closing: Balance, *, is_year: bool
) -> dict[IndicatorName, Decimal | str]:
    """Each indicator, or the reason it cannot be calculated."""

    def margin(profit: Decimal | None) -> Decimal | str:
        return _percent(profit, current.revenue, "revenue is not positive")

    def growth(now: Decimal | None, before: Decimal | None) -> Decimal | str:
        change = None if now is None or before is None else now - before
        return _percent(change, before, "the value one year earlier is not positive")

    before = previous or Income(current.is_bank_or_insurer)
    results: dict[IndicatorName, Decimal | str] = {
        "gross_margin_pct": margin(current.gross_profit),
        "ebit_margin_pct": margin(current.ebit),
        "ebitda_margin_pct": margin(current.ebitda),
        "net_margin_pct": margin(current.net_income),
        "roe_pct": _roe(current, opening, closing) if is_year else NOT_A_YEAR,
        "net_debt_to_ebitda": (
            _ratio(closing.net_debt, current.ebitda, "EBITDA is not positive") if is_year else NOT_A_YEAR
        ),
        "revenue_growth_pct": growth(current.revenue, before.revenue),
        "net_income_growth_pct": growth(current.net_income, before.net_income),
    }
    if current.is_bank_or_insurer:
        for name in results:
            if name not in ("roe_pct", "net_income_growth_pct"):
                results[name] = OTHER_LAYOUT
    return results


def read_income(income: list[Account], value_added: list[Account]) -> Income:
    """Figures of one filed period: an income statement and the value added statement of the same filing."""
    net = next((a for a in income if _is(a, Concept.NET_INCOME)), None)
    net_income = net.value if net else None
    owners = _owners_income(income, net) if net else None
    revenue = next((a for a in income if a.code == "3.01"), None)
    if revenue and not revenue.name.lower().startswith("receita de venda"):
        return Income(True, net_income=net_income, owners_income=owners)

    found = Income(
        False,
        revenue=revenue.value if revenue else None,
        gross_profit=next((a.value for a in income if a.code == "3.03"), None),
        ebit=next((a.value for a in income if _is(a, Concept.EBIT)), None),
        net_income=net_income,
        owners_income=owners,
    )
    return _with_ebitda(found, _depreciation(value_added))


def _depreciation(value_added: list[Account]) -> Decimal | None:
    return next((a.value for a in value_added if a.name.lower().startswith("depreciação")), None)


def _with_ebitda(income: Income, depreciation: Decimal | None) -> Income:
    # Filed as a negative number. Zero or positive means it was left blank or filed wrong.
    if income.is_bank_or_insurer or income.ebit is None or depreciation is None or depreciation >= 0:
        return replace(income, ebitda=None)
    return replace(income, ebitda=income.ebit - depreciation)


def _add(readings: list[tuple[int, Income]]) -> Income:
    """Adds and subtracts the figures of several periods. A figure missing from one of them is unknown."""

    def total(field: str) -> Decimal | None:
        return _sum([(sign, getattr(income, field)) for sign, income in readings])

    return Income(
        any(income.is_bank_or_insurer for _, income in readings),
        **{field: total(field) for field in ("revenue", "gross_profit", "ebit", "net_income", "owners_income")},
    )


def _sum(values: list[tuple[int, Decimal | None]]) -> Decimal | None:
    if any(value is None for _, value in values):
        return None
    return sum((sign * value for sign, value in values if value is not None), Decimal(0))


def read_balance(accounts: list[Account]) -> Balance:
    equity = next(
        (a for a in accounts if a.code.count(".") == 1 and a.name.lower().startswith("patrimônio líquido")), None
    )
    if equity is None:
        return Balance()
    minority = sum(
        (a.value for a in accounts if a.code.startswith(f"{equity.code}.") and "não controladores" in a.name.lower()),
        Decimal(0),
    )
    by_account = {(a.code, a.name.lower()): a.value for a in accounts}
    debt = [by_account.get((code, "empréstimos e financiamentos")) for code in ("2.01.04", "2.02.01")]
    cash = [
        by_account.get(("1.01.01", "caixa e equivalentes de caixa")),
        by_account.get(("1.01.02", "aplicações financeiras")),
    ]
    known = [value for value in debt + cash if value is not None]
    if len(known) < 4:
        return Balance(equity.value, minority)
    leases = sum((a.value for a in accounts if _is_lease_outside_loans(a)), Decimal(0))
    return Balance(equity.value, minority, sum(known[:2]) + leases - sum(known[2:]), leases)


def _owners_income(income: list[Account], net: Account) -> Decimal | None:
    """Net income of the controlling shareholders. Many companies leave the split blank, so it must add up."""
    split = {a.name.lower(): a.value for a in income if a.code.startswith(f"{net.code}.")}
    if not split or abs(sum(split.values()) - net.value) > abs(net.value) / 100:
        return None
    return next((value for name, value in split.items() if "empresa controladora" in name), None)


def _is_lease_outside_loans(account: Account) -> bool:
    name = account.name.lower()
    return (
        account.code.startswith(("2.01.", "2.02."))
        and not account.code.startswith(("2.01.04", "2.02.01"))
        and ("arrendamento" in name or "direito de uso" in name)
        and not any(word in name for word in NOT_A_LEASE)
    )


def _roe(current: Income, opening: Balance, closing: Balance) -> Decimal | str:
    if opening.equity is None or closing.equity is None:
        return NOT_FILED
    first, last, income = opening.equity, closing.equity, current.net_income
    if current.owners_income is not None:
        first, last = first - opening.minority_equity, last - closing.minority_equity
        income = current.owners_income
    if first <= 0 or last <= 0:
        return "equity is not positive"
    return _percent(income, (first + last) / 2, "equity is not positive")


def _is(account: Account, concept: Concept) -> bool:
    return account.code.count(".") == 1 and account.name.strip().lower() in concept.value


def _ratio(top: Decimal | None, bottom: Decimal | None, not_positive: str) -> Decimal | str:
    if top is None or bottom is None:
        return NOT_FILED
    return round(top / bottom, 2) if bottom > 0 else not_positive


def _percent(top: Decimal | None, bottom: Decimal | None, not_positive: str) -> Decimal | str:
    return _ratio(None if top is None else top * 100, bottom, not_positive)


def _year_before(day: date) -> date:
    return day.replace(year=day.year - 1, day=28 if (day.month, day.day) == (2, 29) else day.day)
