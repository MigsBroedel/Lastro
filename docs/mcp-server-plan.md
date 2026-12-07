# Lastro — MCP Server Plan

Status: **Decisions D1–D8 APPROVED (2026-12-02)**; D9–D12 still open. Schemas pending (`docs/schemas.md`).
Last updated: 2026-12-02

This document defines the scope, architecture and capability surface (tools, resources, prompts)
of the Lastro MCP server. Detailed schemas are intentionally deferred to a follow-up document
(`docs/schemas.md`) after the decisions in §4 are settled.

---

## 1. Goal and scope

Lastro exposes **authoritative, provenance-tracked Brazilian financial data** to LLM agents through
the Model Context Protocol (MCP). The MCP server is one layer of the larger platform:

```
┌───────────────────────────────────────────────────────────────┐
│  Harness / Agent (later)  — orchestration, web search, memory │
├───────────────────────────────────────────────────────────────┤
│  MCP Server (this doc)    — tools, resources, prompts         │
├───────────────────────────────────────────────────────────────┤
│  Domain / Analytics       — deterministic finance logic       │
├───────────────────────────────────────────────────────────────┤
│  Storage                  — local analytical store + cache    │
├───────────────────────────────────────────────────────────────┤
│  Connectors / Ingestion   — CVM, BCB, B3, Receita Federal     │
└───────────────────────────────────────────────────────────────┘
```

Rule of thumb: **every layer is usable without the layer above it.** The domain layer must be
testable without MCP; the MCP layer must be a thin adapter over the domain layer.

### Non-goals (for the MCP server v1)
- Real-time / intraday market data.
- Investment recommendations. The server returns data and deterministic calculations, never advice.
- Generic web search (see decision D7).

---

## 2. Data sources

> Items marked **[verify]** are assumptions to be confirmed in Phase 0 spikes. Nothing in this
> table is to be trusted as a contract until a spike records real responses as fixtures.

| Source | What we get | Access pattern | Volume | Known quirks |
|---|---|---|---|---|
| **CVM** — Portal de Dados Abertos (`dados.cvm.gov.br`) | Company registry (`cad_cia_aberta`), annual statements (DFP), quarterly statements (ITR), Reference Form (FRE), Registration Form (FCA, includes tickers per security), periodic/eventual disclosures (IPE: material facts, notices) | Bulk: yearly ZIPs of CSVs, updated periodically | Hundreds of MB per year of DFP+ITR | `;` separator, Latin-1 encoding; `ESCALA_MOEDA` (UNIDADE vs MIL); `ORDEM_EXERC` (current vs prior period); `VERSAO` (restatements); consolidated vs individual files; banks/insurers use different chart-of-accounts layouts |
| **BCB** — SGS (`api.bcb.gov.br/dados/serie/bcdata.sgs.{code}`) | Time series: Selic, CDI, IPCA, IGP-M, USD/BRL PTAX, etc. | Live REST/JSON, per series + date range | Small | Max 10-year window per request for daily series; dates in `dd/MM/yyyy`; decimals as strings |
| **BCB** — Olinda OData (`olinda.bcb.gov.br`) | PTAX by currency/date, Focus market expectations | Live OData | Small | OData query syntax; field names in Portuguese |
| **B3** | Historical daily quotes (COTAHIST files) | Bulk: yearly/monthly/daily ZIPs, **fixed-width** text | ~1 GB/yr uncompressed **[verify]** | No free official quote API; prices not adjusted for corporate actions; index-composition endpoints are undocumented/unofficial |
| **Receita Federal** — CNPJ open data | Company registry (situação cadastral, CNAE, address, capital social), partners (QSA), Simples Nacional | Bulk: monthly dump, many ZIPs | **Tens of GB** uncompressed **[verify]** | No header row; lookup tables (CNAE, municipalities, legal nature) in separate files; contains **personal data** (partner names) → LGPD concerns; download host has changed over time **[verify]** |

Full catalog, including sources found later: `docs/sources.md`.

### Source responsibilities (2026-12-02)
| Source | Responsible for | NOT used for |
|---|---|---|
| CVM | Financial statements (DFP since 2010, ITR since 2011), filings, disclosures, ticker bridge (FCA) | — |
| BCB | Macro indicators, FX, interest rates, banking data | Company-level data |
| Receita Federal | Registry identity: CNPJ, CNAE, registration status, address | **Any financial data** (tax filings/revenue of private companies are not public) |
| B3 | Quotes and market data, **subject to B3 terms of use** **[verify]** | — |

