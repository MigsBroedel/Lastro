"""get_company_profile on the small test database: real reference-form rows, with personal data masked in the fixture.

The fixture replaces every CPF with 000.000.000-00, legal representatives with REPRESENTANTE FICTICIO, the names of
individuals CVM does not require to be named with PESSOA FISICA FICTICIA n, and the related-party free text with
TEXTO OMITIDO NA FIXTURE. None of them may reach the database or the answer.
"""

import csv
import json
from pathlib import Path
from typing import Any

import duckdb
from test_company_tools import answer, call, error

MASKED = ["000.000.000-00", "REPRESENTANTE FICTICIO", "PESSOA FISICA FICTICIA", "TEXTO OMITIDO NA FIXTURE"]


def profile(database: Path, company: str, **arguments: Any) -> dict[str, Any]:
    return answer(call(database, "get_company_profile", company=company, **arguments))


def walk(shareholders: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [node for s in shareholders for node in [s, *walk(s["owners"])]]


def test_profile_comes_from_the_latest_form_and_cites_it(database: Path) -> None:
    content = profile(database, "PETR4")
    form = content["data"]["form"]
    assert form["version"] == 27
    assert form["url"].endswith("NumeroSequencialDocumento=157150")
    [source] = content["provenance"]
    assert source["dataset"] == "Reference forms (FRE) 2025"
    assert (source["filing_url"], source["filing_version"]) == (form["url"], 27)
    assert content["as_of"] == "2025-12-31"


def test_only_individuals_cvm_requires_are_named(database: Path) -> None:
    shareholders = profile(database, "HUMBERG")["data"]["shareholders"]
    named, summed = shareholders[0], shareholders[-1]
    assert (named["name"], named["is_controller"]) == ("FREDERICO JOSÉ HUMBERG", True)
    assert summed["name"] is None
    assert summed["individuals_aggregated"] == 3
    assert summed["total_pct"] == 0.231  # 0.077 each


def test_controllers_are_named_down_to_the_individuals(database: Path) -> None:
    shareholders = profile(database, "BMG")["data"]["shareholders"]
    holding = next(s for s in shareholders if s["name"] == "BMG Participações S.A.")
    owners = {o["name"] for o in holding["owners"] if o["person_type"] == "individual"}
    assert "REGINA ANNES GUIMARÃES" in owners
    # Not a controller, but holds 5% or more of a class.
    assert any(s["name"] == "JOÃO ANNES GUIMARÃES" and not s["is_controller"] for s in walk(shareholders))


def test_empty_labels_repeated_under_every_owner_are_left_out(database: Path) -> None:
    nodes = walk(profile(database, "PETR4")["data"]["shareholders"])
    labels = [n for n in nodes if n["person_type"] is None and n["individuals_aggregated"] is None]
    assert labels
    assert all(n["total_shares"] > 0 or n["total_pct"] > 0 for n in labels)


def test_current_year_pay_is_a_forecast(database: Path) -> None:
    remuneration = profile(database, "PETR4")["data"]["remuneration"]
    status = {(r["period_end"], r["status"]) for r in remuneration}
    assert status == {
        ("2025-12-31", "forecast"),
        ("2024-12-31", "actual"),
        ("2023-12-31", "actual"),
        ("2022-12-31", "actual"),
    }


def test_related_party_transactions_are_the_biggest_first(database: Path) -> None:
    content = profile(database, "PETR4", sections=["related_parties"], max_transactions=5)
    data = content["data"]
    amounts = [t["amount"] for t in data["related_party_transactions"]]
    assert len(amounts) == 5
    assert amounts == sorted(amounts, reverse=True)
    assert data["related_party_transactions_total"] == 60
    [truncated] = [w["message"] for w in content["warnings"] if w["code"] != "stale_data"]
    assert truncated.startswith("Showing the 5 biggest of 60 related-party transactions")


def test_personal_data_never_reaches_the_answer(database: Path) -> None:
    for company in ("PETR4", "BMG", "HUMBERG", "BBAS3", "AERIS"):
        text = json.dumps(profile(database, company, max_transactions=100), ensure_ascii=False)
        assert not [masked for masked in MASKED if masked in text], company


def test_personal_data_never_reaches_the_database(connection: duckdb.DuckDBPyConnection) -> None:
    tables = [t for (t,) in connection.execute("SELECT table_name FROM duckdb_tables()").fetchall()]
    for table in filter(lambda t: t.startswith("fre_") or t == "reference_form", tables):
        rows = connection.execute(f"SELECT * FROM {table}").fetchall()
        text = " ".join(str(value) for row in rows for value in row)
        assert not [masked for masked in MASKED if masked in text], table


def test_a_year_without_a_form_lists_the_years_there_are(database: Path) -> None:
    assert "Years available: 2025" in error(call(database, "get_company_profile", company="PETR4", year=2016))


def test_a_company_without_forms_says_so(database: Path) -> None:
    assert "has no reference form" in error(call(database, "get_company_profile", company="CIEL3"))


def test_every_shareholder_row_is_kept_or_summed(connection: duckdb.DuckDBPyConnection) -> None:
    path = Path(__file__).parents[1] / "fixtures/cvm/fre_2025/fre_cia_aberta_posicao_acionaria_2025.csv"
    with path.open(encoding="latin-1", newline="") as source:
        rows = len(list(csv.DictReader(source, delimiter=";", quoting=csv.QUOTE_NONE)))
    named, summed = connection.execute(
        "SELECT count(*) FILTER (WHERE shareholder_id IS NOT NULL), sum(individuals_aggregated) FROM fre_shareholder"
    ).fetchone() or (0, 0)
    assert (named, summed) == (rows - 3, 3)


def test_small_labels_are_kept(database: Path) -> None:
    shareholders = profile(database, "BMG")["data"]["shareholders"]
    treasury = next(s for s in shareholders if s["name"] == "Ações Tesouraria")
    assert (treasury["person_type"], treasury["total_pct"]) == (None, 0.02)


def test_only_the_sections_asked_for_are_returned(database: Path) -> None:
    data = profile(database, "PETR4", sections=["remuneration"])["data"]
    assert data["remuneration"]
    assert [key for key, value in data.items() if value is None] == [
        "capital",
        "shareholders",
        "auditors",
        "related_party_transactions",
        "related_party_transactions_total",
    ]


def test_ownership_stops_at_the_depth_asked_and_says_what_it_left_out(database: Path) -> None:
    # BMG > JERA2026 > BMG Participações > the family: four levels.
    full = profile(database, "BMG", sections=["ownership"], ownership_depth=20)
    shallow = profile(database, "BMG", sections=["ownership"], ownership_depth=1)
    assert all(not s["owners"] for s in shallow["data"]["shareholders"])
    hidden = sum(s["owners_not_shown"] for s in shallow["data"]["shareholders"])
    assert hidden == len(walk(full["data"]["shareholders"])) - len(shallow["data"]["shareholders"])
    assert [w["message"] for w in shallow["warnings"] if w["code"] == "truncated"] == [
        f"{hidden} ownership rows below level 1 left out. Raise ownership_depth."
    ]
    assert not [w for w in full["warnings"] if w["code"] == "truncated"]


def test_default_depth_shows_who_owns_the_shareholders(database: Path) -> None:
    shareholders = profile(database, "BMG", sections=["ownership"])["data"]["shareholders"]
    jera = next(s for s in shareholders if (s["name"] or "").startswith("JERA2026"))
    holding = next(o for o in jera["owners"] if o["name"] == "BMG Participações S.A.")
    assert holding["owners"] == []
    assert holding["owners_not_shown"] > 0
