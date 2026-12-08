# How macro variables reach a company's numbers

Read this before answering how interest rates, inflation or the dollar affected a Brazilian listed company.

The channels below are general economic knowledge. They say **where to look**, not what happened: confirm every
channel with the company's own numbers before you state it, and say when a channel could not be checked.

## Which macro series to fetch

| Question about | Series | group_by / aggregate | Compare with |
|---|---|---|---|
| Interest rates | `selic_target` | year / last | Balance sheet dates; the rate in force at year-end |
| Inflation in a year | `ipca_12_months` | year / last (December = the year's IPCA) | Income statement of that year |
| Dollar, effect on debt | `usd_brl` | year / last | Financial result: FX gain or loss on debt is marked at the balance sheet date |
| Dollar, effect on revenue or costs | `usd_brl` | year / mean | Revenue and cost of goods sold, earned through the year |
| Demand | `ibc_br`, `unemployment` | year / mean | Revenue volume, in real terms |

Fetch the macro series for the same years as the statements, plus the year before the first one, so the first year
has a starting level.

## Statement accounts (CVM standard codes)

Non-financial companies, income statement:
- `3.01` revenue, `3.02` cost of goods sold, `3.03` gross profit
- `3.04` operating expenses, `3.05` EBIT (result before the financial result and taxes)
- `3.06` financial result: `3.06.01` financial income, `3.06.02` financial expenses. Below `3.06.02`, at
  `max_depth` 4 or 5, many companies split interest, FX variation and derivatives
- `3.07` result before taxes, `3.08` income tax, `3.11` net income

Non-financial companies, balance sheet:
- `2.01.04` loans and financing, current; `2.02.01` loans and financing, non-current
- `1.01.01` cash; `1.01.02` short-term investments

Banks, income statement:
- `3.01` revenue from financial intermediation, `3.02` expenses of financial intermediation
- The expected credit loss (provision for bad loans) moves between layouts: Itaú Unibanco (ITUB4) files it under
  `3.04.05` up to 2021 and under `3.02.02` from 2022. Find it by name (`Perda Esperada`, `Provisão para Créditos`)
  at `max_depth` 3 in every year, and join the rows
- `compare_companies` gives banks only ROE and earnings growth

Codes below the standard levels are chosen by each company. Find accounts by name, not by code, and check the name in
every year. `get_financial_statement` takes `codes` (a branch at full depth, such as `3.06`) and `names` (words in
any order, such as `perda esperada`) to return only those accounts.

## Channels by sector

### Banks
- Higher Selic raises the yield on loans and on securities, and raises the cost of funding. The net effect shows in
  the gap between `3.01` and `3.02`, and in expenses as a share of revenue.
- Higher rates and inflation squeeze borrowers: look at the credit loss provision under `3.02` in the years after the
  rise, not only in the same year.
- Deposits that pay no interest earn more when rates rise.

### Retail and consumer durables
- Debt: financial expenses (`3.06.02`) against gross debt (`2.01.04` + `2.02.01`). Compare financial expenses with
  EBIT (`3.05`): when they exceed it, the result before taxes turns negative.
- Selling in instalments and discounting card receivables shows up as financial expense.
- Leases add financial expense under IFRS 16.
- Demand: credit to consumers gets dearer. Check revenue in real terms, not nominal.

### Exporters and commodity producers (pulp, iron ore, oil, meat, sugar)
- Revenue is priced in dollars: a weaker real raises revenue in reais. Compare revenue with the average dollar.
- Debt is often in dollars: a weaker real creates an FX loss in the financial result. Compare `3.06` with the
  year-end dollar and its change over the year.
- The two effects go in opposite directions and land in different lines. The commodity price in dollars is a
  confounder that Lastro does not have.

### Airlines and companies with dollar costs
- Fuel, leases and aircraft are priced in dollars while revenue is in reais: a weaker real raises costs and debt.
- Separate FX variation from interest under `3.06.02` with `max_depth` 4 or 5 before blaming the Selic.

### Consumer staples and manufacturers
- Inflation in inputs (grain, aluminium, packaging, energy, many priced in dollars) reaches cost of goods sold
  (`3.02`) before prices can be raised. Compare revenue growth with cost growth and track gross margin.

### Regulated utilities (energy, sanitation, toll roads)
- Tariffs and contracts are often adjusted by IPCA or IGP-M, so revenue follows inflation with a lag.
- Inflation-indexed debt raises financial expenses when inflation rises.

## Nominal or real

Compare money across years in real terms whenever inflation in the window is material, whatever the question asks
about. Use `adjust_for_inflation` on the values you compare. A revenue that is "flat" in reais over years of 5%
inflation is a fall in real terms. Margins and ratios need no adjustment.

A total over a period (revenue, profit, costs, cash flow) and an amount at a date (debt, cash, equity) are adjusted
differently: for the first kind only, give the period's first day as well as its last.

## Window

Cover the years before the shock, the shock, and after it. A shock year compared only with itself shows nothing. Two
or three observations of a pattern are an anecdote: widen the window before claiming the pattern holds.

## Data traps

- **2020** was a pandemic year for every company: do not use it alone as a base.
- **`restated` warnings:** the values are the latest view. Say so; use `view="as_reported"` if the change matters.
- **Renamed accounts** show as two rows with the same code. Join them by hand and say you did.
- **Breakdowns that do not add up**: a `partial_data` warning names accounts whose breakdown the company left
  blank (its parts are unknown, not zero) or filed inconsistently. Use the parent and mention it.
- **Income tax credits** (a positive `3.08`) can turn a pre-tax loss into a profit. Say so before reading net income.
- **The latest balance sheet** may come from a later quarterly filing (ITR); `provenance` says which.
- **Notes to the financial statements** (debt by currency, hedges, segment data) are not in Lastro. Name what they
  would answer instead of guessing.

## Causality

Two series moving together over a few years do not prove that one caused the other. State the channel, show the
numbers on both sides, name the other forces acting in the same years, and say how sure the evidence lets you be.
