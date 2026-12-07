"""Queries over the local CVM database."""

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

import duckdb

Basis = Literal["consolidated", "individual"]
Unit = Literal["BRL", "BRL_per_share"]


class DatabaseMissing(Exception):
    """The local database has not been built yet."""


@dataclass(frozen=True, slots=True)
class Company:
    company_id: str
    cnpj: str
    name: str
    trade_name: str | None
    sector: str | None
    is_active: bool | None  # None: not in CVM's registry of Brazilian companies
    cvm_codes: list[str]
    tickers: list[str]
    former_tickers: list[str]


@dataclass(frozen=True, slots=True)
class Filing:
    kind: str
    reference_date: date
    version: int
    first_received_at: date
    received_at: date
    url: str


@dataclass(frozen=True, slots=True)
class StatementLine:
    cd_cvm: str
    basis: Basis
    kind: str
    reference_date: date
    version: int
    period_start: date | None  # None for balance sheets
    period_end: date
    account_code: str
    account_name: str
    is_fixed: bool
    value: Decimal
    unit: Unit


@dataclass(frozen=True, slots=True)
class Disclosure:
    reference_date: date
    received_at: date
    category: str  # e.g. "Fato Relevante", "Assembleia", "Comunicado ao Mercado"
    type: str | None
    species: str | None
    subject: str | None
    version: int
    url: str
    file_year: int  # the yearly IPE file it came from


@dataclass(frozen=True, slots=True)
class ScaleConflict:
    """A filing left out because its total assets differ about 1000 times from another filing's, same date."""

    kind: str
    reference_date: date
    period_end: date
    total_assets: Decimal
    other_total_assets: Decimal


@dataclass(frozen=True, slots=True)
class SourceFile:
    dataset: str  # CAD, FCA, DFP, ITR, IPE, FRE
    year: int | None  # None: the registry, which is a single file
    url: str
    updated_at: datetime
    ingested_at: datetime


@dataclass(frozen=True, slots=True)
class FilingSource:
    """Where the values of a filing came from."""

    file_url: str
    file_updated_at: datetime
    ingested_at: datetime
    filing_url: str


def connect(path: Path) -> duckdb.DuckDBPyConnection:
    """Open for one tool call, so a newly built database is picked up by the next one."""
    if not path.exists():
        raise DatabaseMissing
    return duckdb.connect(path, read_only=True)


_COMPANY = """
SELECT company_id, cnpj, name, trade_name, sector, is_active,
    ARRAY(SELECT cd_cvm FROM company_code WHERE company_id = company.company_id ORDER BY 1),
    ARRAY(SELECT ticker FROM ticker WHERE company_id = company.company_id AND is_current ORDER BY 1),
    ARRAY(SELECT ticker FROM ticker WHERE company_id = company.company_id AND NOT is_current ORDER BY 1)
FROM company
"""


def find_by_identifier(connection: duckdb.DuckDBPyConnection, text: str) -> list[Company]:
    """Match a ticker, CNPJ (full or first 8 characters), CVM code or company_id."""
    key = re.sub(r"[^0-9A-Z]", "", text.upper().removeprefix("CNPJ:"))
    query = f"""{_COMPANY}
        WHERE cnpj = $key OR company_id = 'cnpj:' || $key
           OR company_id IN (SELECT company_id FROM ticker WHERE ticker = $key)
           OR company_id IN (SELECT company_id FROM company_code WHERE cd_cvm = $code)"""
    # A CVM code has up to 6 digits; lpad would cut anything longer.
    code = key.zfill(6) if key.isdigit() else ""
    return [Company(*row) for row in connection.execute(query, {"key": key, "code": code}).fetchall()]


def find_by_name(
    connection: duckdb.DuckDBPyConnection, text: str, *, include_inactive: bool, limit: int
) -> list[Company]:
    """Companies whose names contain every word, ignoring accents and case."""
    query = f"""{_COMPANY}
        WHERE list_bool_and(list_transform(
            string_split_regex(trim(strip_accents(lower($text))), '\\s+'),
            lambda word: contains(strip_accents(lower(concat_ws(' ', name, trade_name))), word)
        )) AND (coalesce(is_active, true) OR $include_inactive)
        ORDER BY coalesce(is_active, true) DESC,
                 greatest(jaro_winkler_similarity(strip_accents(lower(name)), strip_accents(lower($text))),
                          jaro_winkler_similarity(strip_accents(lower(coalesce(trade_name, ''))),
                                                  strip_accents(lower($text)))) DESC,
                 company_id
        LIMIT $limit"""
    parameters = {"text": text, "include_inactive": include_inactive, "limit": limit}
    return [Company(*row) for row in connection.execute(query, parameters).fetchall()]


