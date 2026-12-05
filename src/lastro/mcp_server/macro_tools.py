"""Macroeconomic tools (Central Bank)."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

import httpx2
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import BaseModel, Field

from lastro.connectors.bcb import SourceUnavailable, fetch_series
from lastro.domain.inflation import MissingMonths, MonthlyRate, factor, month_of, next_month
from lastro.domain.macro import CATALOG, SeriesAlias
from lastro.mcp_server.contracts import (
    AdjustedValue,
    InflationAdjustment,
    MacroObservation,
    MacroSeriesData,
    SourceRef,
    ToolResponse,
    ToolWarning,
)
from lastro.mcp_server.tracing import trace_tool_call

_SERIES_LIST = "\n".join(f"- {alias}: {s.name} ({s.unit}, {s.frequency})" for alias, s in CATALOG.items())
MACRO_SERIES_DESCRIPTION = f"""Get a Brazilian macroeconomic series from the Central Bank (BCB).

Values are as published. Rates per day or per month are not accumulated: do not add them up.
Daily market series have no values on weekends and holidays.

Series:
{_SERIES_LIST}"""


PRICE_INDEXES: dict[str, SeriesAlias] = {"ipca": "ipca_monthly", "igpm": "igpm_monthly"}
CENTS = Decimal("0.01")


class NominalValue(BaseModel):
    date: date
    value: Annotated[Decimal, Field(description="BRL, as filed")]


def register_macro_tools(server: MCPServer, http: httpx2.Client) -> None:
    @server.tool(
        description=MACRO_SERIES_DESCRIPTION,
        annotations=ToolAnnotations(read_only_hint=True),
    )
    def get_macro_series(
        series: SeriesAlias,
        start: date,
        end: Annotated[date | None, Field(description="Defaults to today")] = None,
        max_points: Annotated[int, Field(ge=1, le=5000, description="Keeps the most recent values")] = 500,
    ) -> ToolResponse[MacroSeriesData]:
        with trace_tool_call("get_macro_series", series=series, start=start, end=end) as trace:
            # Some series are published ahead of time, so the future is never requested.
            end = min(end or date.today(), date.today())
            if start > end:
                raise ToolError(f"start ({start}) must not be after end ({end}) or in the future")

            entry = CATALOG[series]
            try:
                chunks = fetch_series(http, entry.sgs_code, start, end)
            except SourceUnavailable as error:
                raise ToolError(f"source_unavailable: {error}. No data was returned; try again later.") from error

            observations = [observation for chunk in chunks for observation in chunk.observations]
            kept = observations[-max_points:]
            # Cite only the requests behind the values shown, or all of them if there are none.
            cited = [chunk for chunk in chunks if not kept or chunk.end >= kept[0].date]
            warnings: list[ToolWarning] = []
            if not observations:
                message = f"BCB has no values between {start} and {end}"
                warnings.append(ToolWarning(code="partial_data", message=message))
            if len(kept) < len(observations):
                message = f"Showing the latest {len(kept)} of {len(observations)} values"
                warnings.append(ToolWarning(code="truncated", message=message))
            trace["values"] = len(kept)

            return ToolResponse(
                data=MacroSeriesData(
                    series=series,
                    name=entry.name,
                    unit=entry.unit,
                    frequency=entry.frequency,
                    observations=[MacroObservation(date=o.date, value=o.value) for o in kept],
                ),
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
                as_of=kept[-1].date if kept else None,
                trace_id=trace["trace_id"],
            )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def adjust_for_inflation(
        values: Annotated[list[NominalValue], Field(min_length=1, max_length=100)],
        index: Literal["ipca", "igpm"] = "ipca",
        base_month: Annotated[
            date | None, Field(description="Any day of the month whose prices to use. Default: latest published")
        ] = None,
    ) -> ToolResponse[InflationAdjustment]:
        """Express BRL values from different dates in the prices of one month, to compare them in real terms.

        Each value is taken at the prices of the month of its date. For a period's total (a year's revenue),
        pass the period's last day. IPCA is the official consumer inflation; IGP-M is used in rent contracts.
        """
        with trace_tool_call("adjust_for_inflation", index=index, values=len(values), base_month=base_month) as trace:
            entry = CATALOG[PRICE_INDEXES[index]]
            first = next_month(month_of(min(value.date for value in values)))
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
                factors = [factor(rates, month_of(value.date), base) for value in values]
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
