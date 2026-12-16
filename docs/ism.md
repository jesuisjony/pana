# ISM · ISM stock filter

## Goal

Each month, use the ISM PMI reports to find US stocks in expanding industries. Give each one entry levels, and hand the list to Phillip for timing and to Porto for inclusion and sizing. Jhonny decides. This is research only.

## Desired behavior

- Run after the Manufacturing PMI (first US business day, 10:00 New York time). Rerun after the Services PMI (third business day).
- For each mapped company, apply the fundamentals gate and then the technical levels. Classify each name as `BUY_CANDIDATE`, `WATCH`, `NEEDS_REVIEW` or `NOT_INTERESTING`.
- Send one message with the levels to Phillip and Porto. Report their classifications (include, watch or discard) back to Jhonny in one summary.
- Stay quiet between releases. Phillip's daily close check tracks the names.

## How it runs today

- **Owner bot:** ISM · ISM stock filter. Each month is a tracked task, for example "November 2026 Manufacturing PMI rocket run".
- **Schedule:** monthly, triggered by the release. The trigger mechanism (cron or manual) is UNVERIFIED.
- **Where it runs:** it changes. On 2026-12-02 the VPS was unreachable and both Macs were offline, so the bot ran rocket `main` on the shared box. Output went to `/workspace/ism-2026-12-02/`.
- **Steps on 2026-12-02:**
	1. Ran `rocket ism`. The November Manufacturing PMI was 55.4.
	2. With no `FMP_API_KEY`, fundamentals came from SEC EDGAR only. The run status was `PARTIAL / ACTION_REQUIRED`, because F and DOW lacked company research.
	3. Pulled about 3 months of Yahoo highs inline to add context.
	4. Sent six `WATCH` names (TXN, CAT, NUE, GOOGL, JPM, PEP) to Phillip. On 2026-12-03 Jhonny asked for the names to go to Porto as well, and both bots classified them.
- **Data sources:** ISM reports via the PR Newswire archive, with ismworld.org as fallback. Rocket also uses `config/industry_exposure.json` (the industry-to-ticker map), SEC EDGAR, and Yahoo daily bars.
- **Outputs:** the levels message to Phillip and Porto, the summary to Jhonny, and the tracked task body.

## Rules set by Jhonny

- Research only, never an automatic buy. A name becomes a buy alert only after Jhonny says yes (enforced by Phillip).
- Entry needs a completed daily close at or below the buy-close line.
- Jhonny won't pay for FMP (2026-11-18). EDGAR alone is not a "two-provider reconfirmation", so say so on any alert.
- Banks, semis and cyclicals need Cava's macro OK first. Whether Jhonny set this or it is the bots' convention is UNVERIFIED.

## Scripts

- `scripts/ism_run.py` runs the whole filter: reports, mapping, TTM fundamentals, gate, levels, classes. It is the pana replacement for `rocket ism`. The steps and classes are in its `--help`.
- `scripts/ism_report.py` fetches and parses the Manufacturing and Services releases. It tries the PR Newswire archive first and the ismworld.org roundup second, as rocket does. Each report shows `pmi_source`, `source` (`publisher` or `official`) and `found_by`.
- `scripts/edgar_eps.py TICKER... [--price TICKER=P] [--as-of DATE]` returns annual EPS rows plus rocket's TTM EPS, TTM YoY growth and P/E TTM. For PEP on 2026-12-01 the FY2025 change is -13.7% and the TTM change is +51.1%. The gate uses the TTM figure.
- `scripts/ism_levels.py TICKER... [--as-of DATE]` computes the support band, buy-close line and invalidation. `ism_run.py` calls the same function.
- `scripts/yahoo_closes.py TICKER --range 3mo --bars 65` replaces the inline 1-month and 3-month high pull.
- `scripts/zones.py --mode close` with `buy_close` and `stop` (use the invalidation) runs Phillip's 17:58 ISM close check.

`config/industry_exposure.json` maps each ISM industry to reviewed issuers. It is a copy of rocket's file (reviewed 2026-09-08), not a list of holdings.

### Parity with the 2026-12-02 rocket run

`ism_run.py` was run offline with `--as-of 2026-12-01` on these inputs:

- The recorded Manufacturing (November, 55.4) and Services (October, 54.5) releases.
- The Dec 2 EDGAR cache.
- Yahoo bars recorded 2026-12-03.
- The Dec 2 intraday prices.

It matched rocket on every output:

