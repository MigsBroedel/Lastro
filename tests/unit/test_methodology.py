"""The methodology resource as an MCP client reads it, and checks that it names only what exists."""

import re
from pathlib import Path
from typing import Any, get_args

import anyio
import httpx2
from mcp import Client

from lastro.domain.macro import CATALOG
from lastro.mcp_server.contracts import WarningCode
from lastro.mcp_server.macro_tools import MACRO_TRANSMISSION
from lastro.mcp_server.server import create_server


def read_methodology(database: Path) -> tuple[list[Any], str, set[str]]:
    async def run() -> tuple[list[Any], str, set[str]]:
        async with Client(create_server(httpx2.Client(), database)) as client:
            listed = (await client.list_resources()).resources
            [content] = (await client.read_resource(MACRO_TRANSMISSION)).contents
            listed_tools = (await client.list_tools()).tools
            tools = {tool.name for tool in listed_tools}
            tools |= {parameter for tool in listed_tools for parameter in tool.input_schema.get("properties", {})}
            return listed, getattr(content, "text", ""), tools

    return anyio.run(run)


def test_methodology_is_listed_and_readable(database: Path) -> None:
    listed, text, _ = read_methodology(database)
    assert MACRO_TRANSMISSION in {str(r.uri) for r in listed}
    assert text.startswith("# How macro variables reach")


def test_methodology_names_only_series_and_tools_that_exist(database: Path) -> None:
    _, text, tools = read_methodology(database)
    names = set(re.findall(r"`([a-z_]+)`", text))
    known = set(CATALOG) | tools | set(get_args(WarningCode)) | {"provenance"}
    assert names <= known, names - known