Consequences:
- Private (non-CVM) companies only get registry data for now. Some publish statements in the Central
  de Balanços (see `docs/sources.md`), which still needs a spike. Prompts
  such as `counterparty_check` must say so explicitly instead of inferring health from `capital_social`.
- CVM open-data files are refreshed weekly, so the newest filings may lag
  the official filing system → ingestion records `source_updated_at` and tools warn when data may be stale.
- Quarterly (ITR) history starts in 2011, annual (DFP) in 2010.
- **Licensing:** as an open-source project, Lastro distributes *code*, not data. Each user's
  installation downloads data from the official sources. Terms of use for B3 (and CVM/BCB open-data
  licenses) must be checked before Phase 4 **[verify]**.
- Serpro's paid CNPJ API (limited free trial **[verify]**) is **not** used: a trial is not a
  dependency we can build on.

**Scope note:** `CLAUDE.md` currently names only BCB and CVM. Adding B3 and Receita Federal is a
scope expansion and `CLAUDE.md` should be updated once this plan is approved.

### Cross-source identity (the hardest data problem)
| Source | Primary key for a company |
|---|---|
| CVM | `CD_CVM` and `CNPJ_CIA` |
| B3 | Ticker (`PETR4`), ISIN |
| Receita | CNPJ (14 digits; first 8 = root/`CNPJ básico`) |
| BCB | Not company-level (macro) |

The link **ticker → CNPJ** is not trivial. The CVM FCA "valor mobiliário" dataset is the most
promising official bridge **[verify]**. A dedicated `company_identity` table and a
`resolve_company` tool are therefore core, not optional.

Why it is hard:
- **Cardinality:** one company → many tickers (ON/PN/units/BDRs); one company → many CNPJs
  (establishments share the 8-digit root); a listed holding ≠ its operating subsidiaries.
- **Time:** tickers, names and registration status change (renames, mergers, delistings); a mapping
  is only valid for a period → identifiers need `valid_from` / `valid_to`.
- **Coverage gaps:** not every CVM registrant is listed on B3 (e.g. debt-only issuers); not every
  ticker is a CVM company (ETFs, BDRs, FIIs).
- **Format:** CNPJ with/without punctuation; **alphanumeric CNPJ** for new registrations
  (IN RFB 2.229/2024, from July 2026 **[verify]**) → CNPJ is always a `str`, never an integer.
- **Names:** razão social vs. trading name vs. brand; accents, "S.A." vs "SA" → fuzzy matching.

Proposed model: internal surrogate `company_id` + an `identifiers` table
(`company_id, scheme, value, valid_from, valid_to, source`). `resolve_company` returns ranked
candidates when ambiguous instead of silently guessing.

---

## 3. MCP primitives — what goes where

MCP defines three server primitives, distinguished by **who controls them**:

| Primitive | Controlled by | Use in Lastro |
|---|---|---|
| **Tools** | The model (LLM decides to call) | Parameterized queries and deterministic calculations |
| **Resources** | The application/client (attached as context) | Stable, URI-addressable reference material: catalogs, methodology, company snapshots |
| **Prompts** | The user (explicitly chosen, e.g. slash command) | Reusable analysis workflows that orchestrate tools |

A common mistake is to make everything a tool. Reference data the model needs to *read* (e.g. the
ratio formulas) is better as a resource; workflows the user wants to *trigger* are better as prompts.

---

## 4. Architectural decisions (to discuss)

Each decision has a recommendation; none is final until approved.

### D1 — Language and SDK — ✅ APPROVED
- **Python + official `mcp` SDK 2.x (`MCPServer`, formerly FastMCP)** — best data ecosystem (DuckDB, Polars, pandas),
  decorators derive JSON Schema from type hints + Pydantic.
- TypeScript SDK — most mature MCP SDK, weaker data tooling.
- **Recommendation:** Python 3.12+, `uv` for env/deps, Pydantic v2 for contracts.

