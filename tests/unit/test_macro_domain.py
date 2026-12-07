"""Grouping a macro series by period, without the network."""

from datetime import date
from decimal import Decimal

from lastro.domain.macro import group_values, period_bounds


def test_a_month_ends_on_its_last_day() -> None:
    assert period_bounds(date(2024, 2, 10), "month") == ("2024-02", date(2024, 2, 1), date(2024, 2, 29))
    assert period_bounds(date(2024, 12, 10), "month") == ("2024-12", date(2024, 12, 1), date(2024, 12, 31))


def test_each_month_gets_its_own_value() -> None:
    values = [(date(2024, 1, 2), Decimal(1)), (date(2024, 1, 31), Decimal(2)), (date(2024, 3, 1), Decimal(5))]
    grouped = group_values(values, "month", "mean")
    assert [(p.period, p.value, p.points) for p in grouped] == [
        ("2024-01", Decimal("1.5"), 2),
        ("2024-03", Decimal(5), 1),
    ]


def test_a_mean_is_rounded_to_four_places() -> None:
    values = [(date(2024, 1, d), Decimal(v)) for d, v in ((1, "1"), (2, "1"), (3, "2"))]
    [period] = group_values(values, "year", "mean")
    assert period.value == Decimal("1.3333")
