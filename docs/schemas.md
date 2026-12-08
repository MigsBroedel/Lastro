# Lastro — Schemas

Status: **S1–S8 APPROVED (2026-12-02).** Corrections P1–P5 from the CVM spike approved and applied (2026-12-03).
Last updated: 2026-12-02
Depends on: `docs/mcp-server-plan.md` (decisions D1–D8, R1–R5).

Scope of this draft: conventions, response envelope, storage model, and tool contracts for
**Phase 1** (`get_macro_series`) and **Phase 2** (CVM core). Receita storage is included because its
conditions (R1–R5) shape the snapshot model shared by every source.

Notation: Python / Pydantic-style pseudo-code. Final code will use Pydantic v2 models; the MCP SDK
derives each tool's `inputSchema` / `outputSchema` (JSON Schema) from them.

---

## 1. Conventions

| Concept | Rule | Why |
|---|---|---|
| CNPJ | `str`, 14 chars, normalized (no punctuation, uppercase). Validated with check digits. Never `int`. | Leading zeros; alphanumeric CNPJ **[verify]** |
| CNPJ root | `str`, first 8 chars | Groups establishments of one entity |
| CD_CVM | `str` (not `int`) | It is an identifier, not a quantity |
| Ticker | `str`, uppercase (`PETR4`) | |
| Dates | ISO 8601 `YYYY-MM-DD`; datetimes in UTC with `Z` | Sources use `dd/MM/yyyy`; converted at the connector boundary |
| Competência | `str` `YYYY-MM` | Receita monthly snapshots |
| Money | `Decimal` internally, `DECIMAL(38, 10)` in DuckDB, always **scaled to units** (CVM `MIL` × 1000) | Floats accumulate errors in sums/ratios — see S2 |
| Currency | Explicit `currency: "BRL"` field | Never implied |
| Units of non-monetary values | Explicit `unit` (e.g. `"percent_per_month"`, `"ratio"`, `"BRL_per_USD"`) | The model must never guess units |
| Enums | English identifiers in code; original Portuguese labels kept in a `source_label` field where useful | Code in English, data faithful to source |

---

## 2. Response envelope (D6)

Every tool returns `ToolResponse[T]` as MCP `structuredContent`. A short human-readable text
summary is also returned in `content` for clients that ignore structured output.

```python
class ToolResponse(BaseModel, Generic[T]):
    data: T                          # the answer only — no source fields mixed in
    provenance: list[SourceRef]      # ≥ 1 entry whenever data is non-empty
    warnings: list[Warning] = []
    as_of: date | None               # reference date of the newest data point in `data` (R3)
    trace_id: str                    # correlates with server logs (D10)

class SourceRef(BaseModel):
    id: str                          # local id, e.g. "src1"; rows point here via `source_ref`
    source: Literal["CVM", "BCB", "B3", "RFB"]
    dataset: str                     # e.g. "DFP/DRE_con", "SGS", "CNPJ/Estabelecimentos"
    url: HttpUrl                     # exact file or API URL used
    snapshot_id: str | None          # for bulk sources: which ingested snapshot
    reference_period: Period | None  # what period the data describes
    source_updated_at: datetime | None  # when the source last changed the file/series (if known)
    retrieved_at: datetime           # when Lastro fetched/ingested it
    version: str | None              # filing VERSAO, file hash, etc.

class Warning(BaseModel):
    code: WarningCode
    message: str                     # actionable, written for the model
    source_ref: str | None = None

class WarningCode(StrEnum):
    STALE_SNAPSHOT  = "stale_snapshot"    # R4: newer data exists or is expected upstream
    RESTATED        = "restated"          # filing has later versions / values differ from original
    DERIVED_VALUE   = "derived_value"     # computed by Lastro (e.g. Q4 = FY − 9M)
    UNADJUSTED      = "unadjusted"        # prices not adjusted for corporate actions
    TRUNCATED       = "truncated"         # result cut to respect limits
    PARTIAL_DATA    = "partial_data"      # some requested periods/items missing
    AMBIGUOUS_MATCH = "ambiguous_match"   # identity resolved with < full confidence
```

