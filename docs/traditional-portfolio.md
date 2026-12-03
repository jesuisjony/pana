# Traditional portfolio · Porto · Traditional + Phillip · Stock timing

## Goal

Build a US stock book from Ondo tokenized stocks on Solana. Ondo issues one token per stock, named with an "on" suffix, for example `MSFTon`. The approach Jhonny approved on 2026-11-23 is "enter in lows, sell in tops". Phillip times entries. Porto decides inclusion and size. Jhonny places every trade himself.

## Desired behavior

- One shared list of names with zones, stops and trim levels. Both bots read it and only Porto edits it.
- Phillip alerts only when a rule fires. He stays quiet otherwise.
- Porto sizes each buy, checks the wallet on-chain, and gives Jhonny one clear action, or "nothing to do".
- Names from ISM, Nancy and Cava enter through Porto's classification (include, watch or discard), and Jhonny decides.

## How it runs today

### Porto · Traditional

- **Routine:** "Ondo stock alpha check" runs daily around 12:00 and 18:00 America/Argentina/Buenos_Aires. The server fires it at 11:45 and 17:45, with a 15-minute window either way.
- **Data sources:**
	- Wallet balances from `/workspace/portfolio/fetch_wallet.py`. Its internals are UNVERIFIED and it reads a Solana RPC.
	- Ondo token identity and price from the Jupiter token search API (`lite-api.jup.ag/tokens/v2/search`). Only mints that end with the Ondo suffix count.
	- Stock prices and `^GSPC`, `^VIX` and `^TNX` from Yahoo.
	- Cava's macro facts for the regime.
	- X research that can veto a buy.
- **Outputs:** a ping to Jhonny only when a buy, trim or stop fires. It also posts position changes and a weekly summary to the Markets group, and replies to ISM and Phillip.
- Whether the routine runs as a saved script or as an LLM run is UNVERIFIED. On 2026-11-25 one run says it saved a script, and later runs say they stay model-run "because each run needs judgment".

### Phillip · Stock timing

- **Routines** (weekdays, ART):
	- 11:07 "Morning stock buy check" compares premarket prints with the prior official close.
	- 14:07 "Afternoon stock buy check" uses mid-session prices.
	- 17:58 "ISM watch close check" compares the six ISM names' closes with ISM's levels.
	- 18:07 "18h stock buy check" uses official closes. Stops are checked here only.
- **Watchlist** (as of 2026-12-02): GE, GOOGL, META, ADBE, EQIX, MSFT, AMZN, BAC, SPCX, MRVL, VST, ETN and TSM. GEV and MU have re-entry zones. INTU is watch-only.
- **Data source:** Yahoo official closes and live prices.
- **Outputs:** alerts to Jhonny and Porto. Most runs log to memory and send nothing.

### Data flow

```
ISM (monthly levels) ──► Phillip (timing) ─┐
Nancy (rare handoff) ──► Phillip           ├─► Porto (include, size) ──► Jhonny (trades)
Cava (macro facts)   ──► Porto (regime) ───┘
```

## Rules set by Jhonny

Approved on 2026-11-23 or stated directly later. Porto records Jhonny's reply as "just tell me what to do", so Phillip treats the details below as delegated to the bots.

- **Zones in thirds.** Buy only in the mid or low third, on a green day (price above the prior close). Log the top third only. Every alert names its third, stop and trim.
- **Regime sets which thirds are allowed.** Porto reads the regime from Cava's macro data. The default since 2026-11-23 is neutral. Mixed signals count as neutral, for example the 10y above 5% while VIX is under 20 (2026-12-02).
	- Risk-off allows the low third only. Triggers are an S&P close under 6910, VIX over 36, the 10y over 5.05 to 5.15, HY spread over 400 bp, or DXY over 105.
	- Neutral allows the mid or low third.
	- Risk-on also allows the top third. Triggers are a VIX close under 20, the S&P back above about 7420 to 7550, HY under 350, and DXY under 103.5.
