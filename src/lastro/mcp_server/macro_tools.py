"""Macroeconomic tools (Central Bank)."""

from datetime import date
from typing import Annotated

import httpx2
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import Field

from lastro.connectors.bcb import SourceUnavailable, fetch_series
from lastro.domain.macro import CATALOG, SeriesAlias
from lastro.mcp_server.contracts import (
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
