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

`dfp_2025/`: complete annual statements for 2025, same rules.

| Company (`CD_CVM`) | Case |
|---|---|
| Vale (004170) | leases inside the loans account |
| Magazine Luiza (022470) | leases outside the loans account |
| Bradesco (000906) | bank |
| Norte Energia (025097) | individual statements only |
| Raia Drogasil (005258), Santander (020532) | also `itr_2025/`, `itr_2026/`: restated nine months; a bank that changed layout |
| TIM (024929) | consolidated statements filed as zeros next to real individual ones |
| Serena Geração (023426) | quarterly balance sheets 1000 times smaller than annual ones (also `itr_2025/`, `itr_2026/`) |
| Banco do Brasil (001023) | 2024 individual balance sheet left as zeros in the 2025 filing (`dfp_BPA_ind_2024.csv`) |
| Cielo (21733) | `fca_2023/` shows CIEL3; the 2024 form leaves the ticker empty after delisting |
| Petrobras (009512) | `ipe_2024/`: every disclosure delivered in 2024 (IPE index) |