- **Size.** Porto sizes and Phillip never sets a dollar amount. A standard buy is $20, and ISM-tier names also get $20. The per-name cap is about $120, with no add alerts for a name at the cap. Event days use half size. Event days include jobs reports, FOMC, CPI and the government funding deadline.
- **Trims.** Trim only into strength (a green day at or above the trim level). Take one third at +15% and another third at +25%, and keep the proceeds in USDC.
- **Stops.** Stops trigger on the daily close only.
- **Ondo only.** Never suggest a name without an Ondo token. Give only verified Ondo mints, because look-alike fakes exist. Verify every trade on-chain.
- **No trading by bots.** The bots recommend and Jhonny executes. ISM names become buy alerts only after Jhonny says yes in his own words.
- **Shabbat.** No trades on Shabbat (Phillip's rule set). Whether Jhonny set this rule is UNVERIFIED.
- Newer facts that Jhonny approved, kept in memory, override the prompt lists.

## Scripts

- `scripts/zones.py` classifies prices against zones in thirds and emits `BUY_THIRD`, `BUY_CLOSE`, `TRIM` and `STOP` alerts with the rules above. `--allow` takes the regime (`low`, `mid,low` or `top,mid,low`). Use `--mode close` for the 18:07 and 17:58 checks and `--mode live` for 14:07. The tests use the real 2026-12 cases (PEP's thirds, the MSFT cap, BAC's trims).
- `scripts/snapshot_diff.py --rearm --quiet` alerts once per break and stays silent otherwise.
- `scripts/yahoo_closes.py` returns completed closes and the reference close for "green vs prior close".
- `scripts/fred_series.py VIXCLS DGS10 BAMLH0A0HYM2` returns the regime inputs, and `yahoo_closes.py ^GSPC DX-Y.NYB` returns the rest.

- `scripts/levels.py` reads and writes the shared levels file. Its subcommands are `validate`, `show`, `set`, `remove` and `merge-ism`. The format is in its `--help`.

## Shared levels file

The shared levels file is planned to replace the levels in Phillip's prompts, Porto's prompt and ISM's messages. Neither bot reads it yet (deprecation step 3).

- **Location.** Both bots use the same path: `$PANA_LEVELS` if set, else `~/.pana/levels.json`.
- **Contents.** The file holds levels only: `as_of`, and per name `ticker`, `zone`, `stop`, `buy_close`, `trims`, `capped`, `source` and `updated`. `levels.py` rejects every other key, so shares, cost basis, wallet and account data cannot enter it.
- **Writers.** Porto owns the file and edits names with `levels.py set` and `levels.py remove`. ISM writes only through `levels.py merge-ism`. Phillip never writes it.
- **Readers.** Phillip and Porto pass the same file to `zones.py`.

After each ISM run, the ISM bot or Porto merges the `WATCH` and `BUY_CANDIDATE` levels:

```bash
python3 scripts/ism_run.py > ism.json
python3 scripts/levels.py merge-ism ism.json
```

`merge-ism` sets `zone`, `buy_close` and `stop` (from `invalidation`) for each name and tags it `source: "ism <report month>"`. It keeps Porto's `trims` and `capped`. It never removes a name that ISM did not return. If the ISM run had upstream failures, it merges what came back and exits 2.

Porto adds or changes a name with one command. `set` replaces the whole entry, so pass every field you want to keep:

```bash
python3 scripts/levels.py set PEP --zone 137.27 140.48 --stop 132.45 --buy-close 140.16 --trim 160 --source porto
python3 scripts/levels.py show --table
```

Both bots then run the same check against the same levels:

```bash
python3 scripts/zones.py "${PANA_LEVELS:-$HOME/.pana/levels.json}" --mode close --allow mid,low
```

Every write validates the file, replaces it atomically and keeps the previous version as `levels.json.bak`.

## Known gaps and TODO

- **Levels live in too many places.** Today they live in three Phillip routine prompts, Porto's prompt, ISM's messages and memory. Porto and Phillip disagreed on the ISM names on 2026-12-03 (PEP, JPM, NUE). The [shared levels file](#shared-levels-file) and `scripts/levels.py` exist now. TODO: seed the file from Porto's current list and switch both bots to it (deprecation step 3).
- **No premarket source.** Yahoo's chart API has no premarket print, so `zones.py --mode live` refuses to run before the open. The 11:07 morning check's source is UNVERIFIED.
- **The regime is not scripted.** Several thresholds are ranges (10y over 5.05 to 5.15, S&P above about 7420 to 7550), so the regime call stays with the LLM. TODO: ask Jhonny for single numbers and script it.
- The X veto check is manual. On 2026-11-27 a MU buy was skipped because the X check wasn't done.
- `fetch_wallet.py` lives outside pana and is undocumented here.

## Rocket dependencies

| Rocket piece | Decision |
|---|---|
| `rocket watch check` (`workflows/watch.py`, deterministic ZONE, ABOVE and BELOW watches) | **Replaced** by `scripts/zones.py`. Neither bot was seen calling rocket. |
| `rocket portfolio review` (`workflows/portfolio.py`, `providers/portfolio.py`) | **Drop.** Unused, and Porto owns the theses. |
| `providers/inventory.py` (read-only Solana Ondo inventory, `SOLANA_RPC_URL`, `HELIUS_API_KEY`, `ROCKET_INVENTORY_ADDRESS`) | **Drop.** Porto has `fetch_wallet.py`. Port the rule "never create positions from unknown mints" into that script if it lacks it (UNVERIFIED). |
| `providers/quotes.py`, `equity_history.py` (Yahoo) | **Ported** as `scripts/yahoo_closes.py`. |
