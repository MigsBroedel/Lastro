"""Macroeconomic tools (Central Bank)."""

import datetime as dt
from datetime import date
from decimal import Decimal
from importlib.resources import files
from typing import Annotated, Literal

import httpx2
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import BaseModel, Field

from lastro.connectors.bcb import SourceUnavailable, fetch_series
from lastro.domain.inflation import MissingMonths, MonthlyRate, factor, month_of, next_month, period_factor
from lastro.domain.macro import CATALOG, NOT_AGGREGABLE, SeriesAlias, group_values
from lastro.mcp_server.contracts import (
    AdjustedValue,
    InflationAdjustment,
    MacroObservation,
    MacroSeriesData,
    PeriodObservation,
    SourceRef,
    ToolResponse,
    ToolWarning,
)
from lastro.mcp_server.tracing import trace_tool_call

_SERIES_LIST = "\n".join(f"- {alias}: {s.name} ({s.unit}, {s.frequency})" for alias, s in CATALOG.items())
MACRO_SERIES_DESCRIPTION = f"""Get a Brazilian macroeconomic series from the Central Bank (BCB): interest rates, inflation,
the dollar, economic activity, unemployment and public debt.

Use it for the macro side of a question, such as the path of the Selic or the IPCA over the years in which a company's
results changed. It does not return forecasts (Focus survey), company data or stock prices.

By default it returns values as published, and daily series have about 250 to 365 values a year. For more than a few
months, pass group_by ("year" or "month") to get one value per period:
- aggregate="last": the last value published in the period, the level at its end (the Selic at year-end). Compare it
  with a balance sheet date.
- aggregate="mean": the mean of the period's values (the average dollar of a year). Compare it with a period total
  from an income statement, such as revenue earned through the year.
A period cut short by the dates asked for, or by today, is marked partial.

Rates per day or per month (selic_daily, cdi_daily, ipca_monthly, inpc_monthly, igpm_monthly) are not accumulated:
never add them up, and they cannot be grouped. For a year's inflation, use ipca_12_months with group_by="year" and
aggregate="last", which is the December value. To compare money across years in real terms, use adjust_for_inflation.

Daily market series have no values on weekends and holidays. When there are more values than max_points, the latest
ones are kept and a "truncated" warning says how many were left out.

Series:
{_SERIES_LIST}"""


NO_GROUPING_HINTS: dict[SeriesAlias, str] = {
    "selic_daily": "use selic_annualized (the rate a year) or selic_target (the Copom target)",
    "cdi_daily": "use cdi_annualized (the rate a year)",
    "ipca_monthly": "use ipca_12_months with aggregate=last; the December value is the year's inflation",
    "inpc_monthly": "ask for it with group_by=none, or use ipca_12_months for the year's consumer inflation",
    "igpm_monthly": "ask for it with group_by=none; to correct values by IGP-M, use adjust_for_inflation",
}
PRICE_INDEXES: dict[str, SeriesAlias] = {"ipca": "ipca_monthly", "igpm": "igpm_monthly"}
CENTS = Decimal("0.01")


class NominalValue(BaseModel):
    date: date
    value: Annotated[Decimal, Field(description="BRL, as filed")]
    period_start: Annotated[
        dt.date | None,
        Field(
            description="Set it when the value is a total over a period (revenue, profit, costs, cash flow): the "
            "period's first day, with `date` as its last. Leave it out for an amount at one date (debt, cash, equity)"
        ),
    ] = None


MACRO_TRANSMISSION = "lastro://methodology/macro-transmission"


