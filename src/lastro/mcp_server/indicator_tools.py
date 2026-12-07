"""Indicators and company comparison (CVM)."""

from datetime import date
from pathlib import Path
from typing import Annotated

import duckdb
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from lastro.domain.indicators import METHODOLOGY, Analysis, analyze
from lastro.domain.statements import as_reported
from lastro.mcp_server.company_access import (
    READ_ONLY,
    CompanyArgument,
    open_database,
    resolve_company,
    scale_note,
    scale_warnings,
    staleness,
    vintage_warnings,
)
from lastro.mcp_server.contracts import CompanyIndicators, ComparisonData, SourceRef, ToolResponse, ToolWarning
from lastro.mcp_server.tracing import trace_tool_call
from lastro.storage import cvm
from lastro.storage.cvm import Basis, Company, StatementLine

ACCOUNT_GROUPS = ["1", "2", "3", "7"]  # balance sheet, income statement, value added
BASES: tuple[Basis, ...] = ("consolidated", "individual")


def register_indicator_tools(server: MCPServer, database: Path) -> None:
    @server.resource("lastro://methodology/indicators", mime_type="text/markdown")
    def indicator_methodology() -> str:
        """Formula of every indicator returned by compare_companies."""
        return METHODOLOGY

    @server.tool(annotations=READ_ONLY)
    def compare_companies(
        companies: Annotated[
            list[CompanyArgument], Field(min_length=1, max_length=10, description="Tickers, CNPJs or names")
        ],
        start: Annotated[date, Field(description="First day of the period")],
        end: Annotated[date, Field(description="Last day of the period")],
    ) -> ToolResponse[ComparisonData]:
        """Margins, ROE, net debt/EBITDA and growth of one or more companies over exactly the same period.

        Use it for ready-made indicators, of one company or to compare several. It covers one period per call; for
        a company's history, call it once per year or use get_financial_statement with split_by="year". It does
        not include the financial result (financial income minus expenses): take that from the income statement.
        Banks and insurers get only ROE and net income growth, because margins and EBITDA do not apply to them.

        Any period made of whole filed quarters works. ROE and net debt/EBITDA need 12 months. Growth compares with
        the same period one year earlier. A balance sheet figure (equity, net debt) is taken at the period's last
        day and may come from a later filing that repeats it. Formulas: lastro://methodology/indicators
        """
        arguments = {"companies": companies, "start": start, "end": end}
        with trace_tool_call("compare_companies", **arguments) as trace, open_database(database) as connection:
            if start > end:
                raise ToolError(f"start ({start}) must not be after end ({end})")
            found = {company.company_id: company for company in (resolve_company(connection, c) for c in companies)}
            rows: list[CompanyIndicators] = []
            sources: list[SourceRef] = []
            warnings: list[ToolWarning] = []
            missing: list[str] = []
            for company in found.values():
                result = _analyze(connection, company, start, end)
                if isinstance(result, str):
                    missing.append(result)
                    continue
                basis, lines, analysis = result
                refs = _sources(connection, analysis, len(sources) + 1)
                sources += refs
                warnings += _warnings(connection, company, lines, analysis, start, end)
                rows.append(
                    CompanyIndicators(
                        company_id=company.company_id,
                        company=company.name,
                        basis=basis,
                        figures=analysis.figures,
                        indicators=analysis.indicators,
                        unavailable=analysis.unavailable,
                        source_refs=[ref.id for ref in refs],
                    )
                )
            if missing:
                raise ToolError(
                    "Every company needs the same period. Change the dates or leave out: " + "; ".join(missing)
                )
            trace["companies_found"] = len(rows)
            return ToolResponse(
                data=ComparisonData(period_start=start, period_end=end, companies=rows),
                provenance=sources,
                warnings=staleness(min(source.retrieved_at for source in sources)) + warnings,
                as_of=end,
                trace_id=trace["trace_id"],
            )


def _analyze(
    connection: duckdb.DuckDBPyConnection, company: Company, start: date, end: date
) -> tuple[Basis, list[StatementLine], Analysis] | str:
    """Consolidated when possible. If neither basis has the period, says which ones were filed."""
    periods: set[tuple[date, date]] = set()
    for basis in BASES:
        lines = cvm.statement_lines(connection, company, basis, ACCOUNT_GROUPS)
        analysis = analyze(lines, start, end)
        if analysis:
            return basis, lines, analysis
        periods |= {(line.period_end, line.period_start) for line in lines if line.period_start}
    latest = ", ".join(f"{first} to {last}" for last, first in sorted(periods, reverse=True)[:4])
    return f"{company.name} (latest filed: {latest or 'none'}.{scale_note(connection, company)})"


def _sources(connection: duckdb.DuckDBPyConnection, analysis: Analysis, first_id: int) -> list[SourceRef]:
    """One reference per filing, covering every date used from it."""
    filings: dict[tuple[str, str, date, int], list[StatementLine]] = {}
    for part in analysis.parts:
        line = part.sample
        filings.setdefault((line.cd_cvm, line.kind, line.reference_date, line.version), []).append(line)
    refs = []
    for number, lines in enumerate(filings.values(), start=first_id):
        source = cvm.filing_source(connection, lines[0])
        refs.append(
            SourceRef(
                id=f"src{number}",
                source="CVM",
                dataset=f"{lines[0].kind} {lines[0].reference_date}",
                url=source.file_url,
                period_start=min(line.period_start or line.period_end for line in lines),
                period_end=max(line.period_end for line in lines),
                retrieved_at=source.ingested_at,
                source_updated_at=source.file_updated_at,
                filing_url=source.filing_url,
                filing_version=lines[0].version,
            )
        )
    return refs


def _warnings(
    connection: duckdb.DuckDBPyConnection,
    company: Company,
    lines: list[StatementLine],
    analysis: Analysis,
    start: date,
    end: date,
) -> list[ToolWarning]:
    warnings = vintage_warnings(company, analysis.vintage) + scale_warnings(connection, company, start)
    conflicts = {c for p in analysis.parts for c in cvm.conflicting_accounts(connection, p.sample, ACCOUNT_GROUPS)}
    if conflicts:
        message = f"{company.name}: left out because CVM published several values: {', '.join(sorted(conflicts))}"
        warnings.append(ToolWarning(code="partial_data", message=message))
    original = analyze(as_reported(lines), start, end)
    if original:
        before = {**original.figures, **original.indicators}
        now = {**analysis.figures, **analysis.indicators}
        changed = [name for name, value in now.items() if before.get(name, value) != value]
        if changed:
            message = f"{company.name}: later filings changed {', '.join(changed)}. The latest values are shown."
            warnings.append(ToolWarning(code="restated", message=message))
    return warnings
