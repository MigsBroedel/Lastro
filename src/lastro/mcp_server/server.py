"""Builds the MCP server. Each tool module is a thin layer over the domain."""

from pathlib import Path

import httpx2
from mcp.server.mcpserver import MCPServer

from lastro.mcp_server.answer_tools import register_answer_tools
from lastro.mcp_server.company_tools import register_company_tools
from lastro.mcp_server.indicator_tools import register_indicator_tools
from lastro.mcp_server.macro_tools import register_macro_tools
from lastro.storage.paths import database_path

INSTRUCTIONS = """Official Brazilian financial data.
Only state numbers that came from a tool result, and cite the source in `provenance`.
To compare companies, use exactly the same dates for all of them.
Before explaining how interest rates, inflation or the dollar affected a company, read the resource
lastro://methodology/macro-transmission.
End an analysis by calling present_analysis with the charts, a short conclusion and what is still unknown."""


def create_server(http: httpx2.Client, database: Path) -> MCPServer:
    server = MCPServer("lastro", instructions=INSTRUCTIONS)
    register_macro_tools(server, http)
    register_company_tools(server, database)
    register_indicator_tools(server, database)
    register_answer_tools(server)
    return server


def main() -> None:
    with httpx2.Client(timeout=30) as http:
        create_server(http, database_path()).run()
