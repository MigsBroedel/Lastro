# Lastro

Official Brazilian financial data for AI agents, through the Model Context Protocol (MCP).

```sh
uv sync
uv run lastro-ingest    # downloads CVM data (about 600 MB) and builds the local database
claude                  # approve the "lastro" server, then ask
```

Run `lastro-ingest` weekly: CVM updates its files on weekends. Data is kept in `~/.local/share/lastro`
(change it with `LASTRO_DATA_DIR`).

Tests: `uv run pytest`, or `uv run pytest -m live` to call the real APIs. Design: `docs/`.

License: [MIT](LICENSE).
