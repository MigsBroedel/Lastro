"""Choosing accounts of a statement, and checking that each account's breakdown adds up to it."""

import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from lastro.domain.statements import Account

# Filings are in thousands of reais: each child can be off by up to R$ 1,000 from rounding. Gaps below 0.1% of the
# account are left alone too: they are real but too small to change any reading of it.
_ROUNDING_PER_CHILD = Decimal(1000)
_IMMATERIAL = Decimal("0.001")


def words(text: str) -> frozenset[str]:
    """Lower-case words without accents or punctuation: "(Perda) Esperada" -> {"perda", "esperada"}."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().casefold()
    return frozenset(re.findall(r"[a-z0-9]+", plain))


@dataclass(frozen=True, slots=True)
class Selection:
    """Accounts asked for by code (the account and everything below it) or by words in the name."""

    codes: tuple[str, ...] = ()
    names: tuple[frozenset[str], ...] = ()

    @classmethod
    def of(cls, codes: Iterable[str] | None, names: Iterable[str] | None) -> "Selection":
        return cls(tuple(codes or ()), tuple(words(name) for name in names or ()))

    def __bool__(self) -> bool:
        return bool(self.codes or self.names)

    def code_matches(self, code: str) -> list[str]:
        return [c for c in self.codes if code == c or code.startswith(c + ".")]

    def name_matches(self, name: str) -> list[frozenset[str]]:
        found = words(name)
        return [n for n in self.names if n <= found]

    def asked_for(self, code: str, name: str) -> bool:
        """Named exactly, not just below a code asked for: kept even when every value is zero."""
        return code in self.codes or bool(self.name_matches(name))


@dataclass(frozen=True, slots=True)
class BreakdownIssues:
    blank: list[str]  # parent is not zero, every child is zero: the company did not fill in the breakdown
    inconsistent: list[str]  # children are filled in but do not add up to the parent


def breakdown_issues(accounts: Iterable[Account]) -> BreakdownIssues:
    values = {account.code: account.value for account in accounts}
    children: dict[str, list[Decimal]] = defaultdict(list)
    for code, value in values.items():
        parent = code.rpartition(".")[0]
        if parent in values:
            children[parent].append(value)
    blank, inconsistent = [], []
    for parent, child_values in sorted(children.items()):
        total = values[parent]
        if abs(sum(child_values) - total) <= max(_ROUNDING_PER_CHILD * len(child_values), abs(total) * _IMMATERIAL):
            continue
        (blank if all(v == 0 for v in child_values) else inconsistent).append(parent)
    return BreakdownIssues(blank, inconsistent)
