# CVM fixtures

Subsets of official CVM open data (`https://dados.cvm.gov.br/dados/CIA_ABERTA/`), license ODbL.
Files published 2026-11-29, retrieved 2026-12-03. Rows are unmodified (Latin-1, CRLF, `;`), except
`cad_cia_aberta.csv`: cut after `CONTROLE_ACIONARIO` to leave out contact-person data.

| Company (`CD_CVM`) | Case |
|---|---|
| Petrobras (009512) | industrial layout; quarterly vs year-to-date rows |
| Banco do Brasil (001023), Banco Nacional (001350) | two different bank layouts |
| BB Seguridade (023159) | insurer layout |
| CPX (027839) | duplicated rows |
| CELPAR (016675) | `ESCALA_MOEDA = UNIDADE` |
| Jalles Machado (025496) | fiscal year ending in March |
| Automob (027707), DFP 2023 | same account published with different values |
