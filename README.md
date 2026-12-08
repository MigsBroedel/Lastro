<p align="center">
  <img src="docs/assets/banner.svg" alt="Lastro: official Brazilian financial data for AI agents" width="860">
</p>

<p align="center">
  <a href="https://github.com/MigsBroedel/Lastro/actions/workflows/tests.yml"><img src="https://github.com/MigsBroedel/Lastro/actions/workflows/tests.yml/badge.svg" alt="Tests"></a>
  <img src="https://img.shields.io/badge/MCP-server-1f9d7a" alt="MCP server">
  <img src="https://img.shields.io/badge/Python-3.12+-3776ab" alt="Python 3.12+">
  <img src="https://img.shields.io/badge/DuckDB-embedded-f2c14e" alt="DuckDB">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-lightgrey" alt="MIT license"></a>
</p>

**An MCP server that lets an AI agent answer questions about Brazilian listed companies using official data,
and show where every number came from.** Financial statements and filings from CVM (the securities regulator),
interest, inflation and exchange-rate series from the Central Bank (BCB). It runs on your machine: no API key,
no hosted service.

```
How did interest rates affect Magazine Luiza between 2019 and 2025?
Did Ambev's revenue really grow, or was it just inflation?
Compare the margins and leverage of Ambev and Magazine Luiza in 2025.
```

## Why

A language model asked about a company's results will happily produce plausible numbers. Lastro is built so
that it does not have to:

- **Deterministic math.** Margins, ROE, net debt/EBITDA, growth and inflation adjustment are computed in
  Python, not by the model.
- **Provenance on every answer.** Each result says which file and filing it came from, its version and when it
  was downloaded.
- **Known problems are said out loud.** Restatements, stale data, broken breakdowns and mismatched scales
  come back as warnings instead of silently becoming a number.

## Install

