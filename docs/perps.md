# Perps · Crypto derivatives

## Goal

Run Jhonny's BTC derivatives strategy as analysis. Follow a few X analysts, keep a log of their open calls, resolve each call when its date or level arrives, and check the strategy triggers. Tell Jhonny only when something changes. No trades.

## Desired behavior

- One recap a day covering new posts from the tracked analysts, BTC's daily close against the strategy levels, calls that resolved, and whether anything in the strategy changes.
- Stay silent when nothing changed. On 2026-11-27 the bot skipped a recap that "only confirms the same range, levels, and plan".
- Answer ad hoc questions with live data, for example "is BTC at 50k?".

## How it runs today

- **Owner bot:** Perps. The exact chat name is UNVERIFIED.
- **Schedule:** the automation "Daily 1AM X analysts recap and strategy check" runs daily at about 01:15 ART. There is no Saturday run. Sunday's recap covers Friday and Saturday.
- **Flow:** an executor writes the recap and updates the call log at `/workspace/audit/open_calls.md`. The parent chat decides whether it is new enough to send.
- **Data sources:**
	- X posts from @AxelAdlerJr, @cryptosymbiiote, @jjcmoreno and @_checkonchain, read through the X tool.
	- BTC daily closes from Binance spot.
	- Funding, open interest, and the long/short account ratio from Binance USDT-M public endpoints (ad hoc, inline Python).
	- The US 10y yield. On 2026-11-29 the recap said "no new 10y print in the sources".
- **Outputs:** the recap to Jhonny and the call log. The recap language varies. The executor writes Spanish and the parent sometimes sends English ("as I usually do with Jhonny"). Jhonny's preference is UNVERIFIED.

## Rules set by Jhonny

Taken from the strategy state the bot reports. That Jhonny set each number himself is UNVERIFIED.

- Analysis only, no trades. Buys are paused, there are no perps positions, and the reserve stays intact.
- The allocation zone is 74k to 70k. BTC under 80k is a standing trigger.
- The pause line is 64k (weekly close).
- The stress trigger is the US 10y at 5.35%.
- The bot's own view, not a rule: before talking about buying, wait for a sharp drop in open interest together with clearly negative funding.

## Scripts

- `scripts/crypto_derivs.py --levels 80000,74000,70000,64000` returns spot, the last completed UTC daily closes, Binance funding, OI and 10-day OI history, the long/short ratio, Hyperliquid funding and OI, and the distance to each level. Tested live on 2026-12-03, and its daily closes matched the recaps (Nov 30 59,612.76, Dec 2 58,934.83).
- `scripts/fred_series.py DGS10` returns the 10y for the 5.35% trigger. FRED lags one business day, and Yahoo `^TNX` gives the same day.
- `scripts/snapshot_diff.py` can drop calls already reported, if the call log is kept as JSON rows.

## Known gaps and TODO

- Reading X is a tool call and can't be scripted here. Keep the LLM for judging the posts, and feed it only posts newer than the last run.
- The strategy levels exist only in prompts and memory. TODO: put them in one small file next to the call log.
- The call log is Markdown. As JSON rows it would diff with `snapshot_diff.py`.
- Venue: the recap uses Binance, while rocket and the whale wallet use Hyperliquid. Which venue a future perps position would use is UNVERIFIED.

## Rocket dependencies

| Rocket piece | Decision |
|---|---|
| `rocket crypto scan` (`workflows/crypto.py`, CoinGecko top 100, Hyperliquid funnel, COT, Cava overlay) | **Drop.** Not used by the bot. Rocket's own findings (`artifacts/futures_desk/FINDINGS.md`) show its 6-bar gate returns `NO_SETUP` almost always. |
| `providers/hyperliquid.py` (public `/info`) | **Ported** in part: `metaAndAssetCtxs` parsing is in `scripts/crypto_derivs.py`. Candles are not ported. |
| `providers/cftc.py`, `openbb_cftc.py` (Commitments of Traders) | **Drop.** No bot uses COT today. Port it only if Perps adds a COT rule. |
| `rocket options` | **Drop.** It is experimental and unused. |
