"""Catalog of macroeconomic series. Names and units come from the official SGS metadata."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

SeriesAlias = Literal[
    "selic_target",
    "selic_daily",
    "selic_annualized",
    "cdi_daily",
    "cdi_annualized",
    "ipca_monthly",
    "ipca_12_months",
    "inpc_monthly",
    "igpm_monthly",
    "usd_brl",
    "ibc_br",
    "unemployment",
    "gross_debt_to_gdp",
]


@dataclass(frozen=True, slots=True)
class MacroSeries:
    sgs_code: int
    name: str
    unit: str
    frequency: Literal["daily", "monthly"]


CATALOG: dict[SeriesAlias, MacroSeries] = {
    "selic_target": MacroSeries(432, "Meta Selic definida pelo Copom", "percent_per_year", "daily"),
    "selic_daily": MacroSeries(11, "Taxa de juros - Selic", "percent_per_day", "daily"),
    "selic_annualized": MacroSeries(1178, "Selic anualizada base 252", "percent_per_year", "daily"),
    "cdi_daily": MacroSeries(12, "Taxa de juros - CDI", "percent_per_day", "daily"),
    "cdi_annualized": MacroSeries(4389, "CDI anualizada base 252", "percent_per_year", "daily"),
    "ipca_monthly": MacroSeries(433, "IPCA - variação mensal", "percent_per_month", "monthly"),
    "ipca_12_months": MacroSeries(13522, "IPCA em 12 meses", "percent_in_12_months", "monthly"),
    "inpc_monthly": MacroSeries(188, "INPC - variação mensal", "percent_per_month", "monthly"),
    "igpm_monthly": MacroSeries(189, "IGP-M - variação mensal", "percent_per_month", "monthly"),
    "usd_brl": MacroSeries(1, "Dólar americano (venda)", "BRL_per_USD", "daily"),
    "ibc_br": MacroSeries(24363, "Índice de Atividade Econômica (IBC-Br)", "index", "monthly"),
    "unemployment": MacroSeries(24369, "Taxa de desocupação - PNADC", "percent", "monthly"),
    "gross_debt_to_gdp": MacroSeries(13762, "Dívida bruta do governo geral", "percent_of_GDP", "monthly"),
}


GroupBy = Literal["month", "year"]
Aggregate = Literal["last", "mean"]

# A rate per day or per month is a flow over that day or month. Neither its mean nor its last value describes a
# longer period: that needs compounding, which the 12-month and annualized series already publish.
NOT_AGGREGABLE = {"percent_per_day", "percent_per_month"}
_MEAN_PLACES = Decimal("0.0001")


@dataclass(frozen=True, slots=True)
class PeriodValue:
    period: str  # "2024" or "2024-03"
    first_day: date
    last_day: date
    value: Decimal
    observed_on: date | None  # the day of the value, for "last"
    points: int  # how many published values the period has in the window


def period_bounds(day: date, group_by: GroupBy) -> tuple[str, date, date]:
    if group_by == "year":
        return f"{day.year}", date(day.year, 1, 1), date(day.year, 12, 31)
    last = date(day.year + day.month // 12, day.month % 12 + 1, 1) - timedelta(days=1)
    return f"{day.year}-{day.month:02d}", date(day.year, day.month, 1), last


def group_values(
    observations: Iterable[tuple[date, Decimal]], group_by: GroupBy, aggregate: Aggregate
) -> list[PeriodValue]:
    """One value per month or year: the last one published in the period, or the mean of all of them.

    The observations must be sorted by date. A mean is rounded to 4 decimal places.
    """
    periods: dict[str, list[tuple[date, Decimal]]] = {}
    for day, value in observations:
        periods.setdefault(period_bounds(day, group_by)[0], []).append((day, value))
    grouped: list[PeriodValue] = []
    for label, values in periods.items():
        _, first, last = period_bounds(values[0][0], group_by)
        if aggregate == "last":
            day, value = values[-1]
            grouped.append(PeriodValue(label, first, last, value, day, len(values)))
        else:
            mean = (sum((v for _, v in values), Decimal(0)) / len(values)).quantize(_MEAN_PLACES)
            grouped.append(PeriodValue(label, first, last, mean, None, len(values)))
    return grouped
