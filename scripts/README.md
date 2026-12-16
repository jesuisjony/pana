# scripts

These are small, read-only helpers for the recurring data work bots do. They use stdlib Python 3.9+ only and have no dependencies. They never place orders, sign transactions or write to any external service. The only credentials are optional env vars: `SEC_USER_AGENT` for SEC, `FMP_API_KEY` for `disclosures.py`'s free FMP latest pull, and `SUPADATA_API_KEY` for `cava_feed.py` transcripts. None is ever printed.

## Contract

- Output is JSON on stdout. `levels.py show --table` is the one text view.
- `levels.py` is the only script that writes, and it writes only the local levels file.
- Exit code `0` means OK. `1` means bad arguments or a bad input file. `2` means an upstream source failed. A failed source is listed under `unavailable`, never dropped silently.
- `PANA_USER_AGENT` overrides the default User-Agent. FRED drops browser-like agents, and SEC rejects some strings.
- Run every script from the repo root as `python3 scripts/<name>.py --help`.

## Scripts

| Script | Does | Used by | Ported from rocket |
|---|---|---|---|
| `cava_feed.py` | Cava's new YouTube videos (RSS, Supadata metadata fallback with identity checks) and Supadata transcripts with async job polling | Cava | `workflows/cava.py` `parse_rss`, `providers/cava_discovery.py`, `supadata.py` |
| `fred_series.py` | latest value and change for FRED series (default macro tape) | Cava, Porto, Perps | `providers/fred.py` (CSV path) |
| `yahoo_closes.py` | completed daily closes, prior close, live price, session state | Phillip, Porto, ISM, Cava | `providers/quotes.py`, `equity_history.py` |
| `zones.py` | buy zones in thirds, `BUY_THIRD`, `BUY_CLOSE`, `TRIM` and `STOP` alerts | Phillip, Porto | `workflows/watch.py` idea plus Jhonny's 2026-11-23 rules |
| `levels.py` | the shared levels file `zones.py` reads: `validate`, `show`, `set`, `remove`, `merge-ism` from `ism_run.py` output; levels only, atomic writes with a `.bak` | Porto (writes), ISM (`merge-ism`), Phillip (reads) | none (new) |
| `ism_levels.py` | ISM support band, buy-close and invalidation | ISM, Phillip | `candidates.py` ISM entry |
| `edgar_eps.py` | annual diluted EPS, TTM EPS and TTM YoY growth from SEC companyfacts, P/E TTM with `--price` | ISM | `providers/edgar.py` (EPS part) |
| `ism_report.py` | ISM Manufacturing and Services headline PMI and industry rankings, labeled by source | ISM | `providers/ism.py` |
| `ism_run.py` | full ISM filter: mapping, TTM gate, levels, rocket's classes | ISM | `workflows/ism.py`, `candidates.py` |
| `crypto_derivs.py` | spot, daily closes, funding, OI, long/short ratio (Binance and Hyperliquid), distance to levels | Perps, Porto · Crypto | `providers/hyperliquid.py` (part) |
| `listing_markets.py` | Binance spot, Binance perp and Hyperliquid perp for a new listing | Lee | none (new) |
| `fomc_day.py` | whether a date is an FOMC decision day, and the next one | post-FOMC council, Cava, Phillip | none (new) |
| `disclosures.py` | Pelosi House PTRs and Trump OGE filings (official), Open Cabinet 278-T rows and coverage (`OC_STALE`), FMP house/senate latest (optional), new vs a seen-state file | Nancy | `providers/disclosures.py`, `open_cabinet.py`, `workflows/disclosures.py` |
| `snapshot_diff.py` | print only rows not seen before, with an optional silent mode and re-arming | all | none (new) |

When a snapshot lists unavailable sources, `snapshot_diff.py` returns the partial diff with `unavailable` and exits 2 even with `--quiet`. It leaves the seen file unchanged. A missing price cannot clear an alert. New rows from a partial run may appear again on the next complete run.

## Tests

```bash
python3 -m unittest discover -s scripts/tests -v
```

The offline tests need no network. The expected values come from the bots' real cases, for example Porto's PEP thirds, the MSFT cap, BAC's trims, the FOMC false cron hits, and FIGHT's markets. Two deliberate mutations were caught: a stop that also fires intraday, and an FOMC decision taken from the first day of the meeting.

