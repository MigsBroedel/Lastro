"""Company and financial statement tools (CVM)."""

from datetime import date
from pathlib import Path
from typing import Annotated, Literal

import duckdb
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from lastro.domain.statements import Statement, as_reported, statement_at, statement_for_period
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
from lastro.mcp_server.contracts import (
    AccountData,
    CompanyData,
    CompanyDisclosures,
    CompanyFilings,
    DisclosureData,
    FilingData,
    FinancialStatementData,
    SourceRef,
    ToolResponse,
    ToolWarning,
)
from lastro.mcp_server.tracing import trace_tool_call
from lastro.storage import cvm
from lastro.storage.cvm import Basis, Company, StatementLine

StatementName = Literal["balance_sheet", "income_statement", "comprehensive_income", "cash_flow", "value_added"]
# First digit of CVM account codes.
ACCOUNT_GROUPS: dict[StatementName, list[str]] = {
    "balance_sheet": ["1", "2"],
    "income_statement": ["3"],
    "comprehensive_income": ["4"],
    "cash_flow": ["6"],
    "value_added": ["7"],
}
DATASET_NAMES = {
    "CAD": "Company registry",
    "FCA": "Registration forms: securities and tickers",
    "DFP": "Index of annual filings",
    "ITR": "Index of quarterly filings",
    "IPE": "Index of disclosures (IPE)",
}


