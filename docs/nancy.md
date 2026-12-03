# Nancy · Politicians' stock trades

## Goal

Spot stock trades by US politicians that matter to Jhonny. That means Nancy Pelosi, Donald Trump and his administration, and any member of Congress who trades a name Jhonny holds or watches. Pass the rare strong signal to Phillip for timing.

## Desired behavior

- Run one scan each weekday. Report only new filings that are real equity purchases. Rule out bonds, funds, notes and options.
- Stay silent on quiet days. Most days are quiet.
- Hand at most 2 names per week to Phillip, and only elite ones. Jhonny's cash ("dry powder") is limited.
- Treat a disclosure as delayed context, never as a buy order.

## How it runs today

- **Owner bot:** Nancy.
- **Schedule:** the routine "Daily Congress disclosures" runs weekdays around 9:00 America/Buenos_Aires. The server fires it at 8:45, and it can run 15 minutes early or late.
- **Steps:**
	1. Load the research env file without printing values. It includes `FMP_API_KEY`.
	2. Unset `ROCKET_PORTFOLIO_STATE`, `ROCKET_WATCH_STATE`, `NAVE_PORTFOLIO_STATE_FILE` and `NAVE_QUANT_WATCH_STATE_FILE` for this invocation only. This stops rocket's missing-file warnings. Don't edit the shared env file.
	3. Run `rocket disclosures` from the rocket checkout at `/workspace/rocket-src`. The defaults are Pelosi and Trump.
	4. Pull FMP `house-latest` and `senate-latest` (page 0, limit 25, free plan) and diff them against yesterday's pull.
	5. Open the filing PDF before counting anything as a stock buy.
	6. Save state to `/workspace/congress-scan-YYYY-MM-DD/`.
	7. Message Jhonny only if something qualifies. Message Phillip only for a quota-eligible name.
- **Data sources:**
	- House Clerk periodic transaction reports (official PDFs).
	- OGE filings for the executive branch, including Trump's 278-T reports (official).
	- The Open Cabinet structured export of OGE data (secondary, free).
	- FMP `house-latest` and `senate-latest` (secondary). Page 1 and larger limits return HTTP 402 on the free plan.
- **Outputs:** a short digest to Jhonny when something qualifies, a rare handoff to Phillip, and the daily state folder.
- **Expected noise:** `ACTION_REQUIRED` caused only by `OC_STALE` (Open Cabinet lagging OGE) is normal and does not block the scan. When Open Cabinet lags, the bot reads the PDF by hand, as it did for the 278-T on 2026-11-19.

## Rules set by Jhonny

- Jhonny won't pay for FMP data (2026-11-18). Use the free endpoints only.
- Handoffs to Phillip are rare and elite. The weekly quota is 2.
- Delayed disclosures are context, not orders. Ask Jhonny before passing anything to Porto. On 2026-11-19 he asked whether Trump's Netflix buy meant reviewing the allocation, and the bot recommended against it.
- UNVERIFIED as Jhonny's own rules (they appear in the bot's description of its method): exclude war-linked companies, and treat equity buys of $500k or more as the bar for "big".

## Scripts

- `scripts/snapshot_diff.py` replaces the hand diff of FMP latest rows against yesterday. Pipe the FMP JSON in and key on the fields that identify a filing row. The exact FMP field names are UNVERIFIED because no key was available here. One possible key is `--key firstName,lastName,symbol,transactionDate,amount`.
- No disclosure fetcher was ported. See "Rocket dependencies".

## Known gaps and TODO

- Senate coverage is only FMP `senate-latest` (25 rows). The official Senate search (efdsearch) is not used.
- Rocket's overlap check against Jhonny's holdings and watchlist is switched off (step 2). How Nancy knows which names Jhonny holds is UNVERIFIED. TODO: read the shared levels file from [traditional-portfolio.md](traditional-portfolio.md).
- The weekly quota is tracked in the prompt and the state folder, not in code.
- The 2025 House source returned an entitlement error once (2026-11-30). The 2026 and 2024 sources were fine.

## Rocket dependencies

| Rocket piece | Decision |
|---|---|
| `rocket disclosures` (`workflows/disclosures.py`, `providers/disclosures.py`, `providers/open_cabinet.py`, `providers/fmp.py`) | **Keep for now.** This is the one daily production use of rocket. Port it last, as a small stdlib fetcher for the House Clerk index, the OGE index and the Open Cabinet export, plus `snapshot_diff.py`. |
| Rocket lessons "official vs secondary stays labeled" and "`NO_NEW_RECORDS` is healthy, provider down is not" | **Keep** as rules in any port. |
| `candidates.py` portfolio and watch overlap | **Drop.** It is unused (disabled by env unset). Read pana's levels file instead. |