The ISM tests replay rocket's 2026-12-02 run from `fixtures/ism/`. The fixtures are the recorded PR Newswire releases (trimmed to the title, headings and release body), SEC companyfacts with only the EPS tags, the last 45 Yahoo bars per name, and the run's prices and expected results. Two more mutations were caught: a P/E cap of 30 instead of 40, and quarter growth used in place of TTM growth.

The levels tests merge the replayed ISM run into a fresh levels file. The six Dec 2 `WATCH` names land with ISM's zones, buy-close lines and invalidations to the cent, and Porto's `trims` and `capped` survive. `zones.py` then runs on that file with `--prices`. Three mutations were caught: dropping `trims` on merge, skipping the `.bak` copy, and accepting a zone with low above high.

The disclosures tests replay the 2026-12-03 House, OGE and Open Cabinet responses from `fixtures/disclosures/`. Open Cabinet is cut to 149 of its 32,479 rows, with every 278-T kept. The expected values in `rocket-expected.json` come from rocket's own providers on the same files, in four cases: as recorded, stale export, a 278-T missing, and an export older than the posting. FMP latest uses Nancy's public 2026-12-02 and 12-03 pulls. Four more mutations were caught:
- any tier counted as stock
- `OC_STALE` failing the run
- an FMP outage wiping the seen-state
- bond text skipped for untyped rows

The Cava feed tests use recorded-shape fixtures in `fixtures/cava/`: a 4-entry RSS feed (one entry has no date), Supadata metadata with a live stream, and transcript responses that are ready, a queued job, and a failed job. Three more mutations were caught:
- `--since` made inclusive
- the channel id check dropped
- polling cut to one check

## Live runs (2026-12-03, about 11:20 ART)

| Command | Result |
|---|---|
| `fomc_day.py` | `is_decision_day: false`, next decision 2026-12-09 (with projections). `--list 2027` gave 8 dates. |
| `yahoo_closes.py PEP JPM ^VIX` and the full Cava tape | OK. S&P 7,401.26, Nasdaq 24,689.01 and Dow 51,257.32 match Cava's brief. |
| `zones.py levels.json --mode close` | PEP, JPM and NUE are above their zones by 0.63%, 2.26% and 4.83% (Dec 2 close), which matches Phillip. |
| `zones.py levels.json --mode live` | Before the open it reports "premarket" as unavailable. At 11:32 ART it returned PEP 140.50, red and just above the 140.48 zone top. |
| `zones.py ... \| snapshot_diff.py --quiet` | No output and exit 0 (silent). |
| `ism_levels.py PEP JPM NUE TXN CAT GOOGL --as-of 2026-12-01` | All six zones, buy-close lines and invalidations match ISM's 2026-12-01 run to the cent. |
| `fred_series.py` (9 default series) | OK in 11 s. The 10y is 5.06 (+0.13), which matches Cava's note. |
| `crypto_derivs.py --levels 80000,74000,70000` | OK. The Nov 30 to Dec 2 daily closes match the Perps recaps. |
| `listing_markets.py FIGHT MON BTC NOPEXYZ` | FIGHT has a perp and no spot. MON has USDT, USDC and TRY spot plus a perp. NOPEXYZ is absent everywhere. This matches Lee's alerts. |
| `edgar_eps.py PEP NUE JPM` | OK once the default User-Agent was changed. SEC returned 403 for one string. |
| `edgar_eps.py PEP --price PEP=140` | TTM EPS 7.95, TTM growth +51.1%, P/E 17.6. The FY rows still show -13.7% for FY2025. |
| `ism_report.py` | Manufacturing November 55.4 and Services November 55.8, both `CURRENT` from the publisher. The official roundup path also worked. |
| `disclosures.py` (no FMP key) | 15 House, 24 OGE, 32,479 Open Cabinet rows, coverage `COVERED`, FMP `NotConfigured` and optional, exit 0. These match rocket's fresh run from the same day. The second run with the saved state gave `NO_NEW_RECORDS`. |
| `cava_feed.py list` (no key) | 15 videos from RSS, newest `EupAFEXwvNs` (2026-12-03 10:53 UTC), exit 0. `--since 2026-12-03T10:53:13Z` gave `NO_NEW_VIDEOS`. Supadata wasn't called live. |
| `ism_run.py` | `ACTION_REQUIRED`. Handoff TXN, CAT, NUE, PEP, JPM and GOOGL, with levels as of the Dec 2 close. Exit 0. |

## Adding a script

Add one only when two or more runs (or bots) repeat the same fetch or check. Keep the parsing in a pure function, write a test with a real case from a bot's chat, and add a row above. If you can't test it, document the gap in the bot's doc instead.