def list_filings(connection: duckdb.DuckDBPyConnection, company: Company, limit: int) -> list[Filing]:
    """Latest version of each filing, newest first."""
    query = """
        SELECT kind, reference_date, max(version), min(received_at), max(received_at),
               arg_max(url, (version, received_at))
        FROM filing WHERE cd_cvm IN (SELECT unnest($codes))
        GROUP BY kind, reference_date ORDER BY reference_date DESC, kind LIMIT $limit"""
    rows = connection.execute(query, {"codes": company.cvm_codes, "limit": limit}).fetchall()
    return [Filing(*row) for row in rows]


def statement_lines(
    connection: duckdb.DuckDBPyConnection, company: Company, basis: Basis, account_groups: list[str]
) -> list[StatementLine]:
    """Every value filed for the given account groups (first digit of the account code).

    Filings with a scale conflict are left out: see `scale_conflicts`.
    """
    query = """
        SELECT cd_cvm, basis, kind, reference_date, version, period_start, period_end,
               account_code, account_name, is_fixed, value, unit
        FROM statement_line AS line
        WHERE cd_cvm IN (SELECT unnest($codes)) AND basis = $basis
          AND account_code[1] IN (SELECT unnest($groups))
          AND NOT EXISTS (
              SELECT 1 FROM scale_conflict AS conflict
              WHERE conflict.cd_cvm = line.cd_cvm AND conflict.kind = line.kind
                AND conflict.reference_date = line.reference_date AND conflict.version = line.version
          )"""
    parameters = {"codes": company.cvm_codes, "basis": basis, "groups": account_groups}
    return [StatementLine(*row) for row in connection.execute(query, parameters).fetchall()]


def conflicting_accounts(
    connection: duckdb.DuckDBPyConnection, line: StatementLine, account_groups: list[str]
) -> list[str]:
    """Accounts left out of the same filing and period as `line`, because CVM published several values."""
    query = """
        SELECT DISTINCT account_code FROM statement_conflict
        WHERE cd_cvm = ? AND basis = ? AND kind = ? AND reference_date = ?
          AND period_start IS NOT DISTINCT FROM ? AND period_end = ?
          AND account_code[1] IN (SELECT unnest(?)) ORDER BY 1"""
    parameters = [
        line.cd_cvm, line.basis, line.kind, line.reference_date,
        line.period_start, line.period_end, account_groups,
    ]  # fmt: skip
    return [code for (code,) in connection.execute(query, parameters).fetchall()]


def filing_source(connection: duckdb.DuckDBPyConnection, line: StatementLine) -> FilingSource:
    query = """
        SELECT file.url, file.updated_at, file.ingested_at, filing.url
        FROM filing JOIN source_file AS file ON file.dataset = filing.kind AND file.year = year(reference_date)
        WHERE kind = ? AND cd_cvm = ? AND reference_date = ? AND version = ?
        ORDER BY received_at DESC LIMIT 1"""
    row = connection.execute(query, [line.kind, line.cd_cvm, line.reference_date, line.version]).fetchone()
    assert row, "every statement line belongs to an indexed filing"
    return FilingSource(*row)


def scale_conflicts(connection: duckdb.DuckDBPyConnection, company: Company) -> list[ScaleConflict]:
    """Filings left out of `statement_lines` because another filing shows the same date about 1000 times bigger
    or smaller: one of them was filed with the wrong scale (thousands or units), and nothing tells which."""
    query = """
        SELECT kind, reference_date, min(period_end), arg_min(total_assets, period_end),
               arg_min(other_total_assets, period_end)
        FROM scale_conflict WHERE cd_cvm IN (SELECT unnest(?))
        GROUP BY kind, reference_date ORDER BY reference_date DESC, kind"""
    return [ScaleConflict(*row) for row in connection.execute(query, [company.cvm_codes]).fetchall()]