def register_company_tools(server: MCPServer, database: Path) -> None:
    @server.tool(annotations=READ_ONLY)
    def search_companies(
        query: CompanyArgument,
        include_inactive: Annotated[bool, Field(description="Include companies no longer registered")] = False,
        limit: Annotated[int, Field(ge=1, le=50)] = 10,
    ) -> ToolResponse[list[CompanyData]]:
        """Find companies that file with CVM, the Brazilian securities regulator.

        Tickers are known from 2018 on. A former ticker (ELET3) finds the company under its new name.
        """
        with trace_tool_call("search_companies", query=query) as trace, open_database(database) as connection:
            found = cvm.find_by_identifier(connection, query) or cvm.find_by_name(
                connection, query, include_inactive=include_inactive, limit=limit
            )
            trace["companies"] = len(found)
            sources = _file_sources(
                connection, [("CAD", None), *(("FCA", y) for y in cvm.ticker_form_years(connection, found))]
            )
            return ToolResponse(
                data=[
                    CompanyData(
                        company_id=company.company_id,
                        name=company.name,
                        trade_name=company.trade_name,
                        cnpj=company.cnpj,
                        tickers=company.tickers,
                        former_tickers=company.former_tickers,
                        sector=company.sector,
                        is_active=company.is_active,
                    )
                    for company in found
                ],
                provenance=sources,
                warnings=staleness(min(source.retrieved_at for source in sources)),
                as_of=sources[0].period_end,
                trace_id=trace["trace_id"],
            )

    @server.tool(annotations=READ_ONLY)
    def list_filings(
        company: CompanyArgument,
        limit: Annotated[int, Field(ge=1, le=100)] = 12,
    ) -> ToolResponse[CompanyFilings]:
        """List a company's annual (DFP) and quarterly (ITR) filings, newest first.

        A version above 1 means the filing was resubmitted.
        """
        with trace_tool_call("list_filings", company=company) as trace, open_database(database) as connection:
            found = resolve_company(connection, company)
            filings = cvm.list_filings(connection, found, limit)
            files = sorted(
                {(filing.kind, filing.reference_date.year) for filing in filings}, key=lambda f: (-f[1], f[0])
            )
            sources = _file_sources(connection, [*files] or [("CAD", None)])
            return ToolResponse(
                data=CompanyFilings(
                    company=found.name,
                    filings=[
                        FilingData(
                            kind=filing.kind,
                            reference_date=filing.reference_date,
                            version=filing.version,
                            first_received_at=filing.first_received_at,
                            received_at=filing.received_at,
                            url=filing.url,
                        )
                        for filing in filings
                    ],
                ),
                provenance=sources,
                warnings=staleness(min(source.retrieved_at for source in sources)),
                as_of=filings[0].reference_date if filings else None,
                trace_id=trace["trace_id"],
            )

    @server.tool(annotations=READ_ONLY)
    def list_disclosures(
        company: CompanyArgument,
        start: Annotated[date | None, Field(description="Delivered on or after this day")] = None,
        end: Annotated[date | None, Field(description="Delivered on or before this day")] = None,
        text: Annotated[
            str | None, Field(description="Words in the category or subject, e.g. 'fato relevante', 'dividendos'")
        ] = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 20,
    ) -> ToolResponse[CompanyDisclosures]:
        """List documents a company delivered to CVM: material facts, notices to the market, meeting minutes.

        Returns links to the documents, not their text. From 2010 on.
        """
        arguments = {"company": company, "start": start, "end": end, "text": text}
        with trace_tool_call("list_disclosures", **arguments) as trace, open_database(database) as connection:
            if start and end and start > end:
                raise ToolError(f"start ({start}) must not be after end ({end})")
            found = resolve_company(connection, company)
            disclosures = cvm.list_disclosures(connection, found, start, end, text, limit)
            trace["disclosures"] = len(disclosures)
            years = sorted({d.file_year for d in disclosures}, reverse=True)
            sources = _file_sources(connection, [("IPE", year) for year in years]) or _file_sources(
                connection, [("CAD", None)]
            )
            return ToolResponse(
                data=CompanyDisclosures(
                    company=found.name,
                    disclosures=[
                        DisclosureData(
                            reference_date=d.reference_date,
                            received_at=d.received_at,
                            category=d.category,
                            type=d.type,
                            species=d.species,
                            subject=d.subject,
                            version=d.version,
                            url=d.url,
                        )
                        for d in disclosures
                    ],
                ),
                provenance=sources,
                warnings=staleness(min(source.retrieved_at for source in sources)),
                as_of=disclosures[0].received_at if disclosures else None,
                trace_id=trace["trace_id"],
            )

    @server.tool(annotations=READ_ONLY)
    def get_financial_statement(
        company: CompanyArgument,
        statement: StatementName,
        end: Annotated[date, Field(description="Last day of the period, or the balance sheet date")],
        start: Annotated[date | None, Field(description="First day. Required except for balance_sheet")] = None,
        basis: Basis = "consolidated",
        view: Annotated[
            Literal["latest", "as_reported"],
            Field(description="latest: includes later corrections. as_reported: from the period's own filing"),
        ] = "latest",
        max_depth: Annotated[int, Field(ge=1, le=6, description="Account detail: 3.01 is 2, 3.01.01 is 3")] = 3,
    ) -> ToolResponse[FinancialStatementData]:
        """Get a company's financial statement over exact dates, in BRL.

        Any period made of whole filed quarters works: a year, a quarter, the last 12 months.
        Periods that were not filed as such (the fourth quarter) are calculated from those that were.
        Account codes mean different things per sector: go by the account name.
        """
        arguments = {"company": company, "statement": statement, "start": start, "end": end, "basis": basis}
        with trace_tool_call("get_financial_statement", **arguments) as trace, open_database(database) as connection:
            if (start is None) != (statement == "balance_sheet"):
                raise ToolError("balance_sheet takes only `end`; every other statement needs `start` and `end`")
            if start and start > end:
                raise ToolError(f"start ({start}) must not be after end ({end})")

            found = resolve_company(connection, company)
            groups = ACCOUNT_GROUPS[statement]
            lines = cvm.statement_lines(connection, found, basis, groups)
            own_period = as_reported(lines)
            used = own_period if view == "as_reported" else lines
            result = _calculate(used, start, end)
            if result is None:
                missing = _explain_missing(found, basis, used, lines, start, end) + scale_note(connection, found)
                raise ToolError(missing)

            accounts = [a for a in result.accounts if a.code.count(".") < max_depth]
            trace["accounts"] = len(accounts)
            sources = [cvm.filing_source(connection, part.sample) for part in result.parts]
            conflicts = [c for part in result.parts for c in cvm.conflicting_accounts(connection, part.sample, groups)]
            warnings = staleness(sources[0].ingested_at) + _statement_warnings(result, conflicts)
            warnings += vintage_warnings(found, result.vintage) + scale_warnings(connection, found, start or end)
            if view == "latest":
                warnings += _restatement(result, _calculate(own_period, start, end))

            return ToolResponse(
                data=FinancialStatementData(
                    company_id=found.company_id,
                    company=found.name,
                    statement=statement,
                    basis=basis,
                    period_start=start,
                    period_end=end,
                    accounts=[AccountData(code=a.code, name=a.name, value=a.value, unit=a.unit) for a in accounts],
                ),
                provenance=[
                    SourceRef(
                        id=f"src{number}",
                        source="CVM",
                        dataset=f"{part.sample.kind} {part.sample.reference_date}",
                        url=source.file_url,
                        period_start=part.sample.period_start,
                        period_end=part.sample.period_end,
                        retrieved_at=source.ingested_at,
                        source_updated_at=source.file_updated_at,
                        filing_url=source.filing_url,
                        filing_version=part.sample.version,
                    )
                    for number, (part, source) in enumerate(zip(result.parts, sources, strict=True), start=1)
                ],
                warnings=warnings,
                as_of=end,
                trace_id=trace["trace_id"],
            )


