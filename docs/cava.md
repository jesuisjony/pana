# Cava · Macro fact-check

## Goal

Give Jhonny a daily, fact-checked read of José Luis Cava's YouTube videos. Cava is a Spanish market commentator who frames markets as a "short clock" and a "long clock". The bot says what he claimed, what holds up against real data, and what doesn't. It also feeds plain macro facts to the stock bots.

## Desired behavior

- One brief per new video, in Spanish (Argentine). The brief has the clock call, what he said, what checks out, what doesn't, and the market tape.
- Keep a scorecard of his dated predictions and resolve each one when its date or level arrives.
- Send macro facts to Porto · Traditional and Phillip only when a number crosses one of their rules, for example the 10y above 5%. Send facts only and let each bot apply its own rules.
- Stay silent when there is no new video and nothing on the scorecard resolved.
- Answer ad hoc macro questions, for example "is 2027 expected to be bearish?", with sourced numbers.

## How it runs today

- **Owner bot:** Cava · Macro fact-check.
- **Schedule:** the automation "Jose Luis Cava daily brief" ran and finished at about 10:34 ART on 2026-12-03. Cava uploads between about 07:50 and 10:30 ART. The exact cron is UNVERIFIED.
- **Flow:** a background executor writes `/workspace/cava/YYYY-MM-DD-brief.md` and `/workspace/cava/YYYY-MM-DD-tape.md`. The parent chat reads the brief, rewrites it lightly without changing numbers, and sends it to Jhonny. Lasting facts go to the `cava-daily-brief` workstream memory.
- **Data sources:**
	- The video itself. How the transcript is fetched today is UNVERIFIED. Rocket's `cava` workflow used the YouTube RSS feed plus Supadata (`SUPADATA_API_KEY`). `scripts/cava_feed.py` now does the same fetch without rocket.
	- The market tape: S&P 500, Nasdaq, Dow, futures, VIX, 10y and 2y yields, DXY, WTI and Brent, gold, BTC, jobless claims, and Jhonny's watchlist closes.
	- FedWatch odds for the next meetings. These come from web search, because there is no free API.
	- Web search for context, for example Reuters and Investing.com bank targets.
- **Outputs:** the Spanish brief to Jhonny, scorecard updates (numbered rows such as 73 to 93), and short "facts only" messages to Porto · Traditional. The scorecard's storage location is UNVERIFIED.
- Cava is also a member of the Markets group chat with Phillip, Porto, Nancy, ISM and Perps.

## Rules set by Jhonny

- Write in Spanish for Jhonny. Keep every number when summarizing the executor's brief.
- Messages to other bots carry facts only, for example "Dato macro (solo hechos, usá tus propias reglas)".
- Cava's macro read sets Porto's pace (risk-off, neutral or risk-on). The thresholds live in [traditional-portfolio.md](traditional-portfolio.md), not here.
- Don't message Phillip or Porto when nothing crosses a rule. The executor states this explicitly ("No message to Phillip or Porto is needed today").

## Scripts

- `scripts/cava_feed.py list --since <last seen published>` lists new videos from the channel's YouTube RSS feed, newest first, with id, title, published, url and source. `NO_NEW_VIDEOS` with exit 0 means RSS answered and nothing is newer. Exit 2 with `UPSTREAM_UNAVAILABLE` means no source answered, so the run can't conclude that there's no video. When RSS fails and `SUPADATA_API_KEY` is set, it falls back to Supadata metadata. That path rejects the whole set if any video id, channel id or publication time doesn't match, and it drops live streams. Tested live on 2026-12-03: 15 videos, newest `EupAFEXwvNs` published 10:53 UTC.
- `scripts/cava_feed.py transcript VIDEO_ID --lang es` returns `{video_id, language, source, text, retrieved_at}` from Supadata. It polls an async job up to 4 times, 2 s apart, as rocket did. A missing key, a failed job or an empty transcript gives `TRANSCRIPT_UNAVAILABLE` with exit 2, never empty text. The key is read from the environment only and is never printed. It hasn't been run against Supadata live. The tests replay recorded-shape responses.
- `scripts/yahoo_closes.py ^GSPC ^IXIC ^DJI ES=F ^VIX ^TNX DX-Y.NYB GC=F CL=F BZ=F` returns the whole equity, rates, dollar and commodity tape in one call. Tested live on 2026-12-03, and the values matched the brief.
- `scripts/fred_series.py DGS10 DGS2 EFFR WALCL WDTGAL RRPONTSYD` returns official yields and liquidity, which rocket's `macro` workflow covered. Tested live on 2026-12-03, and the 10y matched (5.06%, +13 bp). FRED drops browser-like User-Agents, so the scripts send a plain one.
- `scripts/crypto_derivs.py` returns BTC spot and daily closes.
- `scripts/fomc_day.py` returns the next FOMC decision date. Use it for "event day" flags.

## Known gaps and TODO

- Whether the bot already fetches transcripts through Supadata, and where the scorecard file lives, are UNVERIFIED. Write both here once confirmed.
- FedWatch odds and jobless claims still come from web search. Claims had a single source on 2026-12-03.
- `DTWEXBGS` on FRED is the broad dollar index, not DXY. Use Yahoo `DX-Y.NYB` for DXY.
- Memory writes fail above 500 characters and the journal memory type is read-only (platform limits seen on 2026-12-03). Keep scorecard facts short, or move the scorecard to a file.
- TODO: a routine shell that checks for a new video before it starts the executor. With no new video and no scorecard date due, the run should end silently.

## Rocket dependencies

| Rocket piece | Decision |
|---|---|
| `rocket macro` (`EFFR`, `WDTGAL`, `RRPONTSYD`, `WALCL` via `providers/fred.py`) | **Ported** to `scripts/fred_series.py`, CSV path only. |
| `rocket cava` discovery and transcript (`workflows/cava.py` RSS parsing, `providers/cava_discovery.py`, `supadata.py`) | **Ported** to `scripts/cava_feed.py`. |
| `rocket cava` claim checks and scorecard (`claim_verification.py`, `indicators.py`, the rest of `workflows/cava.py`) | **Drop.** The bot checks claims with its LLM against `yahoo_closes.py` and `fred_series.py`. Remove only after confirming the bot doesn't call `rocket cava`. |
| Rocket lesson "Cava is an optional overlay" | **Keep** as a rule. No other bot should stop working when Cava is late. |