You need [uv](https://docs.astral.sh/uv/) and git. The first load downloads about 750 MB from CVM, uses about
1.7 GB of disk and 1.3 GB of RAM at peak, and took under 2 minutes on the author's machine. Only Linux has been
tested.

**1. Build the local database**

```sh
uvx --from git+https://github.com/MigsBroedel/Lastro lastro-ingest
```

**2. Connect your client**

Claude Code:

```sh
claude mcp add -s user lastro -- uvx --from git+https://github.com/MigsBroedel/Lastro lastro-mcp
```

Claude Desktop and other clients that take a JSON configuration (use the full path of `uvx` if the client
cannot find it):

```json
{
  "mcpServers": {
    "lastro": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/MigsBroedel/Lastro", "lastro-mcp"]
    }
  }
}
```

**3. Optional, Claude Code only:** install the analysis skill, which guides macro questions: which years to
compare, when to adjust for inflation, when the evidence is not enough.

```sh
curl --create-dirs -o ~/.claude/skills/analyzing-macro-impact/SKILL.md \
  https://raw.githubusercontent.com/MigsBroedel/Lastro/main/skills/analyzing-macro-impact/SKILL.md
```

CVM updates its files weekly, so run step 1 again from time to time (only changed files are downloaded).
Add `--refresh` after `uvx` to get a newer version of Lastro. Data lives in `~/.local/share/lastro`; change it
with `LASTRO_DATA_DIR` (set it for both commands).

## What the agent gets

| Tool | What it does |
|---|---|
| `search_companies` | Find a company by name, ticker, CNPJ or CVM code |
| `get_financial_statement` | Balance sheet, income statement, cash flow or value added, over several years |
| `compare_companies` | Margins, ROE, leverage and growth of 1 to 10 companies over the same period |
| `get_company_profile` | Share capital, ownership, auditors, management pay, related-party transactions |
| `list_filings` / `list_disclosures` | What was filed, and links to material facts and notices |
| `get_macro_series` | Selic, CDI, IPCA, IGP-M, dollar, activity, unemployment, public debt |
| `adjust_for_inflation` | Nominal to real values with IPCA or IGP-M |
| `present_analysis` | The final answer in a fixed shape: charts, a short conclusion and what is still unknown |

Two resources document the method: `lastro://methodology/indicators` (the exact formulas) and
`lastro://methodology/macro-transmission` (how rates, inflation and the dollar reach each sector).

A real result, from `compare_companies` for the 2025 fiscal year, consolidated:

| Indicator | Ambev (ABEV3) | Magazine Luiza (MGLU3) |
|---|---|---|
| EBITDA margin | 33.79% | 8.28% |
| Net margin | 18.12% | 0.53% |
| ROE | 16.62% | 1.81% |
| Net debt / EBITDA | -0.57 | 2.03 |
| Revenue growth (nominal) | -1.35% | 1.75% |

## Architecture

```mermaid
flowchart LR
    client["MCP client<br/>(Claude Code, Claude Desktop)"]
    subgraph lastro["Lastro, on your machine"]
        server["mcp_server<br/>tools, resources, contracts"]
        domain["domain<br/>periods, indicators, inflation"]
        storage["storage<br/>read-only SQL"]
        db[("DuckDB")]
        connector["connectors<br/>BCB client"]
        ingest["ingestion<br/>download, clean, load"]
    end
    cvm["CVM open data<br/>yearly ZIPs of CSVs"]
    bcb["BCB SGS API"]

    client <-- "JSON-RPC over stdio" --> server
    server --> domain
    server --> storage --> db
    server --> connector --> bcb
    cvm --> ingest --> db
```

The model decides **what** to ask. Everything that has to be right (which filing, which period, which formula)
is decided by code. The domain layer does no I/O and does not know MCP exists, so it is tested on its own.

### Two ways to get data

| | BCB | CVM |
|---|---|---|
| Shape | Small series behind a REST API | Hundreds of MB of CSVs, no query API, heavy cleaning needed |
| Strategy | Fetched live on each call | Loaded ahead of time into DuckDB |
| Trade-off | Always fresh, depends on the network | Fast and reproducible, can get old (warns after 14 days) |

### 1. Ingestion

```mermaid
flowchart LR
    list["List files<br/>registry, DFP, ITR, FCA, IPE, FRE"] --> get{"Changed since<br/>last download?"}
    get -- "no (HTTP 304)" --> build
    get -- yes --> part["Download to .part,<br/>rename when complete"] --> build
    build["Build a new database<br/>Latin-1 to UTF-8, clean in SQL"] --> swap["Replace the old database<br/>only if everything loaded"]
```

A load that fails never leaves a half-updated database, and a running server picks up the new one on its next
call.

The raw files have traps. Some of the rules the loader applies:

| Problem in the source | What Lastro does |
|---|---|
| Values in thousands, but earnings per share already in reais under the same label | Scales everything except per-share accounts |
| Two different values published for the same account and period | Keeps neither and records the conflict |
| Statements filled entirely with zeros | Drops them, so they do not hide real values |
| Filings about 1000 times apart on total assets | Marks both as a scale conflict |
| Personal data in the reference form | Reads only the columns it needs ([policy](docs/sources.md)) |

### 2. One tool call

```mermaid
sequenceDiagram
    participant M as Model
    participant T as Tool
    participant D as DuckDB
    participant L as Domain

    M->>T: compare_companies(ABEV3, MGLU3, 2025)
    T->>T: validate arguments, open a trace
    T->>D: resolve companies, read statement lines
    D-->>T: rows with filing and version
    T->>L: build the period, compute indicators
    L-->>T: values and what could not be computed
    T-->>M: data, provenance, warnings, trace_id
```

Errors are written for the model to act on: an ambiguous name returns the candidates, a missing database
returns the command to run.

### 3. The response envelope

Every tool returns the same shape, with the answer kept apart from where it came from:

```jsonc
{
  "data": { "...": "the answer only" },
  "provenance": [
    {
      "id": "src1",
      "source": "CVM",
      "dataset": "DFP 2025-12-31",
      "url": "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/DFP/DADOS/dfp_cia_aberta_2025.zip",
      "filing_version": 1,
      "retrieved_at": "2026-12-07T11:39:33-03:00"
    }
  ],
  "warnings": [],
  "as_of": "2025-12-31",
  "trace_id": "a7065c3b..."
}
```

Each call also writes one JSON log line to stderr (stdout carries the protocol), linked by `trace_id`.

### 4. Periods that nobody filed

Companies file cumulative periods, and the fourth quarter is never filed on its own. Lastro treats each filed
period as a step between two dates and finds the shortest path to the one requested:

```mermaid
flowchart LR
    a(("1 Jan")) -- "ITR: 9 months (subtract)" --- b(("30 Sep"))
    a -- "DFP: full year (add)" --- c(("31 Dec"))
    b -. "Q4 = year - 9 months" .-> c
```

Derived values are flagged. If a later filing restated only some of the pieces, Lastro does not mix restated and
original numbers.

## Evaluation

The tools are tested by blind agent runs against a fixed rubric (traceable numbers, comparable periods, nominal
vs. real, mechanism, caveats, enough evidence). On three questions about macro impact, redesigning the tools
raised the score from 28 to 31 out of 36 and cut tool calls from 53 to 23. This is one run per question, so read
it as a signal, not a benchmark. Details, including what still fails, are in [docs/evals](docs/evals) (Portuguese).

## Limitations

- No stock prices or multiples: B3's terms do not allow redistributing its quotes.
- Only companies registered with CVM. Private companies are out of scope.
- Explanatory notes and the text of disclosures are not read, only their index and links.
- Banks and insurers use a different chart of accounts, so only some indicators apply to them.
- Some errors are in CVM's own files. Lastro flags the ones it can detect, not all of them.
- This is data and arithmetic, not investment advice.

## Development

```sh
git clone https://github.com/MigsBroedel/Lastro && cd Lastro
uv sync
uv run lastro-ingest
uv run pytest            # offline: the real loader over small samples of CVM files
uv run pytest -m live    # calls the real BCB API
```

Opening Claude Code inside the clone offers the `lastro` server and the skill automatically.

## Documentation

- [How it works](docs/como-funciona.md): a guided reading of the code (Portuguese)
- [Design and decisions](docs/mcp-server-plan.md)
- [Data sources and terms](docs/sources.md)
- [Quirks of CVM data](docs/spikes/cvm.md) and [of the BCB API](docs/spikes/bcb-sgs.md)

## Licence

Code: [MIT](LICENSE). Data belongs to its publishers: CVM datasets are under ODbL, and BCB series come from its
open-data service. Apart from small samples used in tests, this repository
holds no data: your installation downloads it from the source.