def _calculate(lines: list[StatementLine], start: date | None, end: date) -> Statement | None:
    return statement_for_period(lines, start, end) if start else statement_at(lines, end)


def _explain_missing(
    company: Company,
    basis: Basis,
    lines: list[StatementLine],
    every: list[StatementLine],
    start: date | None,
    end: date,
) -> str:
    """`lines` were used for the calculation; `every` includes values later filings show for earlier periods."""
    if not every:
        other = "individual" if basis == "consolidated" else "consolidated"
        return f"{company.name} has no {basis} data for this statement. Try basis='{other}'."
    if len(lines) < len(every) and _calculate(every, start, end):
        return (
            f"{company.name} filed this period only as the previous-period column of a later filing. Use view='latest'."
        )
    periods = sorted({(line.period_end, line.period_start) for line in lines}, reverse=True)[:8]
    listed = ", ".join(f"{start} to {end}" if start else f"{end}" for end, start in periods)
    return f"{company.name} has no filings that produce exactly this period. Latest filed: {listed}"


def _statement_warnings(result: Statement, conflicts: list[str]) -> list[ToolWarning]:
    warnings = []
    if len(result.parts) > 1:
        steps = " ".join(
            f"{'+' if part.sign > 0 else '-'} ({part.sample.period_start} to {part.sample.period_end})"
            for part in result.parts
        )
        message = f"Calculated from filed periods: {steps}."
        if result.omitted:
            message += (
                f" {result.omitted} accounts left out: the company renamed them between filings, or they are per share."
            )
        warnings.append(ToolWarning(code="derived_value", message=message))
    if conflicts:
        message = f"Left out because CVM published several values for them: {', '.join(sorted(set(conflicts)))}"
        warnings.append(ToolWarning(code="partial_data", message=message))
    return warnings


def _restatement(latest: Statement, original: Statement | None) -> list[ToolWarning]:
    if original is None:
        return []
    before = {(a.code, a.name): a.value for a in original.accounts}
    changed = [a.code for a in latest.accounts if before.get((a.code, a.name), a.value) != a.value]
    if not changed:
        return []
    message = f"{len(changed)} accounts were changed by later filings. Use view='as_reported' for the original values."
    return [ToolWarning(code="restated", message=message)]


def _file_sources(connection: duckdb.DuckDBPyConnection, files: list[tuple[str, int | None]]) -> list[SourceRef]:
    """References to the ingested files themselves: for data that is not a statement value."""
    refs = []
    for number, file in enumerate(cvm.source_files(connection, files), start=1):
        refs.append(
            SourceRef(
                id=f"src{number}",
                source="CVM",
                dataset=f"{DATASET_NAMES[file.dataset]}{f' {file.year}' if file.year else ''}",
                url=file.url,
                period_start=date(file.year, 1, 1) if file.year else None,
                period_end=min(date(file.year, 12, 31), file.updated_at.date())
                if file.year
                else file.updated_at.date(),
                retrieved_at=file.ingested_at,
                source_updated_at=file.updated_at,
            )
        )
    return refs
