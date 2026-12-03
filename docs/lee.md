# Lee · Exchange listings via CoinSentry

## Goal

Catch new coin listings on exchanges early and find a strategy that profits from them. Jhonny wants listings tracked on all exchanges (2026-11-18). Today Lee notifies only. Any strategy starts as paper trading.

## Desired behavior

- One alert per listing event (announcement, then go-live), sent within seconds. The alert says where the coin already trades: Binance spot, Binance USDT-M perp or Hyperliquid perp.
- One finished strategy playbook covering what to trade per exchange and event type, entries, exits, sizing, risk, and go-live rules.
- No live trade until Jhonny approves a playbook and the execution path exists.

## How it runs today

- **Owner bot:** Lee.
- **Alert routine:** "Listing alert webhook (notify only)" is event-driven. CoinSentry posts to a webhook, and an executor run does the following:
	1. Checks staleness. Alerts arrive 1 to 3 seconds after CoinSentry detects the event.
	2. Checks Binance spot pairs and the USDT-M perp for the coin.
	3. Updates `/workspace/clw-test/notifier-state.json`.
	4. Hands the text to the parent chat, which sends it to Jhonny with "No trade because we're still testing".
- **Recent alerts:** MON went live on Binance on 2026-12-02. MEME2 was announced on Upbit, RITUAL went live on Bithumb after Upbit, and FIGHT was announced on Bithumb and then went live on 2026-12-03.
- **Records:** a Worker with a D1 database stores the alerts. Lee reads them through a `/read` endpoint with a token kept in a file on the box. Never print that token.
- **Research:**
	- The `coins` research repo (`docs/FINAL_REPORT.md`) and `/workspace/listing-study/`.
	- The earlier verdict: a fast long is infeasible, because CoinSentry lags the exchange by 16 to 99 seconds.
	- The only candidate is a short after an Upbit KRW listing. Paper trade it for 4 to 8 weeks. Go live only if the median return is at least 2.9% and the win rate at least 56%, after fees and funding.
	- Task LEE-1 "Final listing strategy playbook" was in progress on 2026-12-03.
- **Execution path (Cat's answer on 2026-12-03):**
	- The `whale` wallet supports EVM, Solana, Hyperliquid (spot and perps) and BTC.
	- Its orders are market-style swaps with a slippage cap. Hyperliquid perps are its only way to short. It has no limit, stop or OCO orders, and no Binance or other CEX.
	- Dry-run is the default.
	- Cat estimates 5 to 7 days of work to paper trade on Hyperliquid, and 3 to 5 more days for Binance.

## Rules set by Jhonny

- Track listings on all exchanges (2026-11-18).
- Notify only while testing. No trades.
- Build nothing for execution until Jhonny has seen the playbook (relayed by Lee to Cat, 2026-12-03).
- Sizes stay within the wallet caps of about $100 (from the playbook brief; the source of the cap is UNVERIFIED).

## Scripts

- `scripts/listing_markets.py COIN...` shows where a coin trades: Binance spot pairs (USDT, USDC, FDUSD, TRY), the Binance USDT-M perp mark, Hyperliquid perp funding and OI, and a `shortable_on` list. Tested live on 2026-12-03, and the results matched the FIGHT and MON alerts. Binance's "Invalid symbol" answer counts as absent, not as an outage.
- The same script answers Lee's open question, "which Korean listings had a Hyperliquid perp at go-live?", for current listings. Historical coverage needs the alert log and is not scripted.

## Known gaps and TODO

- The webhook Worker's code location and D1 schema are UNVERIFIED.
- The playbook (LEE-1) is not finished. Paste its decision here when Jhonny approves it.
- An exit design is needed. Whale has no stop orders, so stops and time exits must run in a strategy loop outside whale.
- `listing_markets.py` doesn't check whether a Binance perp is in a settling or pre-delisting state.

## Rocket dependencies

| Rocket piece | Decision |
|---|---|
| `listings/` (TypeScript, Node 22, `pg`, `zod`): alert-to-token match, watchlist refresh into a Postgres `verified_tokens` table, pair maps, chain fee ranks, Hyperliquid attach, dry-run whale swap handoff that refuses `WHALE_LIVE=true` | **Move** out of rocket into Lee's own repo or next to whale. It is not Python and doesn't fit pana's stdlib scripts. The live notifier doesn't appear to use it (UNVERIFIED). Keep its tests (`listings/test/*.test.ts`) and the `WHALE_LIVE` refusal. |
| Whale link in rocket's README (`github.com/jhonnyisaacc/whale`) | Outdated. Cat says whale now lives at `github.com/jesuisjony/whale`. |
