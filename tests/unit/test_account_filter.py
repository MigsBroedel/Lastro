"""Choosing accounts by code or name, leaving out all-zero rows, and breakdowns that do not add up."""

from decimal import Decimal
from pathlib import Path
from typing import Any

from test_company_tools import answer, call

from lastro.domain.accounts import Selection, breakdown_issues, words
from lastro.domain.statements import Account

YEAR_2024 = {"company": "PETR4", "statement": "income_statement", "start": "2024-01-01", "end": "2024-12-31"}


def statement(database: Path, **arguments: Any) -> dict[str, Any]:
    return answer(call(database, "get_financial_statement", **YEAR_2024, **arguments))


def test_names_match_words_in_any_order_without_accents() -> None:
    assert words("perda esperada") <= words("(Perda) de Crédito Esperada")
    assert Selection.of(None, ["CREDITO perda"]).name_matches("(Perda) de Crédito Esperada")
    assert not Selection.of(None, ["perda esperada"]).name_matches("Perdas Esperadas")


def test_a_code_selects_the_account_and_everything_below_it_only() -> None:
    selection = Selection.of(["3.06"], None)
    assert selection.code_matches("3.06") and selection.code_matches("3.06.02.01")
    assert not selection.code_matches("3.060") and not selection.code_matches("3.05")


def test_codes_return_one_branch_at_full_depth(database: Path) -> None:
    accounts = statement(database, codes=["3.06"])["data"]["accounts"]
    assert accounts and all(a["code"] == "3.06" or a["code"].startswith("3.06.") for a in accounts)
    unfiltered = statement(database, max_depth=6, omit_zero_rows=False)["data"]["accounts"]
    expected = {a["code"] for a in unfiltered if a["code"].startswith("3.06") and any(a["values"])}
    assert {a["code"] for a in accounts} >= expected


def test_names_and_codes_together_keep_either(database: Path) -> None:
    accounts = statement(database, codes=["3.11"], names=["receita venda"])["data"]["accounts"]
    assert {"3.01", "3.11"} <= {a["code"] for a in accounts}


def test_a_selector_that_finds_nothing_says_so(database: Path) -> None:
    content = statement(database, codes=["3.77"], names=["aeronaves"])
    assert content["data"]["accounts"] == []
    [warning] = [w for w in content["warnings"] if "Nothing matched" in w["message"]]
    assert "3.77" in warning["message"] and "aeronaves" in warning["message"]


def test_all_zero_rows_are_left_out_and_counted(database: Path) -> None:
    every = statement(database, max_depth=6, omit_zero_rows=False)["data"]
    shown = statement(database, max_depth=6)["data"]
    zero = [a for a in every["accounts"] if not any(a["values"])]
    assert zero and shown["zero_rows_omitted"] == len(zero)
    assert len(shown["accounts"]) == len(every["accounts"]) - len(zero)


def test_breakdown_left_blank_differs_from_one_that_does_not_add_up() -> None:
    def account(code: str, value: int) -> Account:
        return Account(code, code, Decimal(value), "BRL")

    accounts = [
        account("3.08", 770_423_000),  # Magazine Luiza 2022: current and deferred tax filed as 0
        account("3.08.01", 0),
        account("3.08.02", 0),
        account("3.11", -9_151_371_000),  # Azul 2024: the parent's share filed with the wrong sign
        account("3.11.01", 9_190_174_000),
        account("3.11.02", 0),
        account("3.06", -2_000),  # off by rounding only
        account("3.06.01", 1_000),
        account("3.06.02", -2_999),
        account("3.07", 124_858_000),  # Azul 2025: R$ 12 thousand apart, 0.01%
        account("3.07.01", 124_870_000),
    ]
    issues = breakdown_issues(accounts)
    assert (issues.blank, issues.inconsistent) == (["3.08"], ["3.11"])
