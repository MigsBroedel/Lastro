"""Accounting rules on top of clean CVM statement lines."""

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from enum import Enum

from lastro.storage.cvm import StatementLine, Unit


class Concept(Enum):
    """Income statement items, matched by name because codes change between sectors."""

    EBIT = frozenset({"resultado antes do resultado financeiro e dos tributos"})
    PRE_TAX_INCOME = frozenset(
        {
            "resultado antes dos tributos sobre o lucro",
            "resultado antes tributação/participações",
        }
    )
    NET_INCOME = frozenset(
        {
            "lucro/prejuízo do período",
            "lucro/prejuízo consolidado do período",
            "lucro ou prejuízo líquido do período",
            "lucro ou prejuízo líquido consolidado do período",
        }
    )


@dataclass(frozen=True, slots=True)
class PeriodValue:
    value: Decimal
    unit: Unit
    start: date
    end: date
    sources: tuple[StatementLine, ...]

    @property
    def is_derived(self) -> bool:
        return len(self.sources) > 1


Period = tuple[date, date]


@dataclass(frozen=True, slots=True)
class Account:
    code: str
    name: str
    value: Decimal
    unit: Unit


@dataclass(frozen=True, slots=True)
class Part:
    """A filed statement used in a result. `sign` is -1 when it was subtracted."""

    sign: int
    sample: StatementLine  # any of its lines: identifies the filing and the period


@dataclass(frozen=True, slots=True)
class Statement:
    accounts: list[Account]
    parts: list[Part]
    omitted: int  # accounts that could not be calculated because a part does not have them


def select_concept(lines: Iterable[StatementLine], concept: Concept) -> list[StatementLine]:
    return [
        line
        for line in lines
        if line.is_fixed
        and line.account_code.startswith("3.")
        and line.account_code.count(".") == 1
        and line.account_name.strip().lower() in concept.value
    ]


def select_revenue(lines: Iterable[StatementLine]) -> list[StatementLine]:
    """Revenue lines. Empty for banks: their 3.01 is interest income, not comparable revenue."""
    return [
        line
        for line in lines
        if line.account_code == "3.01" and "intermediação financeira" not in line.account_name.lower()
    ]


def value_for_period(lines: Iterable[StatementLine], start: date, end: date) -> PeriodValue | None:
    """Value of one account over exactly [start, end], or None if it cannot be known.

    `lines` must hold a single account of a single company and basis.
    """
    latest: dict[Period, StatementLine] = {}
    for line in lines:
        period = _period(line)
        known = latest.get(period)
        if known is None or _filed_order(line) > _filed_order(known):
            latest[period] = line
    if len({(line.cd_cvm, line.basis, line.unit) for line in latest.values()}) > 1:
        raise ValueError("lines mix companies, bases or units")

    route = _route(latest, start, end)
    if route is None:
        return None
    sources = tuple(latest[period] for _, period in route)
    unit = sources[0].unit
    if len(sources) > 1 and unit == "BRL_per_share":
        return None  # per-share values cannot be added across periods
    total = sum((sign * latest[period].value for sign, period in route), Decimal(0))
    return PeriodValue(total, unit, start, end, sources)


def statement_for_period(lines: Iterable[StatementLine], start: date, end: date) -> Statement | None:
    """Whole income or cash flow statement over exactly [start, end], from the latest filings."""
    filed: dict[Period, list[StatementLine]] = {}
    for line in lines:
        filed.setdefault(_period(line), []).append(line)
    route = _route(filed, start, end)
    if route is None:
        return None
    return _combine([(sign, _latest_filing(filed[period])) for sign, period in route])


def statement_at(lines: Iterable[StatementLine], day: date) -> Statement | None:
    """Balance sheet on a date, from the latest filing that shows it."""
    filed = [line for line in lines if line.period_end == day]
    return _combine([(1, _latest_filing(filed))]) if filed else None


def as_reported(lines: Iterable[StatementLine]) -> list[StatementLine]:
    """Only values from the filing of their own period, not later comparatives."""
    return [line for line in lines if line.reference_date == line.period_end]


def _combine(parts: list[tuple[int, list[StatementLine]]]) -> Statement:
    # Matching the name too, because companies reuse a code for different accounts over the years.
    by_account = [{(line.account_code, line.account_name): line for line in lines} for _, lines in parts]
    everywhere = set.intersection(*(set(accounts) for accounts in by_account))
    derived = len(parts) > 1
    accounts = []
    for code, name in sorted(everywhere):
        unit = by_account[0][code, name].unit
        if derived and unit == "BRL_per_share":
            continue
        signs = [sign for sign, _ in parts]
        value = sum((s * lines[code, name].value for s, lines in zip(signs, by_account, strict=True)), Decimal(0))
        accounts.append(Account(code, name, value, unit))
    omitted = len(set.union(*(set(a) for a in by_account))) - len(accounts)
    return Statement(accounts, [Part(sign, lines[0]) for sign, lines in parts], omitted)


def _latest_filing(lines: list[StatementLine]) -> list[StatementLine]:
    newest = max(map(_filed_order, lines))
    return [line for line in lines if _filed_order(line) == newest]


def _filed_order(line: StatementLine) -> tuple[date, int]:
    return line.reference_date, line.version


def _period(line: StatementLine) -> Period:
    if line.period_start is None:
        raise ValueError("balance sheet lines have no period to add up")
    return line.period_start, line.period_end


def _route(periods: Iterable[Period], start: date, end: date) -> list[tuple[int, Period]] | None:
    """Periods to add (+1) and subtract (-1) to get exactly [start, end].

    Each reported period is a link between two dates. Following links forwards adds a period and
    backwards subtracts it, so the shortest route from `start` to `end` gives the exact period:
    Q4 is the full year forwards, then the first nine months backwards.
    """
    links: dict[date, list[tuple[date, int, Period]]] = {}
    for period in sorted(periods):
        first, after = period[0], period[1] + timedelta(days=1)
        links.setdefault(first, []).append((after, 1, period))
        links.setdefault(after, []).append((first, -1, period))

    target = end + timedelta(days=1)
    queue: deque[tuple[date, list[tuple[int, Period]]]] = deque([(start, [])])
    visited = {start}
    while queue:
        day, route = queue.popleft()
        if day == target:
            return route
        for next_day, sign, period in links.get(day, []):
            if next_day not in visited:
                visited.add(next_day)
                queue.append((next_day, [*route, (sign, period)]))
    return None