- Classes: TXN, CAT, NUE, PEP, GOOGL and JPM are `WATCH`, F and DOW are `NEEDS_REVIEW`, UPS and WMT are `NOT_INTERESTING`, and VLO and WY are `SHORT_INPUT`.
- TTM EPS, TTM growth and P/E TTM match exactly for all 10 researched names.
- The zone, buy-close, invalidation and close of the six `WATCH` names match to the cent.
- The 22 unmapped industries match.
- The status is `ACTION_REQUIRED`, and the operational status is `PARTIAL`.

`scripts/tests` reruns this check on slim fixtures in `scripts/tests/fixtures/ism/`.

A live run on 2026-12-03 picked up the November Services release (55.8). It returned the same six `WATCH` names with levels as of the Dec 2 close.

## What the ISM bot would change

The bot has not switched. It still runs `rocket ism`. Follow these steps to switch:

1. Run from the pana repo root on the shared box. No install is needed. The run needs Python 3.9+ and network access to PR Newswire, ismworld.org, SEC and Yahoo.
2. Set `SEC_USER_AGENT` in the env. The old `ROCKET_SEC_USER_AGENT` also works. Never commit its value.
3. Replace `rocket ism --json` with this command:

	```bash
	python3 scripts/ism_run.py > ism.json
	```

4. Read `status`, `handoff`, `candidates[].levels`, `missing_research`, `unmapped_industries` and `upstream_failures` from `ism.json`.
5. Treat exit 2 as "a source failed", not "nothing new". The JSON is still printed.
6. To replay a past session, add `--as-of YYYY-MM-DD`. To replay from saved files, add the offline flags (`--manufacturing-html`, `--services-html`, `--companyfacts-dir`, `--charts-dir`, `--prices`).
7. Send the `WATCH` and `BUY_CANDIDATE` levels to Phillip and Porto as today. Phillip's close check runs `zones.py` with `buy_close` and `invalidation`.
8. Once Phillip and Porto read the shared levels file, run `python3 scripts/levels.py merge-ism ism.json` after each run instead. It is the only way ISM writes that file. See [Shared levels file](traditional-portfolio.md#shared-levels-file).

Differences from `rocket ism`:

- No FMP key is read and no FMP call is made. Sources are SEC EDGAR and Yahoo only. Rocket could compare EPS across two providers. Pana cannot, so an alert is not a "two-provider reconfirmation".
- No `ROCKET_*` or `NAVE_*` state, portfolio or watch files are read or written. Rocket's `research_candidates` state and run store are not kept. Save `ism.json` yourself if you need history.
- No news check and no `rocket shorts`. `SHORT_INPUT` rows are listed for a separate review only.
- The output is one flat JSON object. Rocket's `schema_version`, `run_id` and `evidence` envelope are gone.
- P/E uses Yahoo's latest price. With `--as-of` and no `--prices`, it uses that session's close (`price_basis` says which).

Jhonny waived the side-by-side on 2026-12-03 (deprecation step 4). If both scripts run on the same Manufacturing or Services release, compare classes and levels.

## Known gaps and TODO

- Rocket's news check (`meaningful_new_information`) is not ported. A name with material news is not held back for review.
- The run location is unstable (VPS, Macs or the box).
- F and DOW were `NEEDS_REVIEW` on 2026-12-02 because their TTM EPS is negative, so there is no P/E. They stay `NEEDS_REVIEW` in pana for the same reason.
- `config/industry_exposure.json` maps 12 of the industries. On 2026-12-02, 22 ranked industries had no mapping.

## Rocket dependencies

| Rocket piece | Decision |
|---|---|
| `candidates.py` ISM support band, `providers/equity_history.py` | **Ported** to `scripts/ism_levels.py`. Verified against real output. |
| `providers/ism.py`, `workflows/ism.py` (report fetch, parse, classes) | **Ported** to `scripts/ism_report.py` and `scripts/ism_run.py`. Matches the 2026-12-02 run. |
| `providers/edgar.py` (TTM EPS, P/E from Yahoo price) | **Ported** to `scripts/edgar_eps.py`. Matches the 2026-12-02 run for all 10 names. |
| `config/industry_exposure.json` | **Copied** to pana `config/`. |
| `providers/fmp.py`, `providers/massive.py`, `providers/news.py` | **Drop.** FMP and Massive are paid sources Jhonny won't use. News is not ported. |
| `rocket shorts` (needs a prior ISM or disclosures run) | **Drop.** No bot was seen using it. ISM reported "no shorts". |
