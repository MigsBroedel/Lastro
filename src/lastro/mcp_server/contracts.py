"""What every tool returns: the answer in `data`, its sources in `provenance`."""

import datetime as dt
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, PlainSerializer

from lastro.domain.indicators import FigureName, IndicatorName

# Exact inside Lastro; becomes a JSON number only when the response is written.
JsonDecimal = Annotated[Decimal, PlainSerializer(float, return_type=float, when_used="json")]


class SourceRef(BaseModel):
    id: str
    source: Literal["BCB", "CVM"]
    dataset: str
    url: str
    period_start: dt.date | None  # None: a position on `period_end`, not a period
    period_end: dt.date
    retrieved_at: dt.datetime
    source_updated_at: dt.datetime | None = None
    filing_url: str | None = None
    filing_version: int | None = None


WarningCode = Literal["truncated", "partial_data", "derived_value", "restated", "stale_data", "nominal_values"]


class ToolWarning(BaseModel):
    code: WarningCode
    message: str


class ToolResponse[T](BaseModel):
    data: T
    provenance: list[SourceRef]
    warnings: list[ToolWarning]
    as_of: dt.date | None  # date of the newest value in `data`
    trace_id: str


class MacroObservation(BaseModel):
    date: dt.date
    value: JsonDecimal


class PeriodObservation(BaseModel):
    period: str = Field(description="The year (2024) or month (2024-03)")
    value: JsonDecimal = Field(description="The last value published in the period, or the mean of its values")
    observed_on: dt.date | None = Field(default=None, description="Day of the value, when it is the last one")
    points: int = Field(description="Published values in the period, within the dates asked for")
    partial: bool = Field(description="True if the dates asked for, or today, cut the period short")


class MacroSeriesData(BaseModel):
    series: str
    name: str
    unit: str
    frequency: str = Field(description="How often BCB publishes the series")
    observations: list[MacroObservation] | None = Field(default=None, description="Values as published")
    periods: list[PeriodObservation] | None = Field(default=None, description="One value per period, with group_by")


class CompanyData(BaseModel):
    company_id: str
    name: str
    trade_name: str | None
    cnpj: str
    tickers: list[str]
    former_tickers: list[str]
    sector: str | None
    is_active: bool | None  # None: foreign issuer or not in CVM's registry


class FilingData(BaseModel):
    kind: str  # DFP: full year. ITR: quarter
    reference_date: dt.date
    version: int
    first_received_at: dt.date
    received_at: dt.date
    url: str


class DisclosureData(BaseModel):
    reference_date: dt.date
    received_at: dt.date
    category: str
    type: str | None
    species: str | None
    subject: str | None
    version: int
    url: str  # the document at CVM


class CompanyDisclosures(BaseModel):
    company: str
    disclosures: list[DisclosureData]


class CompanyFilings(BaseModel):
    company: str
    filings: list[FilingData]


class AccountData(BaseModel):
    code: str
    name: str
    unit: str
    values: list[JsonDecimal | None] = Field(
        description="One per entry of `periods`, in the same order. null: the account is not in that period's filing"
    )


class StatementPeriod(BaseModel):
    start: dt.date | None = Field(description="First day. null for a balance sheet, which is a single date")
    end: dt.date


class FinancialStatementData(BaseModel):
    company_id: str
    company: str
    statement: str
    basis: str
    periods: list[StatementPeriod]
    accounts: list[AccountData]
    zero_rows_omitted: int = Field(default=0, description="Accounts left out because they are 0 in every period")


class AdjustedValue(BaseModel):
    date: dt.date
    period_start: dt.date | None  # set: `nominal` is a total over the period, adjusted from its average prices
    nominal: JsonDecimal
    real: JsonDecimal  # in prices of the base month
    factor: JsonDecimal  # real = nominal * factor


class InflationAdjustment(BaseModel):
    index: str
    base_month: dt.date  # first day of the month whose prices `real` is in
    values: list[AdjustedValue]


class CompanyIndicators(BaseModel):
    company_id: str
    company: str
    basis: str
    figures: dict[FigureName, JsonDecimal]  # BRL
    indicators: dict[IndicatorName, JsonDecimal]
    unavailable: dict[IndicatorName, str]  # indicator -> why it is missing
    source_refs: list[str]  # ids in `provenance`


class ComparisonData(BaseModel):
    period_start: dt.date
    period_end: dt.date
    companies: list[CompanyIndicators]


class ReferenceFormData(BaseModel):
    reference_date: dt.date
    version: int
    received_at: dt.date
    url: str  # the form at CVM


