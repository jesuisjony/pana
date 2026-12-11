# Lee · Exchange listings via CoinSentry

## Goal

Catch new coin listings on exchanges early and find a strategy that profits from them. Jhonny wants listings tracked on all exchanges (2026-11-18). The CoinSentry routine still notifies only. The KRW-listing perp short runs in `lee-listings` (paper ledger, testnet by default).

## Desired behavior

- One alert per listing event (announcement, then go-live), sent within seconds. The alert says where the coin already trades: Binance spot, Binance USDT-M perp or Hyperliquid perp.
- One finished strategy playbook covering what to trade per exchange and event type, entries, exits, sizing, risk, and go-live rules.
- The KRW-listing perp short is built in `lee-listings` (see below). Mainnet stays off unless the go-live gates are met and `LISTINGS_LIVE=true`.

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
	- The `lee` repo's research archive (`research/docs/FINAL_REPORT.md`) and `/workspace/listing-study/`.
	- The earlier verdict: a fast long is infeasible, because CoinSentry lags the exchange by 16 to 99 seconds.
	- The only candidate is a short after an Upbit KRW listing. It now runs in `lee-listings` (see below), not in pana and not through whale.
	- Task LEE-1 "Final listing strategy playbook" was in progress on 2026-12-03.
- **KRW-listing perp short (`lee-listings`):** Lee's KRW-listing perp short runs as its own service in a separate local repo, `lee-listings`, not in pana. It has a paper ledger, a long-running `listings watch` daemon that detects the first KRW trade and enters on Binance without a bot turn, and a Binance USDⓈ-M futures executor that defaults to testnet and stays off for mainnet unless `LISTINGS_LIVE=true`. Go-live gates: n ≥ 20, median net ≥ 2.9%, win rate ≥ 56%, median excluding the best trade > 0, no event > 40% of profit. No whale integration.

## Rules set by Jhonny

- Track listings on all exchanges (2026-11-18).
- The CoinSentry webhook routine stays notify-only.
- The KRW-listing perp short lives in `lee-listings`, not in pana, and has no whale integration. Its Binance executor defaults to testnet. Mainnet stays off unless `LISTINGS_LIVE=true` and the go-live gates are met (n ≥ 20, median net ≥ 2.9%, win rate ≥ 56%, median excluding the best trade > 0, no event > 40% of profit).
- Sizes stay within the wallet caps of about $100 (from the playbook brief; the source of the cap is UNVERIFIED).

## Scripts

- `scripts/listing_markets.py COIN...` shows where a coin trades: Binance spot pairs (USDT, USDC, FDUSD, TRY), the Binance USDT-M perp mark, Hyperliquid perp funding and OI, and a `shortable_on` list. Tested live on 2026-12-03, and the results matched the FIGHT and MON alerts. Binance's "Invalid symbol" answer counts as absent, not as an outage.
- The same script answers Lee's open question, "which Korean listings had a Hyperliquid perp at go-live?", for current listings. Historical coverage needs the alert log and is not scripted.

## Known gaps and TODO

- The webhook Worker's code location and D1 schema are UNVERIFIED.
- The playbook (LEE-1) is not finished. Paste its decision here when Jhonny approves it.
- An exit design for listings that are not the KRW-listing perp short is still open. That short is handled in `lee-listings`, with no whale integration.
- `listing_markets.py` doesn't check whether a Binance perp is in a settling or pre-delisting state.

## Rocket dependencies

| Rocket piece | Decision |
|---|---|
| `listings/` (TypeScript, Node 22, `pg`, `zod`): alert-to-token match, watchlist refresh into a Postgres `verified_tokens` table, pair maps, chain fee ranks, Hyperliquid attach, dry-run whale swap handoff that refuses `WHALE_LIVE=true` | **Move** out of rocket into Lee's own repo or next to whale. It is not Python and doesn't fit pana's stdlib scripts. The live notifier doesn't appear to use it (UNVERIFIED). Keep its tests (`listings/test/*.test.ts`) and the `WHALE_LIVE` refusal. |
| Whale repo location | Whale lives at `github.com/jesuisjony/whale`. |
