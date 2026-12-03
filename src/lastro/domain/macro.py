"""Catalog of macroeconomic series. Names and units come from the official SGS metadata."""

from dataclasses import dataclass
from typing import Literal

SeriesAlias = Literal[
    "selic_target",
    "selic_daily",
    "selic_annualized",
    "cdi_daily",
    "cdi_annualized",
    "ipca_monthly",
    "ipca_12_months",
    "inpc_monthly",
    "igpm_monthly",
    "usd_brl",
    "ibc_br",
    "unemployment",
    "gross_debt_to_gdp",
]


@dataclass(frozen=True, slots=True)
class MacroSeries:
    sgs_code: int
    name: str
    unit: str
    frequency: Literal["daily", "monthly"]


CATALOG: dict[SeriesAlias, MacroSeries] = {
    "selic_target": MacroSeries(432, "Meta Selic definida pelo Copom", "percent_per_year", "daily"),
    "selic_daily": MacroSeries(11, "Taxa de juros - Selic", "percent_per_day", "daily"),
    "selic_annualized": MacroSeries(1178, "Selic anualizada base 252", "percent_per_year", "daily"),
    "cdi_daily": MacroSeries(12, "Taxa de juros - CDI", "percent_per_day", "daily"),
    "cdi_annualized": MacroSeries(4389, "CDI anualizada base 252", "percent_per_year", "daily"),
    "ipca_monthly": MacroSeries(433, "IPCA - variação mensal", "percent_per_month", "monthly"),
    "ipca_12_months": MacroSeries(13522, "IPCA em 12 meses", "percent_in_12_months", "monthly"),
    "inpc_monthly": MacroSeries(188, "INPC - variação mensal", "percent_per_month", "monthly"),
    "igpm_monthly": MacroSeries(189, "IGP-M - variação mensal", "percent_per_month", "monthly"),
    "usd_brl": MacroSeries(1, "Dólar americano (venda)", "BRL_per_USD", "daily"),
    "ibc_br": MacroSeries(24363, "Índice de Atividade Econômica (IBC-Br)", "index", "monthly"),
    "unemployment": MacroSeries(24369, "Taxa de desocupação - PNADC", "percent", "monthly"),
    "gross_debt_to_gdp": MacroSeries(13762, "Dívida bruta do governo geral", "percent_of_GDP", "monthly"),
}