def register_macro_tools(server: MCPServer, http: httpx2.Client) -> None:
    @server.resource(MACRO_TRANSMISSION, mime_type="text/markdown")
    def macro_transmission() -> str:
        """How rates, inflation and the dollar reach each sector's statements: series and accounts to compare."""
        return (files(__package__) / "methodology" / "macro_transmission.md").read_text(encoding="utf-8")

    @server.tool(
        description=MACRO_SERIES_DESCRIPTION,
        annotations=ToolAnnotations(read_only_hint=True),
    )
    def get_macro_series(
        series: Annotated[SeriesAlias, Field(description="Which series. See the list in the tool description")],
        start: Annotated[date, Field(description="First day to include")],
        end: Annotated[date | None, Field(description="Last day to include. Defaults to today")] = None,
        group_by: Annotated[
            Literal["none", "month", "year"], Field(description="One value per month or year instead of every value")
        ] = "none",
        aggregate: Annotated[
            Literal["last", "mean"], Field(description="With group_by: the period's last value, or the mean of them")
        ] = "last",
        max_points: Annotated[
            int, Field(ge=1, le=5000, description="Most values or periods to return. The most recent are kept")
        ] = 500,
    ) -> ToolResponse[MacroSeriesData]:
        with trace_tool_call(
            "get_macro_series", series=series, start=start, end=end, group_by=group_by, aggregate=aggregate
        ) as trace:
            # Some series are published ahead of time, so the future is never requested.
            end = min(end or date.today(), date.today())
            if start > end:
                raise ToolError(f"start ({start}) must not be after end ({end}) or in the future")

            entry = CATALOG[series]
            if group_by != "none" and entry.unit in NOT_AGGREGABLE:
                raise ToolError(
                    f"{series} is a rate per {entry.unit.removeprefix('percent_per_')} and cannot be grouped: "
                    f"{NO_GROUPING_HINTS[series]}"
                )
            try:
                chunks = fetch_series(http, entry.sgs_code, start, end)
            except SourceUnavailable as error:
                raise ToolError(f"source_unavailable: {error}. No data was returned; try again later.") from error

            observations = [observation for chunk in chunks for observation in chunk.observations]
            warnings: list[ToolWarning] = []
            if not observations:
                message = f"BCB has no values between {start} and {end}"
                warnings.append(ToolWarning(code="partial_data", message=message))

            data = MacroSeriesData(series=series, name=entry.name, unit=entry.unit, frequency=entry.frequency)
            if group_by == "none":
                kept = observations[-max_points:]
                total, first_shown = len(observations), kept[0].date if kept else None
                data.observations = [MacroObservation(date=o.date, value=o.value) for o in kept]
            else:
                grouped = group_values(((o.date, o.value) for o in observations), group_by, aggregate)
                periods = grouped[-max_points:]
                total, first_shown = len(grouped), periods[0].first_day if periods else None
                data.periods = [
                    PeriodObservation(
                        period=p.period,
                        value=p.value,
                        observed_on=p.observed_on,
                        points=p.points,
                        partial=p.first_day < start or p.last_day > end,
                    )
                    for p in periods
                ]
            shown = len(data.observations or data.periods or [])
            if shown < total:
                unit = "values" if group_by == "none" else "periods"
                message = f"Showing the latest {shown} of {total} {unit}. Use group_by or a later start for the rest"
                warnings.append(ToolWarning(code="truncated", message=message))
            # Cite only the requests behind the values shown, or all of them if there are none.
            cited = [chunk for chunk in chunks if first_shown is None or chunk.end >= first_shown]
            trace["values"] = shown

            return ToolResponse(
                data=data,
                provenance=[
                    SourceRef(
                        id=f"src{number}",
                        source="BCB",
                        dataset=f"SGS {entry.sgs_code}",
                        url=chunk.url,
                        period_start=chunk.start,
                        period_end=chunk.end,
                        retrieved_at=chunk.retrieved_at,
                    )
                    for number, chunk in enumerate(cited, start=1)
                ],
                warnings=warnings,
                as_of=observations[-1].date if shown else None,
                trace_id=trace["trace_id"],
            )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def adjust_for_inflation(
        values: Annotated[
            list[NominalValue], Field(min_length=1, max_length=100, description="BRL amounts, each with its date")
        ],
        index: Annotated[
            Literal["ipca", "igpm"],
            Field(description="ipca: official consumer inflation. igpm: used in rent contracts"),
        ] = "ipca",
        base_month: Annotated[
            date | None, Field(description="Any day of the month whose prices to use. Default: latest published")
        ] = None,
    ) -> ToolResponse[InflationAdjustment]:
        """Express BRL values from different dates in the prices of one month, to compare them in real terms.

        Use it whenever money from different years is compared: revenue, profit, debt or pay. Over several years
        inflation alone moves nominal values, so a revenue that stayed flat in nominal terms fell in real terms.
        It does not adjust percentages (margins, ROE, growth rates), which have no currency.

        There are two kinds of value, and mixing them up changes the result by several points:
        - A total over a period (a year's revenue or profit) was earned at the prices of every month in it. Pass
          period_start and, as date, the period's last day: it is adjusted from the period's average price level.
        - An amount at a date (debt, cash, equity at 31 December) is at that month's prices. Pass only the date.
        So the real value of the latest year's total differs from its nominal value even with base_month at its end.
        Up to 100 values per call: pass every year of a history at once.
        """
        with trace_tool_call("adjust_for_inflation", index=index, values=len(values), base_month=base_month) as trace:
            entry = CATALOG[PRICE_INDEXES[index]]
            first = next_month(month_of(min(value.period_start or value.date for value in values)))
            today = date.today()
            last = min(base_month or today, today)
            try:
                chunks = fetch_series(http, entry.sgs_code, min(first, month_of(last)), last)
            except SourceUnavailable as error:
                raise ToolError(f"source_unavailable: {error}. No data was returned; try again later.") from error
            rates = [MonthlyRate(month_of(o.date), o.value) for chunk in chunks for o in chunk.observations]
            if not rates:
                raise ToolError(f"BCB has published no {index.upper()} up to {last}")
            base = month_of(base_month) if base_month else max(rate.month for rate in rates)
            try:
                factors = [
                    period_factor(rates, month_of(value.period_start), month_of(value.date), base)
                    if value.period_start
                    else factor(rates, month_of(value.date), base)
                    for value in values
                ]
            except MissingMonths as error:
                raise ToolError(f"{index.upper()} is not published yet for every month needed: {error}") from error
            except ValueError as error:
                raise ToolError(f"{error}. Choose a later base_month.") from error
            trace["base_month"] = str(base)
            return ToolResponse(
                data=InflationAdjustment(
                    index=index,
                    base_month=base,
                    values=[
                        AdjustedValue(
                            date=value.date,
                            period_start=value.period_start,
                            nominal=value.value,
                            real=(value.value * f).quantize(CENTS),
                            factor=round(f, 6),
                        )
                        for value, f in zip(values, factors, strict=True)
                    ],
                ),
                provenance=[
                    SourceRef(
                        id=f"src{number}",
                        source="BCB",
                        dataset=f"SGS {entry.sgs_code} ({entry.name})",
                        url=chunk.url,
                        period_start=chunk.start,
                        period_end=chunk.end,
                        retrieved_at=chunk.retrieved_at,
                    )
                    for number, chunk in enumerate(chunks, start=1)
                ],
                warnings=[],
                as_of=base,
                trace_id=trace["trace_id"],
            )
