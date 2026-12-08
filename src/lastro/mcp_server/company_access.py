"""What every tool on the CVM database needs: opening it, finding the company, warning about old data."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated

import duckdb
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import Field

from lastro.domain.statements import Vintage
from lastro.mcp_server.contracts import ToolWarning
from lastro.storage import cvm
from lastro.storage.cvm import Company

STALE_AFTER = timedelta(days=14)  # CVM updates its files weekly
INGEST_COMMAND = (
    "`uvx --from git+https://github.com/MigsBroedel/Lastro lastro-ingest` (from a clone: `uv run lastro-ingest`)"
)
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)
CompanyArgument = Annotated[str, Field(description="Ticker, CNPJ, CVM code or name")]


@contextmanager
def open_database(database: Path) -> Iterator[duckdb.DuckDBPyConnection]:
    try:
        connection = cvm.connect(database)
    except cvm.DatabaseMissing as error:
        message = f"No CVM data yet. Ask the user to run {INGEST_COMMAND} (a few minutes the first time)."
        raise ToolError(message) from error
    with connection:
        yield connection


def resolve_company(connection: duckdb.DuckDBPyConnection, text: str) -> Company:
    found = cvm.find_by_identifier(connection, text)
    for include_inactive in (False, True):
        found = found or cvm.find_by_name(connection, text, include_inactive=include_inactive, limit=6)
    if len(found) == 1:
        return found[0]
    if not found:
        raise ToolError(f"No company matches '{text}'. Try search_companies with part of the name.")
    options = "; ".join(f"{c.name} ({', '.join(c.tickers) or c.company_id})" for c in found)
    raise ToolError(f"'{text}' matches several companies. Use a ticker or company_id: {options}")


def staleness(ingested_at: datetime) -> list[ToolWarning]:
    age = datetime.now(UTC) - ingested_at
    if age < STALE_AFTER:
        return []
    message = f"Local CVM data is {age.days} days old. Newer filings may exist: run {INGEST_COMMAND}."
    return [ToolWarning(code="stale_data", message=message)]


def scale_note(connection: duckdb.DuckDBPyConnection, company: Company, since: date | None = None) -> str:
    """Explains filings left out for a scale conflict, or "" if there are none since `since`."""
    conflicts = [c for c in cvm.scale_conflicts(connection, company) if since is None or c.reference_date >= since]
    if not conflicts:
        return ""
    listed = ", ".join(f"{c.kind} {c.reference_date}" for c in conflicts[:6])
    return (
        f" Filings left out: {listed}. Their total assets differ about 1000 times from another filing's for the "
        "same date, so one of them used the wrong scale (units or thousands), and the data does not tell which."
    )


def scale_warnings(connection: duckdb.DuckDBPyConnection, company: Company, since: date) -> list[ToolWarning]:
    note = scale_note(connection, company, since)
    return [ToolWarning(code="partial_data", message=f"{company.name}:{note}")] if note else []


def vintage_warnings(company: Company, vintage: Vintage) -> list[ToolWarning]:
    messages = {
        "latest": "",
        "original": "a later filing restated some of the periods used but not the others yet, so every period "
        "uses the values first filed for it.",
        "mixed": "the periods used come from filings with different restatements, and the values first filed are "
        "not all available. The result may mix them.",
    }
    message = messages[vintage]
    return [ToolWarning(code="restated", message=f"{company.name}: {message}")] if message else []
