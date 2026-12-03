# Data sources

Checked on 2026-12-03. "Tested" means a real request returned data; "page only" means the page opens
but no data was downloaded.

## Adopted
| Source | Gives us | Phase |
|---|---|---|
| BCB SGS | Rates, inflation, FX series | 1 |
| CVM DFP / ITR / FCA / registry | Statements, share counts, tickers, company registry | 2 |

## Recommended next
| Source | Gives us | Status | Suggested phase |
|---|---|---|---|
| BCB Focus (Olinda) | Market forecasts | tested, no key | 1 |
| BCB PTAX (Olinda) | FX for other currencies | tested, no key | 1 |
| IBGE aggregates API | GDP, inflation detail, sector activity | tested, no key | 1 |
| CVM FRE, IPE, VLMO, buybacks | Reference form, material facts, insider trades, buybacks | listed in CVM's catalog; FRE and IPE are ODbL | 2 (data), 7 (text) |
| BCB IF.data | Bank-specific indicators; fills the gap left by banks having no comparable revenue | tested, no key | 3 |
| B3 COTAHIST | Daily prices | file reachable (89 MB for 2025) | 4 |
| SEC EDGAR | Brazilian companies listed in the US, in USD; independent cross-check of CVM | tested (Petrobras) | 4 |
| Central de Balanços (SPED) | Statements published by **closely held** companies | page only; no public API confirmed | spike before 5 |
| PGFN | Federal tax debt by debtor, quarterly | download links seen; includes individuals, so filter to companies (LGPD) | 5 |

## Available if needed
GLEIF (company IDs), IPEAData (aggregator, overlaps BCB/IBGE), Tesouro Transparente, SICONFI
(public-sector accounts), BNDES: tested, no key. Portal da Transparência (sanctions): needs a free key.
ANEEL: catalog responds. SUSEP: page only.

## Terms
- CVM datasets read so far (DFP, ITR, FCA, FRE, IPE, registry): ODbL.
- B3 says historical quotes are its exclusive property, for consultation only, and commercial use needs
  written permission. Lastro must not redistribute them. Read the current policy before Phase 4.
- SEC asks automated clients to identify themselves with a contact; each user must configure their own.
