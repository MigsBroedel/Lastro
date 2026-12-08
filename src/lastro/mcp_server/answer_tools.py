"""The tool that ends an analysis: the answer in a fixed shape, checked before it reaches the user."""

import re
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import Field

from lastro.mcp_server.contracts import Chart, PresentedAnalysis, ToolResponse, ToolWarning, Unknown
from lastro.mcp_server.tracing import trace_tool_call

MAX_PARAGRAPHS = 2
MAX_CONCLUSION = 1500  # characters: two dense paragraphs


def register_answer_tools(server: MCPServer) -> None:
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False))
    def present_analysis(
        question: Annotated[str, Field(min_length=1, description="The user's question, as asked")],
        conclusion: Annotated[
            str,
            Field(
                min_length=1,
                description="One or two paragraphs: what the data shows and how to read it. Mark interpretation "
                "that comes from general knowledge, not from the data",
            ),
        ],
        charts: Annotated[
            list[Chart], Field(min_length=1, max_length=4, description="The numbers to plot for the user")
        ],
        unknowns: Annotated[
            list[Unknown],
            Field(description="What the answer cannot tell and why. An empty list says nothing is unknown"),
        ],
    ) -> ToolResponse[PresentedAnalysis]:
        """Deliver the answer to a question analysed with Lastro data, in a shape an interface can draw.

        Call it once, last, after gathering the data: the charts to show, a conclusion of one or two paragraphs,
        and what is still unknown with the reason. It fetches nothing and checks only the shape: every series has
        one value per period and names its source, and the conclusion is at most two paragraphs. An error says what
        to fix; call again with the fix. Warnings flag reais compared across years without adjusting for inflation,
        and unknowns that a Lastro tool could answer (reason "not_fetched"): fetch those and present again, or say
        in the conclusion why not.

        Every number in the charts must come from a Lastro tool result or a calculation on one. After it succeeds,
        give the user the conclusion, the charts as tables, and the unknowns.
        """
        with trace_tool_call("present_analysis", question=question) as trace:
            problems = _shape_problems(conclusion, charts)
            if problems:
                raise ToolError("Fix and call again: " + "; ".join(problems))
            warnings = _nominal_warnings(charts) + _unfetched_warnings(unknowns)
            trace["charts"] = len(charts)
            trace["unknowns"] = len(unknowns)
            return ToolResponse(
                data=PresentedAnalysis(question=question, conclusion=conclusion, charts=charts, unknowns=unknowns),
                provenance=[],
                warnings=warnings,
                as_of=None,
                trace_id=trace["trace_id"],
            )


def _shape_problems(conclusion: str, charts: list[Chart]) -> list[str]:
    problems = []
    paragraphs = [p for p in re.split(r"\n\s*\n", conclusion.strip()) if p.strip()]
    if len(paragraphs) > MAX_PARAGRAPHS:
        problems.append(f"the conclusion has {len(paragraphs)} paragraphs; keep it to {MAX_PARAGRAPHS}")
    if len(conclusion) > MAX_CONCLUSION:
        problems.append(f"the conclusion has {len(conclusion)} characters; keep it under {MAX_CONCLUSION}")
    for chart in charts:
        for series in chart.series:
            if len(series.values) != len(chart.periods):
                problems.append(
                    f"'{series.label}' in '{chart.title}' has {len(series.values)} values for "
                    f"{len(chart.periods)} periods"
                )
    return problems


def _nominal_warnings(charts: list[Chart]) -> list[ToolWarning]:
    """Money compared across periods without inflation: a flat nominal line can be a real fall."""
    money = re.compile(r"r\$|brl|reais", re.IGNORECASE)
    nominal = [
        f"'{s.label}'"
        for chart in charts
        if money.search(chart.unit) and not re.search(r"por us\$|per usd|/us\$", chart.unit, re.IGNORECASE)
        for s in chart.series
        if not s.real_terms and sum(v is not None for v in s.values) > 1
    ]
    if not nominal:
        return []
    message = (
        f"{', '.join(nominal)} compare reais across periods in nominal terms. Adjust with adjust_for_inflation, "
        "or say in the conclusion why inflation does not change the reading"
    )
    return [ToolWarning(code="nominal_values", message=message)]


def _unfetched_warnings(unknowns: list[Unknown]) -> list[ToolWarning]:
    unfetched = [u.what for u in unknowns if u.reason == "not_fetched"]
    if not unfetched:
        return []
    message = (
        f"Lastro has data for: {'; '.join(unfetched)}. Fetch it and present again, "
        "or say in the conclusion why it is not needed"
    )
    return [ToolWarning(code="partial_data", message=message)]
