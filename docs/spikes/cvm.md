# Spike — CVM open data

Date: 2026-12-03 · Files: DFP 2023/2024, ITR 2024, FCA 2024, `cad_cia_aberta` · Fixtures: `tests/fixtures/cvm/`

Counts below refer to the 2024 files (consolidated statements unless noted).

## Confirmed assumptions
- DFP and FCA start in 2010, ITR in 2011. DFP is documented as updated weekly; its license is ODbL.
- Latin-1, `;`, CRLF, ISO dates. Parse with quoting disabled: some fields contain literal `"`.
- `DT_RECEB` (filing index) and `ST_CONTA_FIXA` exist. `VL_CONTA` is `decimal(29,10)`.
- `ESCALA_MOEDA` is `MIL` or `UNIDADE`; both occur.
- Small enough to ingest whole: one year is about 13 MB (DFP) + 33 MB (ITR) zipped.

## Findings that affect the design

| # | Finding | Evidence | Consequence |
|---|---|---|---|
| C1 | **Only the latest version of each filing has statement data.** The index lists every version | 0 filings with 2+ versions in the data; data version = highest indexed version in 704/704 DFP and 2146/2146 ITR filings | Superseded versions are not in these files, but can be downloaded one by one (see below) |
| C2 | Comparatives do change a year later | FY2023 in DFP 2023 vs DFP 2024: 113 of 441 companies differ in at least one standard income-statement account | `latest` vs `as_reported` is worth having |
| C3 | **Earnings per share (`3.99.*`) is not scaled**, although its rows say `MIL` | Petrobras `3.99.01.01` = 2.84, scale `MIL`. All fractional DRE values are in `3.99.*` | Never multiply `3.99.*` by 1000 |
| C4 | `3.99` and `3.99.01` are headings with value 0 | Petrobras | A zero there is not "EPS = 0" |
| C5 | **The same code means different things per layout** | Net income is `3.11` (industrial, bank A), `3.09` (bank B), `3.13` (insurer). `3.05` is EBIT for industrial and pre-tax profit for banks | Find accounts by name, not by code. Bank B uses `3.13` in individual statements |
| C6 | **ITR income statements carry quarter and year-to-date rows** under the same code | Petrobras revenue, June 2024: 122.3 bn (quarter) and 240.0 bn (half-year) | `period_start` must be part of every lookup |
| C7 | ITR cash flow is year-to-date only | Petrobras | Q2 and Q3 cash flow are derived too, not only Q4 |
| C8 | Q4 = FY − 9M works | Petrobras revenue: 490.829 − 369.561 = 121.268 bn; Q1+Q2+Q3 = 9M exactly | Keep the rule; use this as a test vector |
| C9 | **Some rows are repeated, a few with different values** | 54,639 identical repeats and 175 conflicting values (11 filings) across DFP 2011/2023/2024 and ITR 2024 | Keep identical rows once. Leave conflicting values out and report them: neither the index nor row order says which is right |
| C10 | Fiscal years do not always end in December | 9 of 467 companies; some first years are partial | Quarters follow the company's fiscal year, not the calendar |
| C11 | DMPL has an extra dimension, `COLUNA_DF` | header | It does not fit `statement_line` |
| C12 | FCA maps ticker → CNPJ, but the field is free text | 570 filled rows; values include `NÃO HÁ`, `0`, `B3` | Validate the format. No valid-looking ticker mapped to 2 CNPJs |
| C13 | FCA's `Data_Inicio_Negociacao` is not the ticker's start date | `PETR4` shows 2018-05-14, its governance-segment date | Do not use it as `valid_from`; use the yearly FCA files |
| C14 | One CNPJ can have several `CD_CVM` over time | 34 CNPJs; none has 2 active codes | Supports S1 (`company_id` from CNPJ) |
| C15 | `cad_cia_aberta` repeats companies | 107 codes repeat, differing only in `TP_MERC` | Deduplicate by `CD_CVM` |
| C16 | `cad_cia_aberta` has contact-person names and e-mails | header | Do not ingest those columns (LGPD) |

C13's explanation (the date matches the move to governance Level 2) is an inference; the mismatch itself is observed.

## Do we lose anything by using only the latest version?
Rarely. 139 of 709 DFP 2024 filings were resubmitted. In a random sample of 15, only 2 changed any
standard account (individual balance sheet and income statement) between the first and the last version.
The sample is small, so treat this as "uncommon", not as a rate.

It matters for one kind of question: what investors knew on a past date. For that, `LINK_DOC` in the
index still serves old versions (tested: 2024 and 2011). Packages are up to about 15 MB, the server often
drops the connection (HTTP/1.0 with retries worked), and 2011 uses an older file format. So: on demand only.

## Schema corrections (approved 2026-12-03)

| # | Change to `docs/schemas.md` | Because |
|---|---|---|
| P1 | `as_reported` = value in the filing of its own year (latest version), not the first version published | C1 |
| P2 | `statement_line.value` becomes `DECIMAL(38, 10)`; add `unit` (`BRL` or `BRL_per_share`) | C3 |
| P3 | No `layout` field: accounts are found by name. Approved as "4 layouts", but a fifth turned up and names cover all of them | C5 |
| P4 | Leave DMPL (`equity_changes`) out of Phase 2 | C11 |
| P5 | `fiscal_year` and quarters follow the company's fiscal year; responses always show start and end dates | C10 |

## Full history (2010–2026, checked 2026-12-03)
- 33 statement archives, 41.8 million clean lines. No unexpected currency, scale or column in any year.
- 619 conflicting values in 34 filings.
- Assets equal liabilities plus equity in 133,611 of 133,663 balance sheets.
- Foreign issuers (JBS N.V., Nu Holdings) are missing from `cad_cia_aberta`; they are added from the filing index.
- ITR 2020 has a few garbled account names at the source.
- A filing that uses both cash flow methods (2 found) can show false conflicts.

## Found in code review (2026-12-05)
- **Blank statements.** 16,993 statements are all zeros: consolidated statements of companies without
  subsidiaries (TIM), and previous-period columns left empty (Banco do Brasil's 2024 balance sheet in its 2025
  filing). The loader drops them and lists them in `blank_statement`.
- **Wrong scale.** 1,036 filings of 124 companies show total assets about 1000 times off from another filing for
  the same date: one side was filed in units, the other in thousands (Serena Geração's quarterly filings since
  2023). Nothing tells which is right, so `scale_conflict` lists both and tools use neither. A 1000x jump between
  *different* dates is not used as evidence: a new company can really grow that much.
- **Restated pieces.** A later filing can restate nine months whose full year has not been restated yet (Raia
  Drogasil, 2025). Subtracting them would mix the two; calculated periods then use the values first filed.
- **Layout changes.** Santander's 2025 annual filing moved net income from 3.09 to 3.11 and renamed it. Indicators
  read each filing in its own layout before adding periods up.
- **Several CVM codes.** 5 companies filed under more than one code; one filed the same date under both.
- **Delisted companies** keep filing registration forms with the ticker left empty.
- **Odd fiscal years.** Some new companies start their first year on the founding date (2025-04-10), so January to
  December cannot be calculated for them.

## Not checked
- Balance-sheet layouts per sector.
- Alphanumeric CNPJ: none in the registry today.
