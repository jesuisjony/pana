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

- `scripts/ism_levels.py TICKER... [--as-of DATE]` ports rocket's support-band math. It reproduced all six 2026-12-01 levels to the cent (zone, buy-close and invalidation for PEP, JPM, NUE, TXN, CAT and GOOGL). The formula is in its `--help`.
- `scripts/edgar_eps.py` returns annual diluted EPS and YoY growth from EDGAR. It is not rocket's TTM EPS. For PEP, the FY2025 annual change is -13.7%, while rocket's TTM-based run reported about +51%. Don't use it as a drop-in for rocket's gate.
- `scripts/yahoo_closes.py TICKER --range 3mo --bars 65` replaces the inline 1-month and 3-month high pull.
- `scripts/zones.py --mode close` with `buy_close` and `stop` (use the invalidation) runs Phillip's 17:58 ISM close check.

## Known gaps and TODO

- ISM headline and industry parsing is not ported. It stays in rocket (`providers/ism.py`). Rocket's lessons apply to any port. Keep Manufacturing and Services separate. The headline PMI is not the industry ranking. Never use `NMFBAI` (Services Business Activity) as the Services composite.
- The fundamentals gate (EPS growth at least 0 and P/E TTM above 0 and at most 40) needs TTM EPS. Without FMP, only rocket's EDGAR quarterly derivation does this today.
- `config/industry_exposure.json` maps industries to tickers and was reviewed 2026-09-08. TODO: move it to pana or to ISM's own repo before rocket goes away.
- The run location is unstable (VPS, Macs or the box).
- F and DOW were `NEEDS_REVIEW` with no company research on 2026-12-02.

## Rocket dependencies

| Rocket piece | Decision |
|---|---|
| `candidates.py` ISM support band, `providers/equity_history.py` | **Ported** to `scripts/ism_levels.py`. Verified against real output. |
| `providers/ism.py`, `workflows/ism.py` (report fetch and parse) | **Keep** until ported. Port next, with the rocket ISM HTML fixtures as tests. |
| `providers/edgar.py`, `providers/fundamentals.py` (TTM EPS, P/E) | **Keep** until ported. `edgar_eps.py` covers annual EPS only. |
| `config/industry_exposure.json` | **Move** to pana or the ISM bot. It is data, not code. |
| `providers/fmp.py`, `providers/massive.py` | **Drop.** These are paid sources Jhonny won't use. |
| `rocket shorts` (needs a prior ISM or disclosures run) | **Drop.** No bot was seen using it. ISM reported "no shorts". |
