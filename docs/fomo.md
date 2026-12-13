# Fomo · Memecoin copy trading

## Goal

Copy memecoin trades of selected traders on fomo.family, on Solana and Base, with execution through [Whale](https://github.com/jesuisjony/whale). Today it shadow-records trades only. Nothing is forwarded to execution.

## Desired behavior

- Record every trade of the followed traders as a "shadow" row, with the token correctly identified, including cross-chain trades.
- Forward a trade to execution only after Jhonny turns forwarding on, with the emergency brake and the per-trade caps in place.
- Execute through Whale, called through its MCP server or client. Run in paper mode first. Run a real-money test only when Jhonny says so for that test.
- Deploy changes only with Jhonny's direct approval. Every deploy needs a rollback path and tests.

## How it runs today

State as of 2026-11-18, the newest message in the source tail. Anything after that is UNVERIFIED.

2026-12-13: fomo is its own repo, [jesuisjony/fomo](https://github.com/jesuisjony/fomo), and the execution path is Whale, not Paybox. The fomo README describes `intent.py`, which maps `shadow_trades` rows into Whale MCP `swap` commands with `mode: "paper"` by default. Whether a routine runs it today is UNVERIFIED.

- **Owner bot:** Fomo. The exact chat name is UNVERIFIED. dr eggbot coordinates changes with it.
- **Runtime:** a Cloudflare Worker named `fomo`, version `v10s7`, deployed 2026-11-18 12:11 ART. It is event-driven and has no schedule.
- **Data flow:** Helius webhooks deliver trades to the Worker, which writes rows to the `shadow_trades` table in a D1 database. For cross-chain trades it looks up the token with Relay. Relay's v2 API was sunset on 2026-11-23 21:00 ART. After that, the Worker uses its destination-chain check.
- **Worker settings:** `FORWARD_ENABLED=false`, `EMERGENCY_BRAKE=true`, `PRUNE_ENABLED=false`.
- **Secret names on the Worker** (values never in pana): `CONFIG_ENC_KEY`, `FB_HELIUS_AUTH_HEADER`, `FB_ROUTINE_WEBHOOK_KEY`, `FB_ROUTINE_WEBHOOK_URL`, `RELAY_API_KEY`. The misspelled `RELAY_APY_KEY` was deleted on 2026-11-18.
- **Data at the time:** `shadow_trades` had 48 rows and 0 Relay rows.
- **Code:** `worker.js` and `build_deploy.py` on the box, with dated `.bak` backups and a `rollback-to-<version>.js` script. The `test_v10s` suite includes a test that checks a dummy key never appears in rows or logs. The source now lives in [jesuisjony/fomo](https://github.com/jesuisjony/fomo). Whether the deployed Worker matches it is UNVERIFIED.
- **Execution:** strategies call [Whale](https://github.com/jesuisjony/whale) through its MCP server or client. Whale's `swap` is a dry run by default and takes `mode: "paper"` for a simulated fill. Paper mode comes first, and a real-money test runs only when Jhonny says so for that test. With forwarding off, no copy trade should run.

## Rules set by Jhonny

- Deploy to production only with Jhonny's explicit yes in chat (2026-11-18, "Yes, deploy the v3 note change").
- Never rotate `CONFIG_ENC_KEY`. Deploy with `keep_bindings` and without `--create-enc-key`.
- Keep forwarding off, the brake on and pruning off unless Jhonny says otherwise.
- Jhonny cancelled the planned migration to a new `fomo-db` on 2026-11-18. The Worker stays on its current D1 database.
- Coding work goes through the Claude Code CLI with `/pstack:poteto-mode` (Jhonny's rule for all bots since 2026-11-11). On 2026-11-18 he said he chooses Claude Code or Cursor per bot.

## Scripts

None in pana. The Worker is its own codebase. A read-only D1 summary (rows per day, trader and chain) would help, but it needs a Cloudflare API token and the D1 schema. It is not built because it couldn't be tested here.

## Known gaps and TODO

- The source tail ends on 2026-11-18. Current version, row counts, and whether forwarding was ever turned on are all UNVERIFIED.
- The followed traders, the Base coverage, and how fomo hands trades to Whale are undocumented. TODO: the owner bot fills these in.
- There is no written go-live bar (minimum sample, slippage and delay assumptions). Rocket research found that delayed follower replay was not profitable (see below).

## Rocket dependencies

| Rocket piece | Decision |
|---|---|
| `rocket memecoin`, `memecoin radar` (`workflows/memecoin.py`, `memecoin_radar.py`, `capture/spool.py`) | **Drop** from runtime. Status is `NO_EDGE_VALIDATED`, and fomo.family is login-walled for it. The Worker doesn't use it. |
| Research findings (`artifacts/memecoin_radar/FINDINGS.md`) | **Keep** as a lesson. In the frozen fixtures, a 5 to 30 second delayed copy came after the leader's exit, and follower replay was not a profitable copy. Read this before turning forwarding on. |
| Memecoin capture data in the Hugging Face dataset `jhonnyisaacc/rocket` (about 1 GB) | **Keep** the dataset. It is public and outside git. See [rocket-deprecation.md](rocket-deprecation.md). |