def source_files(connection: duckdb.DuckDBPyConnection, files: list[tuple[str, int | None]]) -> list[SourceFile]:
    """The ingested files for some (dataset, year) pairs, in the order asked."""
    query = """
        SELECT dataset, year, url, updated_at, ingested_at FROM source_file
        WHERE dataset = ? AND year IS NOT DISTINCT FROM ?"""
    found = []
    for dataset, year in files:
        row = connection.execute(query, [dataset, year]).fetchone()
        if row:
            found.append(SourceFile(*row))
    return found


def ticker_form_years(connection: duckdb.DuckDBPyConnection, companies: list[Company]) -> list[int]:
    """Years of the registration forms (FCA) that last showed each ticker of these companies."""
    query = "SELECT DISTINCT last_year FROM ticker WHERE company_id IN (SELECT unnest(?)) ORDER BY 1"
    ids = [company.company_id for company in companies]
    return [year for (year,) in connection.execute(query, [ids]).fetchall()]


def list_disclosures(
    connection: duckdb.DuckDBPyConnection,
    company: Company,
    start: date | None,
    end: date | None,
    text: str | None,
    limit: int,
) -> list[Disclosure]:
    """Latest version of each disclosure delivered between `start` and `end`, newest first.

    `text` must appear (ignoring case and accents) in the category, type, species or subject.
    """
    query = """
        SELECT reference_date, received_at, category, type, species, subject, version, url, file_year
        FROM disclosure
        WHERE cd_cvm IN (SELECT unnest($codes))
          AND received_at BETWEEN coalesce($start, DATE '1900-01-01') AND coalesce($end, DATE '9999-12-31')
          AND ($text IS NULL OR contains(strip_accents(lower(concat_ws(' ', category, type, species, subject))),
                                         strip_accents(lower($text))))
        QUALIFY row_number() OVER (PARTITION BY protocol ORDER BY version DESC) = 1
        ORDER BY received_at DESC, protocol DESC LIMIT $limit"""
    parameters = {"codes": company.cvm_codes, "start": start, "end": end, "text": text, "limit": limit}
    return [Disclosure(*row) for row in connection.execute(query, parameters).fetchall()]


@dataclass(frozen=True, slots=True)
class ReferenceForm:
    document_id: str
    reference_date: date
    version: int  # the version whose data CVM's files hold
    newest_version: int  # the newest version in CVM's index; above `version` while the files catch up
    received_at: date
    url: str
    file_year: int


@dataclass(frozen=True, slots=True)
class Capital:
    capital_type: str  # e.g. "Capital Integralizado", "Capital Autorizado"
    approved_at: date | None
    amount: Decimal | None  # BRL
    common_shares: int | None
    preferred_shares: int | None
    total_shares: int | None


@dataclass(frozen=True, slots=True)
class Shareholder:
    shareholder_id: str | None  # None: individuals summed into one row
    parent_id: str | None  # the shareholder this one owns part of; None: owns the company itself
    name: str | None  # None: individuals CVM does not require to be named, summed
    person_type: str | None  # PF: individual, PJ: entity, None: a label such as "Outros"
    common_shares: int
    common_pct: Decimal
    preferred_shares: int
    preferred_pct: Decimal
    total_shares: int
    total_pct: Decimal
    is_controller: bool | None
    in_shareholder_agreement: bool | None
    individuals_aggregated: int | None


@dataclass(frozen=True, slots=True)
class Auditor:
    name: str
    cnpj: str | None
    cvm_code: str | None
    hired_at: date | None
    ended_at: date | None
    services: str | None
    fees_as_reported: str | None  # free text


@dataclass(frozen=True, slots=True)
class Remuneration:
    period_start: date
    period_end: date
    is_forecast: bool  # the current fiscal year, as planned when the form was filed
    body: str | None  # Conselho de Administração, Diretoria Estatutária, Conselho Fiscal
    members: Decimal  # yearly average, so it can be fractional
    paid_members: Decimal | None
    salary: Decimal
    benefits: Decimal
    committees: Decimal
    other_fixed: Decimal
    bonus: Decimal
    profit_sharing: Decimal
    meetings: Decimal
    commissions: Decimal
    other_variable: Decimal
    post_employment: Decimal
    termination: Decimal
    share_based: Decimal
    total: Decimal