class CapitalData(BaseModel):
    type: str  # as CVM names it: Capital Integralizado, Subscrito, Emitido, Autorizado
    approved_at: dt.date | None
    amount: JsonDecimal | None  # BRL
    common_shares: int | None
    preferred_shares: int | None
    total_shares: int | None


class ShareholderData(BaseModel):
    name: str | None  # None: individuals CVM does not require to be named, summed into one row
    person_type: Literal["individual", "entity"] | None  # None: a label such as "Outros" or "Ações Tesouraria"
    common_pct: Annotated[
        JsonDecimal, Field(description="Percent (0 to 100) of the common shares of the owner directly above")
    ]
    preferred_pct: Annotated[JsonDecimal, Field(description="Percent of the preferred shares of the owner above")]
    total_pct: Annotated[JsonDecimal, Field(description="Percent of all shares of the owner above")]
    common_shares: Annotated[int, Field(description="Shares of the owner directly above, not of the company")]
    preferred_shares: int
    total_shares: int
    is_controller: bool | None  # None: not stated in the form
    in_shareholder_agreement: bool | None
    individuals_aggregated: Annotated[int | None, Field(description="How many unnamed individuals this row sums")]
    owners: list["ShareholderData"]  # who owns this shareholder, down to the individuals who control it
    owners_not_shown: Annotated[
        int, Field(description="Rows below this one left out by ownership_depth. Raise it to see them")
    ] = 0


class AuditorData(BaseModel):
    name: str
    cnpj: str | None
    cvm_code: str | None
    hired_at: dt.date | None
    ended_at: dt.date | None
    services: str | None
    fees_as_reported: str | None  # free text from the form


class RemunerationData(BaseModel):
    period_start: dt.date
    period_end: dt.date
    status: Literal["actual", "forecast"]  # forecast: the current year's budget when the form was filed
    body: str | None
    members: JsonDecimal  # yearly average
    paid_members: JsonDecimal | None  # None: not stated (older forms)
    salary: JsonDecimal
    benefits: JsonDecimal
    committees: JsonDecimal
    other_fixed: JsonDecimal
    bonus: JsonDecimal
    profit_sharing: JsonDecimal
    meetings: JsonDecimal
    commissions: JsonDecimal
    other_variable: JsonDecimal
    post_employment: JsonDecimal
    termination: JsonDecimal
    share_based: JsonDecimal
    total: JsonDecimal  # BRL, as filed


class RelatedPartyData(BaseModel):
    counterparty: str
    transaction_date: dt.date | None
    subject: str | None
    amount: JsonDecimal | None  # BRL
    balance_as_reported: str | None  # free text from the form
    interest_rate_as_reported: str | None


ProfileSection = Literal["capital", "ownership", "auditors", "remuneration", "related_parties"]


class CompanyProfile(BaseModel):
    """Sections not asked for are None; an empty list means the form has none."""

    company_id: str
    company: str
    form: ReferenceFormData
    capital: list[CapitalData] | None
    shareholders: list[ShareholderData] | None
    auditors: list[AuditorData] | None
    remuneration: list[RemunerationData] | None
    related_party_transactions: list[RelatedPartyData] | None  # biggest first
    related_party_transactions_total: int | None


class ChartSeries(BaseModel):
    label: str = Field(min_length=1, description="What the line or bars show: 'Despesas financeiras (3.06.02)'")
    values: list[float | None] = Field(description="One per entry of the chart's `periods`. null: no value")
    real_terms: bool = Field(description="True if adjusted for inflation with adjust_for_inflation")
    source: str = Field(min_length=1, description="The `dataset` in provenance it came from: 'DFP 2024-12-31'")


class Chart(BaseModel):
    title: str = Field(min_length=1)
    kind: Literal["line", "bar"] = Field(description="line: a path over time. bar: amounts side by side")
    unit: str = Field(min_length=1, description="Of every series: 'R$ bilhões', '% ao ano', 'R$ por US$'")
    periods: list[str] = Field(min_length=1, max_length=30, description="Labels of the x axis: '2021', '2026-09'")
    series: list[ChartSeries] = Field(min_length=1, max_length=6)


UnknownReason = Literal["not_in_lastro", "not_fetched", "evidence_conflicts"]


class Unknown(BaseModel):
    what: str = Field(min_length=1, description="What the answer cannot tell")
    reason: UnknownReason = Field(
        description="not_in_lastro: no Lastro tool has it (notes to the statements, prices). not_fetched: a tool "
        "has it but it was not asked for. evidence_conflicts: the data points both ways"
    )
    would_settle_it: str = Field(min_length=1, description="The data or document that would answer it")


class PresentedAnalysis(BaseModel):
    question: str
    conclusion: str
    charts: list[Chart]
    unknowns: list[Unknown]
