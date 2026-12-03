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

- `scripts/disclosures.py` is the pana port of `rocket disclosures`. It reads the official House Clerk index for Pelosi (this year and the two before), the official OGE index for Trump, the Open Cabinet export, and FMP `house-latest` and `senate-latest` (page 0, limit 25) when `FMP_API_KEY` is set. It prints one JSON object with:
	- `research_result`: `NEW_RECORDS`, `NO_NEW_RECORDS`, or `PROVIDER_FAILURE`.
	- `provider_status`: each source is labeled official or secondary.
	- `house.new`, `oge.new`, and `open_cabinet.new_documents`. Each new 278-T document lists its `common_stock_purchases`.
	- `open_cabinet.coverage`: `COVERED`, `OC_STALE` or `MISSING_STRUCTURED_ROWS`, with `exported_at`.
	- `fmp_latest.new`: each row has `is_stock`.
- New vs seen goes through `snapshot_diff.diff` on a small state file (`--seen`). A source that failed leaves its part of the state untouched.
- Bonds, notes, funds, ETFs, preferreds and Treasuries are never counted as `common_stock`. Open Cabinet rows count as stock only when they are tier T1 and checked, as in rocket. Rows that are common stock but name-unconfirmed are `common_stock_needs_review`. FMP rows count as stock only for `assetType` `Stock` with a symbol.
- `scripts/snapshot_diff.py` still works on its own for a separate FMP pull. The field names are verified from Nancy's saved files: `--key link,symbol,assetDescription,transactionDate,type,owner,amount --rearm`.

### Parity with rocket (2026-12-03)

- Live run: 15 House filings, 24 OGE filings, 32,479 Open Cabinet rows with 8,318 eligible common stock rows, `exported_at` 2026-11-30T20:51:43Z, and coverage `COVERED`. These are the same numbers as the fresh `rocket disclosures` recording from earlier that day. A second run with the saved state gave `NO_NEW_RECORDS` and exit 0.
- Rocket's own providers and the port were run on the same recorded responses in four cases:
	- as recorded
	- export more than 14 days old
	- one 278-T missing from the export
	- export older than the 278-T posting
- In every case the following were equal: the House and OGE URLs, OGE posted dates, `exported_at`, coverage status, uncovered filings, lag days, row counts and the eligible record IDs. The harness is outside git at `/workspace/claude-code/pana-parity/disclosures/parity.py`.

## What the Nancy bot would change

Nancy still runs `rocket disclosures`. Nothing below has been switched. Run both for two weeks first (rocket deprecation step 5).

1. Load the research env file without printing values, as today. Only `FMP_API_KEY` matters, and it is optional. Without it, the official sources and Open Cabinet still run, and `fmp_latest` shows `UNAVAILABLE` / `NotConfigured` / optional. Don't add paid FMP endpoints.
2. Drop the unset step. The port reads no `ROCKET_*` or `NAVE_*` variables and has no portfolio or watch check.
3. Replace the rocket call. From the pana repo root:

	```bash
	python3 scripts/disclosures.py --seen ~/.pana/disclosures-seen.json \
	  > /workspace/congress-scan-YYYY-MM-DD/disclosures.json
	```

	The House Clerk, OGE and Open Cabinet need no key. Keep the `--seen` file at one fixed path across days, not in the dated folder. `--person "Nancy Pelosi"` or `--person "Donald Trump"` limits the scan to one person. `--dry-run` reports without saving the state.
4. Seed the state once. The first run on an empty state lists every current filing and 278-T document as new (about 1 MB). Keep that output as the baseline. Later runs are about 10 KB.
5. Drop the separate FMP pull, because `fmp_latest.new` already holds the rows not seen yesterday. If the pull stays a separate step, pipe it through `snapshot_diff.py` with the key above.
6. Read the result:
	- Exit `2` or `PROVIDER_FAILURE` means the House or OGE source failed. That is not "nothing new".
	- `NO_NEW_RECORDS` with exit `0` is a healthy quiet day.
	- `open_cabinet.coverage.status` `OC_STALE` (`needs_pdf_read: true`) is expected and does not fail the run. Read the 278-T PDF in `uncovered_filings` by hand.
	- Still open the PDF before counting anything as a stock buy. A disclosure is context, not an order.
7. Side-by-side check: each day, the new House and OGE PDFs in rocket's `records` should equal `house.new` and `oge.new`.

## Known gaps and TODO

- Senate coverage is only FMP `senate-latest` (25 rows). The official Senate search (efdsearch) is not used.
- Rocket's overlap check against Jhonny's holdings and watchlist is switched off (step 2). How Nancy knows which names Jhonny holds is UNVERIFIED. TODO: read the shared levels file from [traditional-portfolio.md](traditional-portfolio.md).
- The weekly quota is tracked in the prompt and the state folder, not in code.
- The 2025 House source returned an entitlement error once (2026-11-30). The 2026 and 2024 sources were fine.
- The port leaves out three rocket pieces:
	- Rocket's FMP Pelosi history (`house-trades-by-name`). It returns `Entitlement` on Jhonny's plan.
	- Rocket's historical opportunity scoring.
	- Rocket's exact SEC-name lookup for Open Cabinet rows with no type and no ticker. On 2026-12-03 no row needed it. Such rows come out as `unresolved` and need the PDF.

## Rocket dependencies

| Rocket piece | Decision |
|---|---|
| `rocket disclosures` (`workflows/disclosures.py`, `providers/disclosures.py`, `providers/open_cabinet.py`, `providers/fmp.py`) | **Ported, not switched.** `scripts/disclosures.py` matches rocket on the 2026-12-03 inputs. Nancy keeps `rocket disclosures` until the two-week side-by-side passes. |
| Rocket lessons "official vs secondary stays labeled" and "`NO_NEW_RECORDS` is healthy, provider down is not" | **Keep** as rules in any port. |
| `candidates.py` portfolio and watch overlap | **Drop.** It is unused (disabled by env unset). Read pana's levels file instead. |
