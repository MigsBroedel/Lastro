"""Company and financial statement tools (CVM)."""

from datetime import date
from pathlib import Path
from typing import Annotated, Literal, get_args

import duckdb
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from lastro.domain.accounts import Selection, breakdown_issues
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
    AuditorData,
    CapitalData,
    CompanyData,
    CompanyDisclosures,
    CompanyFilings,
    CompanyProfile,
    DisclosureData,
    FilingData,
    FinancialStatementData,
    ProfileSection,
    ReferenceFormData,
    RelatedPartyData,
    RemunerationData,
    ShareholderData,
    SourceRef,
    StatementPeriod,
    ToolResponse,
    ToolWarning,
)
from lastro.mcp_server.tracing import trace_tool_call
from lastro.storage import cvm
from lastro.storage.cvm import Basis, Company, Shareholder, StatementLine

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
    "FRE": "Reference forms (FRE)",
}
PERSON_TYPES: dict[str | None, Literal["individual", "entity"] | None] = {
    "PF": "individual",
    "PJ": "entity",
    None: None,
}


def register_company_tools(server: MCPServer, database: Path) -> None:
    @server.tool(annotations=READ_ONLY)
    def search_companies(
        query: CompanyArgument,
        include_inactive: Annotated[bool, Field(description="Include companies no longer registered")] = False,
        limit: Annotated[int, Field(ge=1, le=50, description="Most companies to return")] = 10,
    ) -> ToolResponse[list[CompanyData]]:
        """Find companies that file with CVM, the Brazilian securities regulator, by ticker, CNPJ, CVM code or name.

        Use it when a name is ambiguous ("banco", "energia") or to check a company's identifiers, sector and
        whether it is still registered. Other tools already accept a ticker, CNPJ or name directly, so there is no
        need to call this first when the company is clear. It does not return financial data.

        Tickers are known from 2018 on. A former ticker (ELET3) finds the company under its new name. Companies no
        longer registered are left out unless include_inactive is true.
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
        limit: Annotated[int, Field(ge=1, le=100, description="Most filings to return, newest first")] = 12,
    ) -> ToolResponse[CompanyFilings]:
        """List a company's annual (DFP) and quarterly (ITR) financial statement filings, newest first.

        Use it to see which periods exist before asking for statements, such as the latest quarter filed. It does
        not return the numbers: use get_financial_statement for those. A version above 1 means the filing was
        resubmitted, which may restate earlier values.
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
        limit: Annotated[int, Field(ge=1, le=100, description="Most documents to return, newest first")] = 20,
    ) -> ToolResponse[CompanyDisclosures]:
        """List documents a company delivered to CVM: material facts, notices to the market, meeting minutes.

        Use it to find events that explain a change in the numbers, such as an acquisition, a restructuring or a
        dividend decision, by filtering on dates and words. It returns links to the documents with their category
        and subject, not their text, so it cannot say what a document contains beyond its subject. From 2010 on.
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
    def get_company_profile(
        company: CompanyArgument,
        year: Annotated[
            int | None, Field(ge=2010, description="Year of the reference form. Default: the latest delivered")
        ] = None,
        sections: Annotated[
            list[ProfileSection] | None,
            Field(description="Parts to return. Default: all. Ask only for what is needed: ownership can be large"),
        ] = None,
        ownership_depth: Annotated[
            int, Field(ge=1, le=20, description="Ownership levels: 1 is the company's own shareholders, 2 adds theirs")
        ] = 2,
        max_transactions: Annotated[int, Field(ge=1, le=100, description="Related-party transactions to list")] = 20,
    ) -> ToolResponse[CompanyProfile]:
        """Get a company's reference form (Formulário de Referência): share capital, ownership, auditors,
        management pay per body, and related-party transactions. From 2010 on.

        Ownership is a tree: each shareholder lists its own owners, down to the individuals who control it.
        Percentages and share counts below the first level are of the owner directly above, not of the company.
        Individuals are named only when CVM requires it (controllers, holders of 5% or more of a class); the
        others under the same owner are summed into one unnamed row.
        Pay marked "forecast" is the current year's budget, not what was paid.
        """
        wanted = set(sections or get_args(ProfileSection))
        arguments = {"company": company, "year": year, "sections": sorted(wanted), "ownership_depth": ownership_depth}
        with trace_tool_call("get_company_profile", **arguments) as trace, open_database(database) as connection:
            found = resolve_company(connection, company)
            form = cvm.reference_form(connection, found, year)
            if form is None:
                years = cvm.reference_form_years(connection, found)
                if not years:
                    raise ToolError(f"{found.name} has no reference form (FRE) in the local CVM data.")
                listed = ", ".join(str(y) for y in years[:15])
                raise ToolError(f"{found.name} has no reference form for {year}. Years available: {listed}")
            trace["form"] = f"{form.document_id} v{form.version}"
            warnings = _version_warnings(form)
            profile = CompanyProfile(
                company_id=found.company_id,
                company=found.name,
                form=ReferenceFormData(
                    reference_date=form.reference_date, version=form.version, received_at=form.received_at, url=form.url
                ),
                capital=None,
                shareholders=None,
                auditors=None,
                remuneration=None,
                related_party_transactions=None,
                related_party_transactions_total=None,
            )
            if "capital" in wanted:
                profile.capital = _capital(cvm.form_capital(connection, form))
            if "ownership" in wanted:
                tree = _ownership_tree(cvm.form_shareholders(connection, form))
                profile.shareholders, hidden = _cut_ownership(tree, ownership_depth)
                if hidden:
                    message = f"{hidden} ownership rows below level {ownership_depth} left out. Raise ownership_depth."
                    warnings.append(ToolWarning(code="truncated", message=message))
            if "auditors" in wanted:
                profile.auditors = _auditors(cvm.form_auditors(connection, form))
            if "remuneration" in wanted:
                profile.remuneration = _remuneration(cvm.form_remuneration(connection, form))
            if "related_parties" in wanted:
                transactions, total = cvm.form_related_parties(connection, form, max_transactions)
                profile.related_party_transactions = _related_parties(transactions)
                profile.related_party_transactions_total = total
                if len(transactions) < total:
                    message = (
                        f"Showing the {len(transactions)} biggest of {total} related-party transactions. "
                        "Raise max_transactions."
                    )
                    warnings.append(ToolWarning(code="truncated", message=message))
            source = _file_sources(connection, [("FRE", form.file_year)])[0].model_copy(
                update={"filing_url": form.url, "filing_version": form.version}
            )
            return ToolResponse(
                data=profile,
                provenance=[source],
                warnings=warnings + staleness(source.retrieved_at),
                as_of=form.reference_date,
                trace_id=trace["trace_id"],
            )

    @server.tool(annotations=READ_ONLY)
    def get_financial_statement(
        company: CompanyArgument,
        statement: Annotated[StatementName, Field(description="Which statement")],
        end: Annotated[date, Field(description="Last day of the period, or the balance sheet date")],
        start: Annotated[
            date | None,
            Field(description="First day. Required, except for a balance_sheet on one date (split_by='none')"),
        ] = None,
        split_by: Annotated[
            Literal["none", "year"],
            Field(description="year: one value per calendar year between start and end, in a single call"),
        ] = "none",
        basis: Annotated[
            Basis, Field(description="consolidated: the group. individual: the parent company alone")
        ] = "consolidated",
        view: Annotated[
            Literal["latest", "as_reported"],
            Field(description="latest: includes later corrections. as_reported: from the period's own filing"),
        ] = "latest",
        codes: Annotated[
            list[str] | None,
            Field(max_length=20, description="Only these accounts and everything below them: ['3.06', '2.01.04']"),
        ] = None,
        names: Annotated[
            list[str] | None,
            Field(
                max_length=20,
                description="Only accounts whose name has all these words, in any order, ignoring accents and case: "
                "['perda esperada'] finds '(Perda) de Crédito Esperada'. Combined with codes, an account matching "
                "either is kept",
            ),
        ] = None,
        max_depth: Annotated[
            int | None,
            Field(
                ge=1,
                le=6,
                description="Account detail: 3.01 is 2, 3.01.01 is 3. Default 3, or no limit with codes or names",
            ),
        ] = None,
        omit_zero_rows: Annotated[
            bool,
            Field(
                description="Leave out accounts that are 0 or null in every period, except those named in codes "
                "or names. Warnings still report breakdowns the company left blank"
            ),
        ] = True,
    ) -> ToolResponse[FinancialStatementData]:
        """Get a company's financial statement as filed with CVM, in BRL, over exact dates.

        Use it for the numbers behind a question about one company: revenue, costs, financial income and expenses,
        provisions, taxes, debt, cash. To compare companies or get ready-made indicators (margins, ROE, net debt),
        use compare_companies. It does not return explanatory notes (debt by currency, the breakdown of financial
        expenses, segments), stock prices or forecasts.

        Any period made of whole filed quarters works: a year, a quarter, the last 12 months, the first nine
        months. A period not filed as such (the fourth quarter) is calculated from those that were, and a warning
        says how. For several years, pass split_by="year" with start and end: each account gets one value per
        entry of `periods`. A year cut short by start, end or today covers only that part (2026-01-01 to
        2026-09-30 is nine months). Each row is one code with one name: an account renamed between years shows up as
        two rows with the same code, each with nulls in the other's years.

        Account codes mean different things per sector (banks, insurers and other companies use different
        layouts), and an account can move to another code between years: go by the account name. To get a few
        accounts at full detail without the rest, pass codes or names; otherwise raise max_depth for more detail. With view="latest" a value may come
        from a later filing that restated it, and a year-end balance sheet may come from the next quarterly filing,
        which repeats it as its comparative column. `provenance` names the filing behind each period.

        Values are nominal, as filed. To compare years in real terms, pass them to adjust_for_inflation.
        """
        arguments = {
            "company": company,
            "statement": statement,
            "start": start,
            "end": end,
            "basis": basis,
            "split_by": split_by,
            "codes": codes,
            "names": names,
            "max_depth": max_depth,
        }
        with trace_tool_call("get_financial_statement", **arguments) as trace, open_database(database) as connection:
            point_in_time = statement == "balance_sheet"
            if split_by == "none" and (start is None) != point_in_time:
                raise ToolError("balance_sheet takes only `end`; every other statement needs `start` and `end`")
            if split_by == "year" and start is None:
                raise ToolError("split_by='year' needs `start` and `end`: the first and last day to cover")
            if start and start > end:
                raise ToolError(f"start ({start}) must not be after end ({end})")
            periods = _periods(start, end, point_in_time, split_by)
            if len(periods) > MAX_YEARS:
                raise ToolError(f"split_by='year' covers at most {MAX_YEARS} years; this asks for {len(periods)}")

            found = resolve_company(connection, company)
            groups = ACCOUNT_GROUPS[statement]
            lines = cvm.statement_lines(connection, found, basis, groups)
            own_period = as_reported(lines)
            used = own_period if view == "as_reported" else lines

            labels = [str(e.year) if split_by == "year" else "" for _, e in periods]
            results = [_calculate(used, s, e) for s, e in periods]
            found_periods = [(label, period, r) for label, period, r in zip(labels, periods, results, strict=True) if r]
            if not found_periods:
                s, e = periods[0]
                raise ToolError(_explain_missing(found, basis, used, lines, s, e) + scale_note(connection, found))

            selection = Selection.of(codes, names)
            depth = max_depth or (99 if selection else 3)
            accounts, omitted_zero = _account_rows(results, selection, depth, omit_zero_rows)
            shown = {(a.code, a.name) for a in accounts}

            warnings: list[ToolWarning] = _unmatched(codes, names, accounts)
            missing = [label for label, r in zip(labels, results, strict=True) if r is None]
            if missing:
                message = f"Not filed for {', '.join(missing)}: those values are null. Ask for one year to see why"
                warnings.append(ToolWarning(code="partial_data", message=message))
            provenance: list[SourceRef] = []
            for label, (s, e), result in found_periods:
                sources = [cvm.filing_source(connection, part.sample) for part in result.parts]
                conflicts = [
                    c for part in result.parts for c in cvm.conflicting_accounts(connection, part.sample, groups)
                ]
                found_warnings = _statement_warnings(result, conflicts) + vintage_warnings(found, result.vintage)
                if view == "latest":
                    found_warnings += _restatement(result, _calculate(own_period, s, e), shown)
                if not provenance:
                    warnings += staleness(sources[0].ingested_at) + scale_warnings(connection, found, s or e)
                warnings += [
                    ToolWarning(code=w.code, message=f"{label}: {w.message}" if label else w.message)
                    for w in found_warnings
                ]
                provenance += [
                    SourceRef(
                        id=f"src{len(provenance) + number}",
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
                ]

            warnings += _breakdown_warnings(labels, results, {code for code, _ in shown})
            trace["accounts"] = len(accounts)
            trace["periods"] = len(periods)
            return ToolResponse(
                data=FinancialStatementData(
                    company_id=found.company_id,
                    company=found.name,
                    statement=statement,
                    basis=basis,
                    periods=[StatementPeriod(start=s, end=e) for s, e in periods],
                    accounts=accounts,
                    zero_rows_omitted=omitted_zero,
                ),
                provenance=provenance,
                warnings=warnings,
                as_of=end,
                trace_id=trace["trace_id"],
            )


MAX_YEARS = 15
RESTATED_LISTED = 10


def _periods(
    start: date | None, end: date, point_in_time: bool, split_by: Literal["none", "year"]
) -> list[tuple[date | None, date]]:
    """The periods to calculate. A balance sheet is a date, so each period keeps only its last day."""
    if split_by == "none" or start is None:
        return [(start, end)]
    years = [(max(start, date(y, 1, 1)), min(end, date(y, 12, 31))) for y in range(start.year, end.year + 1)]
    return [(None if point_in_time else s, e) for s, e in years]


def _account_rows(
    results: list[Statement | None], selection: Selection, max_depth: int, omit_zero_rows: bool
) -> tuple[list[AccountData], int]:
    """One row per account, with a value per period, and how many all-zero rows were left out.

    Rows are keyed by code and name together. Below the standard levels, a company may reuse a code for a different
    account from one year to the next, so a code alone could put two accounts on one row.
    """
    rows: dict[tuple[str, str], AccountData] = {}
    for index, result in enumerate(results):
        for account in result.accounts if result else []:
            if account.code.count(".") >= max_depth:
                continue
            if selection and not (selection.code_matches(account.code) or selection.name_matches(account.name)):
                continue
            row = rows.setdefault(
                (account.code, account.name),
                AccountData(code=account.code, name=account.name, unit=account.unit, values=[None] * len(results)),
            )
            row.values[index] = account.value
    kept = [
        row for row in rows.values() if not omit_zero_rows or any(row.values) or selection.asked_for(row.code, row.name)
    ]
    kept.sort(key=lambda row: ([int(part) for part in row.code.split(".")], row.name))
    return kept, len(rows) - len(kept)


def _unmatched(codes: list[str] | None, names: list[str] | None, accounts: list[AccountData]) -> list[ToolWarning]:
    """A selector that found nothing must say so: an empty list would read as "the company has none"."""
    missed = [c for c in codes or [] if not any(Selection.of([c], None).code_matches(a.code) for a in accounts)]
    missed += [n for n in names or [] if not any(Selection.of(None, [n]).name_matches(a.name) for a in accounts)]
    if not missed:
        return []
    message = f"Nothing matched {', '.join(missed)}. Look the account up by name without codes, or with fewer words"
    return [ToolWarning(code="partial_data", message=message)]


def _breakdown_warnings(labels: list[str], results: list[Statement | None], shown: set[str]) -> list[ToolWarning]:
    """Breakdowns of the accounts shown that do not add up to them, with the years where that happens."""
    blank: dict[str, list[str]] = {}
    inconsistent: dict[str, list[str]] = {}
    for label, result in zip(labels, results, strict=True):
        if result is None:
            continue
        issues = breakdown_issues(result.accounts)
        for code in issues.blank:
            if code in shown:
                blank.setdefault(code, []).append(label)
        for code in issues.inconsistent:
            if code in shown:
                inconsistent.setdefault(code, []).append(label)

    def listed(found: dict[str, list[str]]) -> str:
        return ", ".join(f"{code} ({', '.join(years)})" if any(years) else code for code, years in found.items())

    warnings = []
    if inconsistent:
        message = (
            f"The accounts below {listed(inconsistent)} do not add up to it in the company's filing. "
            "Use the account itself and say the filing is inconsistent"
        )
        warnings.append(ToolWarning(code="partial_data", message=message))
    if blank:
        message = (
            f"The breakdown of {listed(blank)} is all 0 while the account is not: the company did not fill it in. "
            "Use the account itself; its parts are unknown, not zero"
        )
        warnings.append(ToolWarning(code="partial_data", message=message))
    return warnings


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


def _restatement(latest: Statement, original: Statement | None, shown: set[tuple[str, str]]) -> list[ToolWarning]:
    """Restated accounts among those shown, named, so the model knows whether the ones it uses changed."""
    if original is None:
        return []
    before = {(a.code, a.name): a.value for a in original.accounts}
    changed = [
        a.code
        for a in latest.accounts
        if (a.code, a.name) in shown and before.get((a.code, a.name), a.value) != a.value
    ]
    if not changed:
        return []
    listed = ", ".join(changed[:RESTATED_LISTED]) + (
        f" and {len(changed) - RESTATED_LISTED} more" if len(changed) > RESTATED_LISTED else ""
    )
    message = f"Changed by later filings: {listed}. Use view='as_reported' for the original values."
    return [ToolWarning(code="restated", message=message)]


def _ownership_tree(rows: list[Shareholder]) -> list[ShareholderData]:
    """Nest each shareholder under the one it owns part of. Labels ("Outros", "Ações Tesouraria") holding
    nothing are left out: CVM repeats them, empty, under every owner."""
    children: dict[str | None, list[Shareholder]] = {}
    for row in rows:
        children.setdefault(row.parent_id, []).append(row)

    def build(parent_id: str | None, seen: frozenset[str]) -> list[ShareholderData]:
        nodes = []
        for row in children.get(parent_id, []):
            if row.shareholder_id in seen:  # a malformed form could loop
                continue
            owners = build(row.shareholder_id, seen | {row.shareholder_id}) if row.shareholder_id else []
            empty = row.common_shares == row.preferred_shares == row.total_shares == 0 and row.total_pct == 0
            if row.person_type is None and row.individuals_aggregated is None and empty and not owners:
                continue
            nodes.append(
                ShareholderData(
                    name=row.name,
                    person_type=PERSON_TYPES.get(row.person_type),
                    common_pct=row.common_pct,
                    preferred_pct=row.preferred_pct,
                    total_pct=row.total_pct,
                    common_shares=row.common_shares,
                    preferred_shares=row.preferred_shares,
                    total_shares=row.total_shares,
                    is_controller=row.is_controller,
                    in_shareholder_agreement=row.in_shareholder_agreement,
                    individuals_aggregated=row.individuals_aggregated,
                    owners=owners,
                )
            )
        return nodes

    return build(None, frozenset())


def _cut_ownership(nodes: list[ShareholderData], depth: int) -> tuple[list[ShareholderData], int]:
    """Keep `depth` levels. Each kept row says how many rows below it were left out."""
    kept, hidden = [], 0
    for node in nodes:
        if depth == 1:
            below = _count(node.owners)
            kept.append(node.model_copy(update={"owners": [], "owners_not_shown": below}))
        else:
            owners, below = _cut_ownership(node.owners, depth - 1)
            kept.append(node.model_copy(update={"owners": owners, "owners_not_shown": below}))
        hidden += below
    return kept, hidden


def _count(nodes: list[ShareholderData]) -> int:
    return sum(1 + _count(node.owners) for node in nodes)


def _version_warnings(form: cvm.ReferenceForm) -> list[ToolWarning]:
    if form.newest_version <= form.version:
        return []
    message = (
        f"CVM's index lists version {form.newest_version} of this form, but its data files still hold version "
        f"{form.version}, which is what is shown."
    )
    return [ToolWarning(code="partial_data", message=message)]


def _capital(rows: list[cvm.Capital]) -> list[CapitalData]:
    return [
        CapitalData(
            type=c.capital_type,
            approved_at=c.approved_at,
            amount=c.amount,
            common_shares=c.common_shares,
            preferred_shares=c.preferred_shares,
            total_shares=c.total_shares,
        )
        for c in rows
    ]


def _auditors(rows: list[cvm.Auditor]) -> list[AuditorData]:
    return [
        AuditorData(
            name=a.name,
            cnpj=a.cnpj,
            cvm_code=a.cvm_code,
            hired_at=a.hired_at,
            ended_at=a.ended_at,
            services=a.services,
            fees_as_reported=a.fees_as_reported,
        )
        for a in rows
    ]


def _remuneration(rows: list[cvm.Remuneration]) -> list[RemunerationData]:
    return [
        RemunerationData(
            period_start=r.period_start,
            period_end=r.period_end,
            status="forecast" if r.is_forecast else "actual",
            body=r.body,
            members=r.members,
            paid_members=r.paid_members,
            salary=r.salary,
            benefits=r.benefits,
            committees=r.committees,
            other_fixed=r.other_fixed,
            bonus=r.bonus,
            profit_sharing=r.profit_sharing,
            meetings=r.meetings,
            commissions=r.commissions,
            other_variable=r.other_variable,
            post_employment=r.post_employment,
            termination=r.termination,
            share_based=r.share_based,
            total=r.total,
        )
        for r in rows
    ]


def _related_parties(rows: list[cvm.RelatedPartyTransaction]) -> list[RelatedPartyData]:
    return [
        RelatedPartyData(
            counterparty=t.counterparty,
            transaction_date=t.transaction_date,
            subject=t.subject,
            amount=t.amount,
            balance_as_reported=t.balance_as_reported,
            interest_rate_as_reported=t.interest_rate_as_reported,
        )
        for t in rows
    ]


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
