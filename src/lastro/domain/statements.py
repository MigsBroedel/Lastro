"""Accounting rules on top of clean CVM statement lines."""

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from enum import Enum
from typing import Literal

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


Period = tuple[date, date]
# Which filings a calculated period comes from:
# latest: the newest value of every piece. original: each piece from the filing of its own period, because
# a later filing restated some pieces but not the others yet. mixed: the same, but no original was left.
Vintage = Literal["latest", "original", "mixed"]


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
class Piece:
    """The lines of one filed period, to be added (sign 1) or subtracted (sign -1)."""

    sign: int
    lines: list[StatementLine]

    def accounts(self) -> list[Account]:
        return [Account(line.account_code, line.account_name, line.value, line.unit) for line in self.lines]


@dataclass(frozen=True, slots=True)
class Pieces:
    pieces: list[Piece]
    vintage: Vintage


@dataclass(frozen=True, slots=True)
class Statement:
    accounts: list[Account]
    parts: list[Part]
    omitted: int  # accounts that could not be calculated because a part does not have them
    vintage: Vintage = "latest"


def pieces_for_period(lines: Iterable[StatementLine], start: date, end: date) -> Pieces | None:
    """Filed periods that add up to exactly [start, end], or None if there are none.

    Pieces restated by later filings are only used if every piece is equally up to date: the fourth quarter
    is the year minus nine months, and a restated nine months minus an original year is neither.

    `lines` must hold a single company (which can have several CVM codes) and a single basis.
    """
    lines = list(lines)
    if len({line.basis for line in lines}) > 1:
        raise ValueError("lines mix consolidated and individual statements")

    latest = _latest_by_period(lines)
    route = _route(latest, start, end)
    if route is None:
        return None
    pieces = [Piece(sign, latest[period]) for sign, period in route]
    if not _unevenly_restated(pieces, lines):
        return Pieces(pieces, "latest")

    originals = _latest_by_period(as_reported(lines))
    original_route = _route(originals, start, end)
    if original_route is None:
        return Pieces(pieces, "mixed")
    return Pieces([Piece(sign, originals[period]) for sign, period in original_route], "original")


def statement_for_period(lines: Iterable[StatementLine], start: date, end: date) -> Statement | None:
    """Whole income or cash flow statement over exactly [start, end]."""
    found = pieces_for_period(lines, start, end)
    return _combine(found.pieces, found.vintage) if found else None


def statement_at(lines: Iterable[StatementLine], day: date) -> Statement | None:
    """Balance sheet on a date, from the latest filing that shows it."""
    filed = [line for line in lines if line.period_end == day]
    return _combine([Piece(1, _latest_filing(filed))], "latest") if filed else None


def as_reported(lines: Iterable[StatementLine]) -> list[StatementLine]:
    """Only values from the filing of their own period, not later comparatives."""
    return [line for line in lines if line.reference_date == line.period_end]


def _unevenly_restated(pieces: list[Piece], lines: list[StatementLine]) -> bool:
    """True if pieces come from several filings and a later filing changed some of them."""
    if len({_filed_order(piece.lines[0]) for piece in pieces}) < 2:
        return False
    originals = _latest_by_period(as_reported(lines))
    for piece in pieces:
        original = originals.get(_period(piece.lines[0]))
        if original is None or original[0] is piece.lines[0]:
            continue
        before = {(line.account_code, line.account_name): line.value for line in original}
        if any(before.get((line.account_code, line.account_name), line.value) != line.value for line in piece.lines):
            return True
    return False


def _combine(pieces: list[Piece], vintage: Vintage) -> Statement:
    # Matching the name too, because companies reuse a code for different accounts over the years.
    by_account = [{(line.account_code, line.account_name): line for line in piece.lines} for piece in pieces]
    everywhere = set.intersection(*(set(accounts) for accounts in by_account))
    derived = len(pieces) > 1
    accounts = []
    for code, name in sorted(everywhere):
        unit = by_account[0][code, name].unit
        if derived and unit == "BRL_per_share":
            continue  # per-share values cannot be added across periods
        signs = [piece.sign for piece in pieces]
        value = sum((s * lines[code, name].value for s, lines in zip(signs, by_account, strict=True)), Decimal(0))
        accounts.append(Account(code, name, value, unit))
    omitted = len(set.union(*(set(a) for a in by_account))) - len(accounts)
    return Statement(accounts, [Part(piece.sign, piece.lines[0]) for piece in pieces], omitted, vintage)


def _latest_by_period(lines: Iterable[StatementLine]) -> dict[Period, list[StatementLine]]:
    filed: dict[Period, list[StatementLine]] = {}
    for line in lines:
        filed.setdefault(_period(line), []).append(line)
    return {period: _latest_filing(period_lines) for period, period_lines in filed.items()}


def _latest_filing(lines: list[StatementLine]) -> list[StatementLine]:
    newest = max(map(_filed_order, lines))
    return [line for line in lines if _filed_order(line) == newest]


def _filed_order(line: StatementLine) -> tuple[date, int, bool, str]:
    # An annual (DFP) and a quarterly (ITR) filing can share a date and version; the annual one wins.
    # A company re-registered under a new CVM code can have filed the same date under both: one is chosen.
    return line.reference_date, line.version, line.kind == "DFP", line.cd_cvm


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
