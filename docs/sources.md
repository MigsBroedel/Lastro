# Data sources

Checked on 2026-12-03. "Tested" means a real request returned data; "page only" means the page opens
but no data was downloaded.

## Adopted
| Source | Gives us | Phase |
|---|---|---|
| BCB SGS | Rates, inflation, FX series | 1 |
| CVM DFP / ITR / FCA / registry | Statements, share counts, tickers, company registry | 2 |
| CVM IPE | Index of disclosures (links, not text) | 2 |
| CVM FRE (5 of 36 tables) | Share capital, ownership, auditors, management pay per body, related-party transactions | 2 |

## Recommended next
| Source | Gives us | Status | Suggested phase |
|---|---|---|---|
| BCB Focus (Olinda) | Market forecasts | tested, no key | 1 |
| BCB PTAX (Olinda) | FX for other currencies | tested, no key | 1 |
| IBGE aggregates API | GDP, inflation detail, sector activity | tested, no key | 1 |
| CVM VLMO, buybacks; IPE text | Insider trades, buybacks; material-fact text | listed in CVM's catalog; IPE is ODbL | 2 (data), 7 (text) |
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
  written permission. Lastro must not redistribute them.
- B3, read 2026-12-05 (not legal advice):
  - [Website terms](https://www.b3.com.br/pt_br/termos-de-uso-e-protecao-de-dados/termos-de-uso/): data on the
    site are "para uso exclusivamente pessoal"; reproduction, publication, distribution or redistribution needs
    B3's prior written consent. Nothing about automated downloads.
  - [Market Data commercial policy v3.0.4](https://b3.com.br/data/files/6D/77/9D/65/0AB929106EEC8429AC094EA8/Politica%20Comercial%20de%20Market%20Data%20v3.0.4.1.pdf)
    (in force from 2025-01-01), 7.9 and 7.10: end-of-day and historical data "podem ser distribuídos sem custo
    pelos DISTRIBUIDORES ou REDISTRIBUIDORES sem a necessidade de autorização prévia". That applies to
    distributors, who must sign B3's distribution contract (chapter 3), not to Lastro or its users.
  - Consequence: each user downloads the files on their own machine for personal use. Lastro never hosts,
    publishes or commits B3 data, including test fixtures.
- SEC asks automated clients to identify themselves with a contact; each user must configure their own.

## Personal data in the reference form (FRE), decided 2026-12-07
CVM publishes the FRE in full, CPFs included. Being public does not make every column fit to republish
(LGPD art. 6, purpose and minimization), and a hosted Lastro would be a new point of distribution. So the loader
reads only the columns it needs; the rest never reach the database:
- Ownership: individuals are named only when Resolução CVM 80, Anexo C, requires it: controllers down to the
  individuals who control them (item 6.1.h) and holders of 5% or more of a class (item 6.2). Other individuals
  under the same owner become one unnamed row with their summed holdings. CPF, nationality, state and legal
  representatives are never read.
- Related-party transactions: counterparty, date, subject and amounts. The free-text relation to the company
  (`Relacao_Emissor`) and the reason for the deal often name people, so they are not read. Counterparties cannot
  be told apart as individuals or entities (the person-type and document fields are always empty), so an
  individual counterparty stays named: a known residual risk.
- Auditors: the firm's name, CNPJ and CVM code. The auditor's CPF (an individual auditor) is not read.
- Not loaded at all: managers and committee members, family and subordination relations, and the declarations
  of gender, race, age and disability.
- Test fixtures are real rows with every CPF, legal representative, unnamed individual and free-text relation
  replaced, so no personal data is committed.
