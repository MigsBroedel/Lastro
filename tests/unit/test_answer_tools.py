"""present_analysis checks the shape of an answer and flags what to fetch or adjust before showing it."""

from pathlib import Path
from typing import Any

from test_company_tools import answer, call, error

SELIC = {"label": "Selic meta no fim do ano", "values": [2.0, 9.25, 13.75], "real_terms": False, "source": "SGS 432"}
EXPENSES = {"label": "Despesas financeiras (3.06.02)", "values": [-0.594, -1.181, -2.736], "source": "DFP 2022-12-31"}
YEARS = ["2020", "2021", "2022"]


def chart(unit: str, *series: dict[str, Any]) -> dict[str, Any]:
    return {"title": "Juros e despesas", "kind": "line", "unit": unit, "periods": YEARS, "series": list(series)}


def present(database: Path, **arguments: Any) -> Any:
    defaults: dict[str, Any] = {
        "question": "Como a alta dos juros afetou o Magazine Luiza (MGLU3)?",
        "conclusion": "As despesas financeiras subiram com a Selic.\n\nIsso não prova causa.",
        "charts": [chart("% ao ano", SELIC), chart("R$ bilhões", {**EXPENSES, "real_terms": True})],
        "unknowns": [],
    }
    return call(database, "present_analysis", **{**defaults, **arguments})


def test_a_well_formed_answer_comes_back_as_sent(database: Path) -> None:
    content = answer(present(database))
    assert content["warnings"] == []
    assert content["data"]["charts"][1]["series"][0]["values"] == [-0.594, -1.181, -2.736]


def test_more_than_two_paragraphs_is_refused(database: Path) -> None:
    assert "3 paragraphs" in error(present(database, conclusion="Um.\n\nDois.\n\nTrês."))


def test_a_series_must_have_one_value_per_period(database: Path) -> None:
    short = {**SELIC, "values": [2.0, 9.25]}
    assert "has 2 values for 3 periods" in error(present(database, charts=[chart("% ao ano", short)]))


def test_a_series_must_name_its_source(database: Path) -> None:
    assert error(present(database, charts=[chart("% ao ano", {**SELIC, "source": ""})]))


def test_nominal_reais_across_years_are_flagged(database: Path) -> None:
    nominal = chart("R$ bilhões", {**EXPENSES, "real_terms": False})
    dollar = chart("R$ por US$", {**SELIC, "label": "Dólar"})
    [warning] = answer(present(database, charts=[nominal, dollar]))["warnings"]
    assert warning["code"] == "nominal_values" and "Despesas financeiras" in warning["message"]


def test_unknowns_that_lastro_could_answer_are_flagged(database: Path) -> None:
    unknowns = [
        {"what": "Provisão para crédito", "reason": "not_fetched", "would_settle_it": "max_depth=3"},
        {"what": "Dívida por moeda", "reason": "not_in_lastro", "would_settle_it": "Notas explicativas"},
    ]
    [warning] = answer(present(database, unknowns=unknowns))["warnings"]
    assert "Provisão para crédito" in warning["message"] and "Dívida por moeda" not in warning["message"]