Domain errors (not found, invalid period) are returned as an MCP tool result with `isError: true`
and the body below, so the model can self-correct (D11):

```python
class ToolError(BaseModel):
    code: Literal["not_found", "ambiguous", "invalid_argument", "source_unavailable", "not_yet_filed"]
    message: str
    suggestions: list[str] = []     # e.g. ["PETR4", "PETR3"]
```

---

## 3. Storage model (DuckDB)

### 3.1 Snapshots — shared by all bulk sources (R1, R2, R5)

```sql
CREATE TABLE source_snapshot (
    snapshot_id        VARCHAR PRIMARY KEY,  -- e.g. 'RFB:CNPJ:2026-11:3f2a…'
    source             VARCHAR NOT NULL,     -- CVM | B3 | RFB
    dataset            VARCHAR NOT NULL,     -- 'CNPJ', 'DFP', 'ITR', 'COTAHIST', 'CAD_CIA_ABERTA'
    competencia        VARCHAR,              -- 'YYYY-MM' (RFB) or year (CVM/B3)
    content_hash       VARCHAR NOT NULL,     -- hash of downloaded files → version (R1)
    source_url         VARCHAR NOT NULL,
    source_updated_at  TIMESTAMP,
    ingested_at        TIMESTAMP NOT NULL,
    status             VARCHAR NOT NULL      -- 'running' | 'complete' | 'failed'
);
```
A re-download with an identical `content_hash` is a no-op (idempotent ingestion).
Only `status = 'complete'` snapshots are visible to tools — a failed ingestion never half-replaces data.

### 3.2 CVM (implemented)

See `src/lastro/ingestion/cvm_load.py` for the tables. The database is rebuilt from the downloaded files
on every ingestion and replaces the old one only when complete, so `source_snapshot` is not needed here.
Ticker links need no validity dates: from 2018 (first year with tickers) to 2026, no ticker ever pointed
to two companies.

Reference form (FRE): `reference_form` holds every version CVM's index lists; the `fre_*` tables hold the
details, which CVM's yearly files carry only for each company's latest version (`has_details` marks it).
The columns read, and why the others are not: `docs/sources.md`.

### 3.4 BCB cache (live source, D2)

```sql
CREATE TABLE macro_series (           -- curated catalog, also exposed as a resource
    alias       VARCHAR PRIMARY KEY,  -- 'selic_target', 'ipca_monthly', 'cdi_daily', 'usd_brl_ptax_sell'
    sgs_code    INTEGER NOT NULL,     -- codes to be confirmed in Phase 0 [verify]
    name        VARCHAR NOT NULL,
    unit        VARCHAR NOT NULL,
    frequency   VARCHAR NOT NULL      -- 'daily' | 'monthly' | ...
);

CREATE TABLE macro_observation (
    sgs_code      INTEGER NOT NULL,
    obs_date      DATE NOT NULL,
    value         DECIMAL(38, 8) NOT NULL,
    retrieved_at  TIMESTAMP NOT NULL,
    PRIMARY KEY (sgs_code, obs_date)
);
```
Cache rule (proposal): past observations are immutable after N days; a request whose range touches
recent dates re-fetches that tail. See S5.

### 3.5 Receita (R1–R5)

