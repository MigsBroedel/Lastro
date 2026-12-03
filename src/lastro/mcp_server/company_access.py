"""What every tool on the CVM database needs: opening it, finding the company, warning about old data."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated

import duckdb
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import Field

from lastro.mcp_server.contracts import ToolWarning
from lastro.storage import cvm
from lastro.storage.cvm import Company

STALE_AFTER = timedelta(days=14)  # CVM updates its files weekly
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)
CompanyArgument = Annotated[str, Field(description="Ticker, CNPJ, CVM code or name")]


@contextmanager
def open_database(database: Path) -> Iterator[duckdb.DuckDBPyConnection]:
    try:
        connection = cvm.connect(database)
    except cvm.DatabaseMissing as error:
        raise ToolError("No CVM data yet. Ask the user to run `uv run lastro-ingest` (about 1 minute).") from error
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
    message = f"Local CVM data is {age.days} days old. Newer filings may exist: run `uv run lastro-ingest`."
    return [ToolWarning(code="stale_data", message=message)]
