---
name: analyzing-macro-impact
description: Explains how interest rates, inflation or the dollar affected a Brazilian listed company, using the Lastro MCP server's BCB and CVM data. Plans the years to compare, fetches macro series and financial statements, drills into the accounts each channel runs through, adjusts for inflation, checks whether the evidence is enough, and separates what the data shows from interpretation. Use when the user asks how Selic, juros, inflação, IPCA, câmbio or dólar affected, hurt or helped a company, its margins, debt or profit.
---

# Analyzing macro impact on a company

The user wants to know how a macro variable reached a company's numbers. The answer must rest on Lastro data and
say plainly where the data stops.

## Rules

- State only numbers that came from a Lastro tool, or a calculation on them that you show.
- Mark interpretation that comes from general economic knowledge as such ("conhecimento geral, não vem dos dados").
- Name companies in full with their ticker: "Itaú Unibanco (ITUB4)".
- Answer in the user's language.

## Workflow

Copy this checklist and tick it as you go:

```
- [ ] 1. Read the methodology resource
- [ ] 2. Identify the company and its sector
- [ ] 3. Choose the window
- [ ] 4. Fetch macro series and statements
- [ ] 5. Drill into each channel's accounts
- [ ] 6. Adjust for inflation
- [ ] 7. Run the sufficiency check (loop back if it fails)
- [ ] 8. Present the answer with present_analysis (loop back on its warnings)
```

**1. Read the methodology.** Read the MCP resource `lastro://methodology/macro-transmission` from the `lastro`
server. It lists, by sector, the channels a macro variable runs through, the series and `aggregate` to use for each,
the CVM account codes to compare, and the data traps. Do not answer from memory of it.

**2. Company and sector.** `lastro:search_companies` gives the sector. Pick the channels for that sector from the
resource. A company can sit in two (an airline has both dollar costs and debt).

**3. Window.** Cover the years before the shock, the shock and after it: usually 5 to 7 years, and never only the shock
years. Never use 2020 alone as the base.

**4. Fetch, one call per series.**
- Statements: `lastro:get_financial_statement` with `split_by="year"`, `start` and `end` covering the whole window,
  `max_depth=3`. Add the balance sheet the same way when debt or cash matters.
- Macro: `lastro:get_macro_series` with `group_by="year"` and the `aggregate` the resource gives for each comparison,
  starting one year before the window.
- Use `lastro:compare_companies` only for ratios the statements do not give (ROE, net debt to EBITDA), and only for
  the years that matter: it takes one period per call.

**5. Drill into the channels.** For every channel you will mention, find the account that carries it. If the account
is not visible, call again with `codes` (the branch, such as `3.06.02`) or `names` (such as `perda esperada`),
which return only those accounts at full depth, before saying the data is missing. Search by name when the account
may have moved between layouts. Examples: a bank's credit loss
provision under `3.02`; interest against FX variation under `3.06.02`.

**6. Adjust for inflation.** Whenever you compare money in reais across years, run `lastro:adjust_for_inflation` on
the values you compare, even when the question is about rates or the dollar. A flat nominal line over years of
inflation is a fall in real terms, and the answer must say so. Ratios and margins need no adjustment. For totals over
a period (revenue, profit, costs, cash flow) pass `period_start` too; for balances (debt, cash) pass only the date.

**7. Sufficiency check.** Before writing, answer each question:

1. Does every channel I will state have numbers on both sides (the macro series and the company account)?
2. Does the window include years before and after the shock, with enough observations to call it a pattern?
3. Did I compare money in real terms?
4. Did I check the traps in the resource: 2020, `restated` warnings, renamed accounts, children that do not add up
   to their parent, tax credits in `3.08`, a balance sheet from a later filing?
5. For each gap I will declare, did I try a deeper `max_depth` or a wider window first?

If any answer is no, fetch what is missing and run the check again. Stop when all are yes, or when the only gaps
left are data Lastro does not have (notes to the statements, debt by currency, commodity prices, share prices).

**8. Present the answer** with `lastro:present_analysis`:

- `charts`: one to four charts with the numbers that carry the answer, usually the macro series and the accounts of
  each channel, by year. Mark `real_terms` on series adjusted for inflation; `source` is the `dataset` in
  `provenance`.
- `conclusion`: one or two paragraphs. Say the effect and its size, the channel, the interpretation (labelled as
  general knowledge where it is), and that moving together over a few years does not prove cause, naming the other
  forces acting in the same years and the traps found in step 7.
- `unknowns`: what the answer cannot tell. Use `not_fetched` honestly: it means a Lastro tool has the data.

An error says what to fix: fix it and call again. A `nominal_values` warning or an unknown marked `not_fetched`
sends you back to step 4 or 6; present again after fetching, or say in the conclusion why it is not needed.

Then give the user, in this order: the conclusion, each chart as a table, the unknowns with what would settle them,
and the sources.