### D2 — Live fetch vs. ingest-then-query — ✅ APPROVED (hybrid)
- *Live passthrough:* each tool call hits the source. Simple, always fresh; slow, rate-limited,
  impossible for bulk ZIP sources (you can't download 300 MB per question).
- *Ingest-then-query:* scheduled jobs load sources into a local store; tools query the store.
  Fast, reproducible, enables cross-source joins; requires ingestion pipeline and freshness tracking.
- **Recommendation: hybrid by source shape.**
  - Bulk sources (CVM, B3 COTAHIST, Receita) → ingest.
  - Small live APIs (BCB SGS/Olinda) → live fetch + local cache with TTL.

### D3 — Storage engine — ✅ APPROVED (DuckDB)
- **DuckDB + Parquet** — embedded (no server), columnar, excellent for analytics, reads CSV/Parquet directly.
- PostgreSQL — concurrent writes, mature, but a server to operate and row-oriented.
- SQLite — embedded but row-oriented, slow for aggregations.
- **Recommendation:** DuckDB for v1. Revisit if we need concurrent multi-user writes.
  (Vector storage for RAG is a separate decision — D9.)

### D4 — Tool granularity — ✅ APPROVED
- *Thin wrappers* (`get_sgs_series(code)`, `get_cvm_dfp_csv(...)`): leaks source quirks to the LLM,
  many calls per question, more room for the model to misinterpret raw data.
- *Task-level tools* (`get_financial_statements(company, period)`, `compute_ratios(...)`):
  normalized output, fewer calls, deterministic logic stays in code.
- **Recommendation:** task-level tools over a normalized domain model. Keep the count small
  (~10–15); every tool description competes for the model's attention and context.

### D5 — Free-form analysis: read-only SQL tool? — ✅ APPROVED (later)
- *Yes (`query_sql`)*: maximum flexibility; the LLM can answer questions we didn't anticipate.
  Risks: expensive queries, the model writing wrong SQL silently, schema must be exposed.
- *No*: only curated tools; safer, less flexible.
- **Recommendation:** add `query_sql` **later (Phase 5)**, read-only connection, row/time limits,
  schema exposed as a resource. Curated tools first so we learn what is actually missing.

### D6 — Provenance envelope — ✅ APPROVED (provenance in a dedicated field)
Every tool result is an envelope whose **main payload is isolated from metadata**, so sources never
pollute the result itself:
```
data:        # the answer only — rows/values, no source fields mixed in
provenance:  # list of sources used, each with a local id
  - id: "src1"
    source: CVM | BCB | B3 | RFB
    dataset: e.g. "DFP 2025 / DRE consolidated"
    url: original download/API URL
    reference_date: period the data refers to
    retrieved_at: when we fetched/ingested it
    version: filing version / file hash
warnings: [e.g. "restated in VERSAO 2", "values scaled from MIL"]
```
- When a result mixes sources (e.g. `compare_companies`), rows carry only a short `source_ref: "src1"`
  pointing into `provenance`, instead of repeating the full source per row.
- Provenance must stay inside the model-visible result (`structuredContent`), **not** in MCP `_meta`:
  clients are not required to show `_meta` to the model, and the model needs it to cite sources.

Exact schema → `docs/schemas.md`. Uses MCP structured output (`outputSchema` + `structuredContent`)
so clients can validate results.

### D7 — Web search: inside or outside this server? — ✅ APPROVED (outside, for now)
- *Inside:* one server for everything; but it mixes **authoritative** data with **unverified**
  web content, adds an external paid dependency, and duplicates what clients (Claude, etc.) already offer.
- *Outside (harness-level or separate MCP server):* clear trust boundary.
- **Recommendation:** outside. Lastro's server is the "source of truth" server. The harness can
  combine it with a web-search tool and label those results as unverified.

### D8 — Transport — ✅ APPROVED (stdio; first client = Claude Code)
- `stdio` — client launches the server as a subprocess; simplest; ideal for Claude Code/Desktop.
  **Gotcha:** stdout is the protocol channel → all logs must go to stderr or a file.
- Streamable HTTP — remote/multi-client; needs auth.
- **Recommendation:** stdio first; HTTP when the harness exists.

### D9 — RAG (deferred)
Text-heavy sources (IPE material facts, FRE sections, explanatory notes) are the RAG corpus.
Decisions on chunking, embeddings, vector store (DuckDB VSS vs. LanceDB vs. pgvector) and hybrid
search are deferred to their own document. The MCP server will expose it as a `search_disclosures` tool.

### D10 — Observability
Structured JSON logs for every tool call: tool name, arguments, duration, row count, sources hit,
cache hit/miss, error. A `trace_id` per call. Logged to stderr/file (see D8).

### D11 — Errors
- Protocol errors (unknown tool, invalid args) → handled by SDK.
- Domain errors (company not found, period not filed yet) → tool result with `isError: true` and an
  actionable message, so the **model can self-correct** (e.g. "ticker PETR5 not found; did you mean PETR4?").

### D12 — LGPD (Receita QSA data)
Partner names are personal data. Options: exclude QSA entirely, expose only for legal entities,
or expose as-is (it is public data). **Recommendation:** v1 exposes only aggregated/legal-entity
partner data; revisit with an explicit policy.

---

## 5. Capability surface (proposed)

Names and parameters are indicative; schemas come in `docs/schemas.md`.

### 5.1 Tools

**Identity & registry**
| Tool | Purpose | Sources |
|---|---|---|
| `search_companies(query, limit)` | Fuzzy search by name, ticker, CNPJ | CVM cadastro + FCA |
| `resolve_company(identifier)` | Canonical identity: CNPJ, CD_CVM, tickers, name, status | CVM, (B3) |
| `get_company_profile(company, year)` ✅ | Reference form (FRE, 2010+): share capital, ownership tree, auditors, management pay per body, related-party transactions. Registry data (CNAE, listing segment) still to come | CVM (RFB later) |
| `get_cnpj_registry(cnpj)` | Receita registry data for any CNPJ (not only listed companies) | RFB |

**Financial statements (CVM)**
| Tool | Purpose |
|---|---|
| `list_filings(company, kind, year_from, year_to)` | Which DFP/ITR/FRE filings exist, with versions and dates |
| `get_financial_statements(company, statement, period, basis)` | Normalized BP/DRE/DFC/DVA lines; `basis` = consolidated/individual |
| `get_account_history(company, account, periods)` | One line (e.g. net revenue) across time |

**Analytics (deterministic, in code — never computed by the LLM)**
| Tool | Purpose |
|---|---|
| `compare_companies(companies, start, end)` ✅ | Margins, ROE, net debt/EBITDA and growth for 1 to 10 companies over the same period. Replaces the planned `compute_ratios` and `compute_growth` |
| `adjust_for_inflation(values, index, base_month)` ✅ | Nominal → real using IPCA or IGP-M from BCB; each value at the prices of its month |

**Market (B3)**
| Tool | Purpose |
|---|---|
| `get_price_history(ticker, start, end)` | Daily OHLCV from COTAHIST (flagged as **unadjusted**) |
| `get_market_multiples(company, date)` | P/E, P/BV, EV/EBITDA joining price × shares × statements (Phase 4+) |

**Macro (BCB)**
| Tool | Purpose |
|---|---|
| `get_macro_series(series, start, end, frequency)` | Curated aliases (`selic`, `ipca`, `cdi`, `igpm`, ...) + raw SGS code |
| `get_exchange_rate(currency, date_or_range)` | PTAX buy/sell |
| `get_market_expectations(indicator, reference_period)` | Focus survey |

**Disclosures / RAG (later)**
| Tool | Purpose |
|---|---|
| `list_disclosures(company, start, end, text)` ✅ | IPE index (2010+): material facts, notices, minutes; links to the documents |
| `search_disclosures(query, company, start, end)` | Semantic + keyword search over disclosure text |

**Power-user (later, see D5)**
| Tool | Purpose |
|---|---|
| `query_sql(sql, limit)` | Read-only SQL on the analytical store |

**Explicitly outside this server:** `web_search`, `web_fetch`, general code execution (D7).

### 5.2 Resources

| URI | Kind | Content |
|---|---|---|
| `lastro://catalog/datasets` | static | Datasets, source URLs, last ingestion, coverage period |
| `lastro://catalog/macro-series` | static | Curated BCB series: alias, SGS code, unit, frequency |
| `lastro://methodology/indicators` ✅ | static | Exact formula for each ratio, including CVM account mapping |
| `lastro://reference/chart-of-accounts` | static | Standard CVM account codes and meaning per layout (industrial / bank / insurer) |
| `lastro://schema/analytical-store` | static | Table/column docs (needed by `query_sql`) |
| `lastro://company/{cnpj}/profile` | template | Company snapshot |
| `lastro://company/{cnpj}/filings` | template | Filing index |

### 5.3 Prompts

| Prompt | Arguments | Workflow |
|---|---|---|
| `company_analysis` | `company` | Profile → 5y statements → ratios → recent disclosures → summary with citations |
| `peer_comparison` | `companies[]`, `period` | Resolve all → compare_companies → narrative |
| `earnings_review` | `company`, `quarter` | ITR vs prior quarter/year, highlights, restatements |
| `macro_briefing` | `start`, `end` | Selic, IPCA, FX, Focus expectations |
| `counterparty_check` | `cnpj` | Receita registry status, CNAE, age, capital — basic due-diligence |

Every prompt instructs the model to cite the `provenance` entries and never state numbers that did
not come from a tool result.

---

## 6. Proposed project layout

```
lastro/
  src/lastro/
    connectors/      # one module per source; HTTP/file I/O only, returns raw typed records
      cvm.py  bcb.py  b3.py  rfb.py
    ingestion/       # bulk download → parse → normalize → write to store
    storage/         # DuckDB access, migrations, cache
    domain/          # pure models + deterministic logic (ratios, growth, identity)
    mcp_server/      # thin adapter: tools/resources/prompts → domain
    observability/   # logging, tracing
  tests/
    unit/            # pure, no I/O
    integration/     # recorded fixtures (offline)
    live/            # hits real sources; opt-in marker, not in default run
  docs/
```

Dependency direction: `mcp_server → domain → storage/connectors`. Never the reverse.

---

## 7. Roadmap (incremental, each step independently testable)

| Phase | Deliverable | Why this order |
|---|---|---|
| **0 — Spikes** | Script per source; record real responses as fixtures; document quirks; resolve all **[verify]** | Learn the data before modeling it |
| **1 — Walking skeleton** ✅ | stdio MCP server, logging, provenance envelope, **one tool: `get_macro_series`** (BCB) | Smallest live API → learn MCP end-to-end without ingestion complexity |
| **2 — CVM core** ✅ | Ingestion of cadastro + DFP/ITR into DuckDB; `search_companies`, `resolve_company`, `list_filings`, `get_financial_statements` | Core value of the product |
| **3 — Analytics** ✅ | `compare_companies`, `adjust_for_inflation`; methodology resource | Deterministic logic, heavy unit tests |
| **4 — B3** ❌ dropped (2026-12-07) | Lastro will be hosted, and serving B3 quotes to others needs B3's written consent (see `docs/sources.md`). Yahoo Finance and brapi.dev restrict redistribution too. No price data for now | — |
| **5 — Receita + SQL** | CNPJ registry (subset strategy TBD), `get_cnpj_registry`, `query_sql` | Largest dataset, LGPD policy needed |
| **6 — Resources & prompts** | Full resource catalog and prompts | Needs tools to exist first |
| **7 — RAG** | Disclosure ingestion, embeddings, `search_disclosures` | Separate design doc |
| **8 — Harness & HTTP** | Streamable HTTP transport, auth, agent harness with web search | Consumer of everything above |

---

## 8. Resolved questions (2026-12-02)

1. Python + `uv` + DuckDB → **yes**.
2. Web search → **outside** the MCP server.
3. B3 and Receita → **after CVM + BCB are solid** (Phases 4–5).
4. Receita dataset → **on demand** — ✅ APPROVED with conditions. Download the official dump, keep
   it compressed, ingest into DuckDB only the CNPJs of interest (CVM-registered companies + CNPJs
   requested by tools = the *tracked set*). No Serpro API, no third-party API in v1.
   Mandatory conditions:
   - **R1** Every dump is identified by its competência (`YYYY-MM`) and a version (file hashes).
   - **R2** Monthly ingestion is append-only: new snapshot rows are added, previous snapshots are never deleted.
   - **R3** `get_cnpj_registry` never presents data as current without its reference date (competência).
   - **R4** If the latest ingested snapshot is outdated, the tool says so explicitly (`STALE_SNAPSHOT` warning).
   - **R5** Ingesting a newer snapshot refreshes the whole tracked set, so no cached CNPJ is served from an
     older snapshot when a newer one exists.
5. First client → **Claude Code (stdio)**; custom harness later.
6. Historical depth → **2010+** for DFP, **2011+** for ITR (source availability).

## 9. Still open
- D9 (RAG design), D12 (LGPD policy for QSA), B3 terms of use.
