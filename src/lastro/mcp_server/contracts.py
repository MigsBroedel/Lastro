"""What every tool returns: the answer in `data`, its sources in `provenance`."""

import datetime as dt
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, PlainSerializer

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


class ToolWarning(BaseModel):
    code: Literal["truncated", "partial_data", "derived_value", "restated", "stale_data"]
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


class MacroSeriesData(BaseModel):
    series: str
    name: str
    unit: str
    frequency: str
    observations: list[MacroObservation]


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
    value: JsonDecimal
    unit: str


class FinancialStatementData(BaseModel):
    company_id: str
    company: str
    statement: str
    basis: str
    period_start: dt.date | None
    period_end: dt.date
    accounts: list[AccountData]


class AdjustedValue(BaseModel):
    date: dt.date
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
