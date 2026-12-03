"""BCB connector against recorded responses."""

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx2
import pytest

from lastro.connectors import bcb
from lastro.connectors.bcb import SourceUnavailable, fetch_series, split_period

FIXTURES = Path(__file__).parents[1] / "fixtures" / "bcb_sgs"
YEAR_2024 = date(2024, 1, 1), date(2024, 12, 31)


def client(handler: Callable[[httpx2.Request], httpx2.Response]) -> httpx2.Client:
    return httpx2.Client(transport=httpx2.MockTransport(handler))


def recorded(name: str, status: int = 200) -> httpx2.Response:
    return httpx2.Response(status, content=(FIXTURES / f"{name}.body").read_bytes())


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bcb.time, "sleep", lambda _: None)


def test_values_are_exact_decimals() -> None:
    [chunk] = fetch_series(client(lambda _: recorded("ipca_433_2024")), 433, *YEAR_2024)
    assert len(chunk.observations) == 12
    assert chunk.observations[0].date == date(2024, 1, 1)
    assert chunk.observations[0].value == Decimal("0.42")


def test_values_are_sorted_by_date() -> None:
    rows = [{"data": "02/01/2024", "valor": "2"}, {"data": "01/01/2024", "valor": "1"}]
    [chunk] = fetch_series(client(lambda _: httpx2.Response(200, json=rows)), 4389, *YEAR_2024)
    assert [o.value for o in chunk.observations] == [1, 2]


def test_period_is_split_without_gaps_or_overlaps() -> None:
    assert split_period(date(2010, 3, 15), date(2026, 12, 3)) == [
        (date(2010, 3, 15), date(2019, 12, 31)),
        (date(2020, 1, 1), date(2026, 12, 3)),
    ]


def test_no_data_in_period_is_not_an_error() -> None:
    [chunk] = fetch_series(client(lambda _: recorded("err_empty_range_404", 404)), 433, *YEAR_2024)
    assert chunk.observations == []


@pytest.mark.parametrize(
    ("name", "status"),
    [("err_series_not_found_404", 404), ("err_daily_window_406", 406), ("err_bad_date_format_400", 400)],
)
def test_real_errors_are_raised(name: str, status: int) -> None:
    with pytest.raises(SourceUnavailable, match=str(status)):
        fetch_series(client(lambda _: recorded(name, status)), 433, *YEAR_2024)


def test_html_answer_with_status_200_is_an_error() -> None:
    with pytest.raises(SourceUnavailable, match="unexpected format"):
        fetch_series(client(lambda _: httpx2.Response(200, text="<html>")), 433, *YEAR_2024)


def test_temporary_failure_is_retried() -> None:
    answers = iter([httpx2.Response(503), recorded("ipca_433_2024")])
    [chunk] = fetch_series(client(lambda _: next(answers)), 433, *YEAR_2024)
    assert len(chunk.observations) == 12


def test_one_failed_chunk_fails_the_whole_series() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        second = request.url.params["dataInicial"] == "01/01/2020"
        return httpx2.Response(503) if second else recorded("cdi_12_2024_q1")

    with pytest.raises(SourceUnavailable):
        fetch_series(client(handler), 12, date(2010, 1, 1), date(2024, 12, 31))