@dataclass(frozen=True, slots=True)
class RelatedPartyTransaction:
    counterparty: str
    transaction_date: date | None
    subject: str | None
    amount: Decimal | None  # BRL
    balance_as_reported: str | None  # free text
    interest_rate_as_reported: str | None  # free text


def reference_form(connection: duckdb.DuckDBPyConnection, company: Company, year: int | None) -> ReferenceForm | None:
    """The company's most recently delivered reference form with data, from the yearly file `year` or any."""
    query = """
        SELECT document_id, reference_date, version,
               (SELECT max(version) FROM reference_form AS every WHERE every.document_id = form.document_id),
               received_at, url, file_year
        FROM reference_form AS form
        WHERE has_details AND cd_cvm IN (SELECT unnest($codes)) AND ($year IS NULL OR file_year = $year)
        ORDER BY received_at DESC, reference_date DESC, version DESC LIMIT 1"""
    row = connection.execute(query, {"codes": company.cvm_codes, "year": year}).fetchone()
    return ReferenceForm(*row) if row else None


def reference_form_years(connection: duckdb.DuckDBPyConnection, company: Company) -> list[int]:
    query = """
        SELECT DISTINCT file_year FROM reference_form
        WHERE has_details AND cd_cvm IN (SELECT unnest(?)) ORDER BY 1 DESC"""
    return [year for (year,) in connection.execute(query, [company.cvm_codes]).fetchall()]


def form_capital(connection: duckdb.DuckDBPyConnection, form: ReferenceForm) -> list[Capital]:
    query = """
        SELECT capital_type, approved_at, amount, common_shares, preferred_shares, total_shares
        FROM fre_capital WHERE document_id = ? AND version = ? ORDER BY capital_type, approved_at"""
    return [Capital(*row) for row in connection.execute(query, [form.document_id, form.version]).fetchall()]


def form_shareholders(connection: duckdb.DuckDBPyConnection, form: ReferenceForm) -> list[Shareholder]:
    """Every row of the ownership tree, biggest holdings first within each owner."""
    query = """
        SELECT shareholder_id, parent_id, name, person_type, common_shares, common_pct, preferred_shares,
               preferred_pct, total_shares, total_pct, is_controller, in_shareholder_agreement, individuals_aggregated
        FROM fre_shareholder WHERE document_id = ? AND version = ?
        ORDER BY parent_id NULLS FIRST, total_pct DESC, name NULLS LAST, shareholder_id"""
    return [Shareholder(*row) for row in connection.execute(query, [form.document_id, form.version]).fetchall()]


def form_auditors(connection: duckdb.DuckDBPyConnection, form: ReferenceForm) -> list[Auditor]:
    query = """
        SELECT name, cnpj, cvm_code, hired_at, ended_at, services, fees_as_reported
        FROM fre_auditor WHERE document_id = ? AND version = ? ORDER BY hired_at DESC NULLS LAST, name"""
    return [Auditor(*row) for row in connection.execute(query, [form.document_id, form.version]).fetchall()]


def form_remuneration(connection: duckdb.DuckDBPyConnection, form: ReferenceForm) -> list[Remuneration]:
    query = """
        SELECT period_start, period_end, is_forecast, body, members, paid_members, salary, benefits, committees,
               other_fixed, bonus, profit_sharing, meetings, commissions, other_variable, post_employment,
               termination, share_based, total
        FROM fre_remuneration WHERE document_id = ? AND version = ? ORDER BY period_end DESC, body"""
    return [Remuneration(*row) for row in connection.execute(query, [form.document_id, form.version]).fetchall()]


def form_related_parties(
    connection: duckdb.DuckDBPyConnection, form: ReferenceForm, limit: int
) -> tuple[list[RelatedPartyTransaction], int]:
    """The `limit` biggest transactions, and how many there are in all."""
    query = """
        SELECT counterparty, transaction_date, subject, amount, balance_as_reported, interest_rate_as_reported,
               count(*) OVER ()
        FROM fre_related_party WHERE document_id = ? AND version = ?
        ORDER BY amount DESC NULLS LAST, transaction_date DESC NULLS LAST, counterparty LIMIT ?"""
    rows = connection.execute(query, [form.document_id, form.version, limit]).fetchall()
    return [RelatedPartyTransaction(*row[:-1]) for row in rows], rows[0][-1] if rows else 0