```sql
CREATE TABLE rfb_tracked_cnpj (       -- the tracked set (R5)
    cnpj_root    VARCHAR PRIMARY KEY,
    reason       VARCHAR NOT NULL,     -- 'cvm_registered' | 'requested'
    added_at     TIMESTAMP NOT NULL
);

CREATE TABLE rfb_establishment (       -- append-only (R2): one row per (snapshot, cnpj)
    snapshot_id         VARCHAR NOT NULL REFERENCES source_snapshot,
    cnpj                VARCHAR NOT NULL,
    legal_name          VARCHAR,
    trade_name          VARCHAR,
    registration_status VARCHAR,       -- situação cadastral (normalized enum + source_label)
    status_date         DATE,
    main_cnae           VARCHAR,
    secondary_cnaes     VARCHAR[],
    address             STRUCT(...),
    PRIMARY KEY (snapshot_id, cnpj)
);
```
- **R5:** when a newer `RFB:CNPJ` snapshot completes, the ingestion re-extracts the **entire tracked
  set** from it. Tools always read from the latest complete snapshot, so stale rows are never served
  when newer exist — the "cache" is invalidated by construction, not by TTL.
- A CNPJ requested for the first time is extracted from the latest local dump (slow path), added to
  the tracked set, and returned.
- **R4 staleness rule (proposal):** `STALE_SNAPSHOT` when (a) Receita has published a competência
  newer than our latest snapshot (checked against the source index), or (b) we cannot check and
  our latest competência is older than 45 days. See S7.

---

## 4. Tool contracts

### 4.1 Phase 1 — `get_macro_series` (implemented)

The code is the contract: `src/lastro/mcp_server/`. Differences from the draft below: only catalog
aliases are accepted (a raw SGS code has no known unit), errors are plain messages, and envelope fields
that only bulk sources need (`snapshot_id`, `version`, `source_updated_at`) arrive with Phase 2.
There is no local cache yet.

```python
class GetMacroSeriesInput(BaseModel):
    series: str              # alias from lastro://catalog/macro-series, or "sgs:<code>"
    start: date
    end: date | None = None  # default: today
    max_points: int = Field(default=500, le=5000)

class MacroObservation(BaseModel):
    date: date
    value: Decimal

class MacroSeriesData(BaseModel):
    alias: str | None
    sgs_code: int
    name: str
    unit: str
    frequency: str
    observations: list[MacroObservation]
```
Returns `ToolResponse[MacroSeriesData]`. If more than `max_points` observations exist, returns the
most recent ones plus a `TRUNCATED` warning (see S6).

**Grouping (2026-12-07, phase 6).** `group_by` (`month` | `year`) with `aggregate` (`last` | `mean`) returns
`periods` instead of `observations`: one value per period with `observed_on` (for `last`), `points` and
`partial`. Added because the baseline eval (`docs/evals/2026-12-07-macro-impact-baseline.md`) needed 5 to 6
calls per series, and selic_target over 6 years was 78k characters; grouped by year it is 1.3k. Rates per day
or per month cannot be grouped (neither the mean nor the last value of a flow describes a longer period); the
error names the series that does. The grouping is a pure function, `lastro.domain.macro.group_values`.

### 4.2 Phase 2 — companies and statements (implemented)

The code is the contract: `src/lastro/mcp_server/company_tools.py`.

| Tool | Note |
|---|---|
| `search_companies` | Also does what `resolve_company` was planned for; every tool accepts any identifier |
| `list_filings` | Latest version of each filing, with first and last submission dates |
| `get_financial_statement` | Takes exact dates instead of `fiscal_year` + `period`, so comparisons always use the same period. `split_by="year"` (2026-12-07) returns every year between `start` and `end` in one call: `periods` plus one value per period in each account's `values`. Rows are keyed by code **and** name, because below the standard levels a company may reuse a code for another account; a renamed account therefore shows as two rows. `codes` and `names` (2026-12-08) pick branches at full depth after the calculation, so derived periods and restatement checks still see every account; names match words in any order without accents, because one account is filed as "(Perda) Esperada" and "(Perda) de Crédito Esperada". All-zero rows are left out by default (`zero_rows_omitted`), and a `partial_data` warning names breakdowns the company left blank (all children 0) or that do not add up (above rounding and 0.1%): in the 2024 annual filings 1,472 parents have blank breakdowns and only 13 are inconsistent |
| `list_disclosures` | IPE index, latest version of each document; links, not text |
| `get_company_profile` | Reference form (FRE): capital, ownership tree, auditors, pay per body, related parties |

