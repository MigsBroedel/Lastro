# Spike — BCB SGS API

Date: 2026-12-02 · Fixtures: `tests/fixtures/bcb_sgs/` (real responses; cookies stripped)

Endpoint: `https://api.bcb.gov.br/dados/serie/bcdata.sgs.{code}/dados?formato=json&dataInicial=dd/mm/aaaa&dataFinal=dd/mm/aaaa`
Variant: `.../dados/ultimos/{n}?formato=json`

## Findings

| # | Finding | Evidence | Impact on design |
|---|---|---|---|
| F1 | Response is a JSON array of `{"data": "dd/mm/aaaa", "valor": "<string>"}`. Values are **strings** | all 200 fixtures | Parse `valor` directly into `Decimal` (never through float) |
| F2 | **Daily series: max 10-year window per request** (HTTP 406). Exactly 10y → 200, 10y + 2 days → 406. Daily series also *require* `dataInicial` | `err_daily_window_406` | Connector must split long daily ranges into ≤ 10y chunks and merge |
| F3 | Monthly series (e.g. 433) accept wide/unbounded ranges (433 returned 562 points since 1980) | probe | Chunking only needed for daily series → frequency must be in the catalog |
| F4 | `ultimos/{n}` is capped at **n ≤ 20** (HTTP 400) | `err_ultimos_over_20_400` | Don't use `ultimos` for "latest N" beyond 20; use a date range |
| F5 | **No data in range → HTTP 404**, same status as "series does not exist" | `err_empty_range_404`, `err_series_not_found_404` | Must distinguish by body: empty range is *not* an error for us → return empty data + `PARTIAL_DATA` warning |
| F6 | **Error bodies are inconsistent**: plain text (`A serie nao existe!`), `{"erro": {...}}`, `{"erro": "..."}`, `{"error", "message", "syntax"}` | all `err_*` fixtures | Error classification needs status code + tolerant body parsing; keep the raw body in logs |
| F7 | Bad date format → 400 with Portuguese message | `err_bad_date_format_400` | Connector always formats dates itself; never passes user strings through |
| F8 | **No metadata endpoint** (`.../bcdata.sgs.433` → 404 "endpoint not found!") — name, unit, frequency are not available from this API | probe | Our curated `macro_series` catalog is **required**, not optional. A separate SOAP service does have names and units (below) |
| F9 | Series 432 (Selic target) is published on **calendar days including weekends and future dates** (on 2026-12-02 it already had values up to 2026-12-09) | `selic_target_432_last10` | Must clip to `end ≤ today` or flag; a "latest value" is not "today's value" |
| F10 | Series 12 (CDI) and 1 (USD PTAX sell) are **business days only** (CDI 2024-Q1 = 61 rows) | `cdi_12_2024_q1`, `usd_1_2024_jan` | Missing weekend dates are normal, not gaps — don't warn about them |
| F11 | Units observed: 432 = % p.a.; 11/12 = % per day; 433/189 = % per month; 1 = BRL per USD (4 decimals) | values | Each catalog entry needs an explicit unit; confirms D6/S2 |
| F12 | Responses carry `cache-control: public, max-age=900` and a `correlation-id` header | headers | Log `correlation-id` in traces (D10); 15-min upstream cache hints recent-data TTL |

## Confirmed SGS codes (from values, names still to be confirmed against BCB docs)

| Alias (proposed) | Code | Frequency | Unit | Status |
|---|---|---|---|---|
| `selic_target` | 432 | daily (calendar) | % p.a. | values consistent |
| `selic_daily` | 11 | daily (business) | % per day | values consistent |
| `cdi_daily` | 12 | daily (business) | % per day | values consistent |
| `ipca_monthly` | 433 | monthly | % per month | values consistent |
| `igpm_monthly` | 189 | monthly | % per month | values consistent |
| `usd_brl_ptax_sell` | 1 | daily (business) | BRL/USD | values consistent |

Confirmed on 2026-12-03 with the official SOAP service (`www3.bcb.gov.br/wssgs/services/FachadaWSSGS`,
`getUltimoValorXML`). The full catalog is in `src/lastro/domain/macro.py`.

Also found: monthly series return the whole month for any day in it, so requests are never split inside
a month; and rows are not always in date order.

## Decision (2026-12-03): chunked requests are all-or-nothing
If a range needs several chunks and any chunk fails (after retries), the whole call fails with
`source_unavailable`. Partial series are never returned: a silent hole would corrupt accumulated
rates and averages. An *empty* chunk (F5) is a valid answer, not a failure.

## Open items
- Rate limiting: none observed in ~20 requests; behavior under load unknown.
- Revisions: whether past values are ever revised (affects S5 cache immutability) — not observable in one spike.
- Olinda (PTAX by currency, Focus) — separate spike.
