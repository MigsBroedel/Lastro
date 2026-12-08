"""Moves money values between months with a price index, so values from different dates can be compared."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal


class MissingMonths(ValueError):
    """The index has no rate for some month the adjustment needs."""


@dataclass(frozen=True, slots=True)
class MonthlyRate:
    month: date  # first day of the month
    percent: Decimal  # change in prices during the month


def month_of(day: date) -> date:
    return day.replace(day=1)


def next_month(month: date) -> date:
    return date(month.year + month.month // 12, month.month % 12 + 1, 1)


def factor(rates: Iterable[MonthlyRate], month: date, base: date) -> Decimal:
    """How much prices of `month` grew up to `base`: multiply a value of `month` by it to express it in `base` prices.

    A value of a month is taken at that month's prices, so only the months after it count.
    """
    if month > base:
        raise ValueError(f"{month:%Y-%m} is after the base month {base:%Y-%m}")
    by_month = {rate.month: rate.percent for rate in rates}
    result = Decimal(1)
    current = next_month(month)
    missing = []
    while current <= base:
        if current in by_month:
            result *= 1 + by_month[current] / 100
        else:
            missing.append(f"{current:%Y-%m}")
        current = next_month(current)
    if missing:
        raise MissingMonths(f"no index for {', '.join(missing[:6])}")
    return result


def period_factor(rates: Iterable[MonthlyRate], first: date, last: date, base: date) -> Decimal:
    """The factor for a total earned from `first` to `last` (a year's revenue), not for an amount at one date.

    Such a total was collected at the prices of every month in the period, so it is divided by their average price
    level: base level / mean(level of each month). It assumes the total was spread evenly over the months.
    """
    if first > last:
        raise ValueError(f"the period starts ({first:%Y-%m}) after it ends ({last:%Y-%m})")
    rates = list(rates)
    levels = []  # price level of each month, with the base month as 1
    month = first
    while month <= last:
        levels.append(1 / factor(rates, month, base))
        month = next_month(month)
    return len(levels) / sum(levels, Decimal(0))