`get_company_profile` uses the most recently delivered form of the year asked (or of any year). `sections`
picks the parts returned (the others are `null`) and `ownership_depth` (default 2) cuts the ownership tree, each
kept row saying how many rows below it were left out. Before them, 44 of the 659 companies with a 2026 form
gave answers over 40,000 characters, too big for a client such as Claude Code; with the defaults, 8 do, all
companies with many direct shareholders. Pay for the
fiscal year that contains the form's reference date is the year's budget (Resolução CVM 80, Anexo C, item 8.2:
"prevista para o exercício social corrente") and is marked `forecast`; the delivery date cannot be used, because
many forms are resubmitted after that year has ended. Checked on the 2010, 2016, 2022 and 2025 files: no form
has more than one such year.

Statements with a period are calculated from whole filed periods. Detail accounts that a company renames
between filings are left out of calculated periods; standard totals are kept.

### 4.2.1 Phase 6 — presenting an answer (implemented 2026-12-08)

`present_analysis` (`src/lastro/mcp_server/answer_tools.py`) is a structured-output tool: the model ends an analysis
by sending `charts` (series by period, each naming its `source` dataset and whether it is in `real_terms`), a
`conclusion` of at most two paragraphs and `unknowns`, each with a `reason`: `not_in_lastro`, `not_fetched` or
`evidence_conflicts`. The reason is the point: "not fetched" can no longer hide behind "missing". It fetches
nothing and is stateless, so it cannot prove that a number came from Lastro; it checks the shape (one value per
period, a source per series, two paragraphs), refuses with what to fix, and warns (`nominal_values`, `partial_data`)
about reais compared across years in nominal terms and about unknowns a tool could answer. A hosted front end can
draw the charts from the call itself.

### 4.3 Phase 3 — indicators (implemented)

`compare_companies`: `src/lastro/mcp_server/indicator_tools.py`. Formulas and their reasons:
`METHODOLOGY` in `src/lastro/domain/indicators.py`, also served as `lastro://methodology/indicators`.

From 2027, CPC 51 (Resolução CVM 237/2025) changes the income statement and revokes the EBITDA definition of
Resolução CVM 156/2022. Account names in 2027 filings must be checked when the first ones arrive.

## 5. Decisions to approve

| # | Question | Recommendation |
|---|---|---|
| **S1** ✅ | Internal `company_id` | **`cnpj:<8-char CNPJ root>`** — deterministic and universal (covers non-CVM companies from Receita). Caveat: a reorganization that moves the listed entity to a new CNPJ yields two `company_id`s; they are linked through `company_identifier` history (successor relation, to design in Phase 2) |
| **S2** ✅ | Money in JSON output | **`Decimal` internally (Python + DuckDB `DECIMAL`); emitted as a JSON number in BRL units** with explicit `currency`/`unit`. Integer cents rejected: 100× misreading risk for an LLM consumer, only applies to money (not rates/FX), and gives no internal gain since `Decimal` is already exact. Float conversion happens once, at serialization |
| **S3** ✅ | Statement view default: `latest` (restated) or `as_reported`? | `latest`, with `RESTATED` warning — matches how analysts compare periods |
| **S4** ✅ | Store both `current` and `previous` period lines from each filing? | Yes — the `previous` column of year N+1 is how restatements of year N appear |
| **S5** ✅ | BCB cache immutability window | Observations older than 90 days are immutable; newer ones re-fetched. Some series are revised, so verify per series in Phase 0 |
| **S6** ✅ | Output size limits (context budget) | `max_points` default 500, `max_depth` default 3, hard caps enforced server-side + `TRUNCATED` |
| **S7** ✅ | RFB staleness threshold when upstream cannot be checked | 45 days after competência |
| **S8** ✅ | Account names: keep Portuguese as filed, or add English labels? | Keep as filed in `name`; English labels only for fixed (standard) accounts in the chart-of-accounts resource |
