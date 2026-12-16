# pana

Pana is the shared playbook for Jhonny's market bots. For each bot it records two things:

- **Desired behavior**, which is how Jhonny wants the bot to work.
- **How it runs today**, which is the routine, schedule, data sources and outputs.

It also holds a few small, tested scripts for the repetitive data work that bots now redo by hand in every run.

Pana replaces the parts of the `rocket` repo that bots still use. Each bot fetches its own data. Pana documents how, and it keeps the scripts that more than one bot needs. See [docs/rocket-deprecation.md](docs/rocket-deprecation.md).

## Layout

```
README.md                  this file
docs/
  cava.md                  macro fact-check of José Luis Cava's videos
  nancy.md                 politicians' stock trades
  traditional-portfolio.md Porto · Traditional (Ondo stocks on Solana) + Phillip · Stock timing
  ism.md                   monthly ISM PMI stock filter
  perps.md                 crypto derivatives (BTC) analyst recap
  fomo.md                  memecoin copy trading (Solana/Base)
  lee.md                   exchange listings via CoinSentry
  other.md                 Porto · Crypto, post-FOMC council
  rocket-deprecation.md    what moves, what stays, what to drop
scripts/                   read-only fetchers and checks (see scripts/README.md)
config/
  industry_exposure.json   ISM industry -> reviewed issuers (copied from rocket)
```

## How bots use pana

1. Read your doc before you change a routine. The "Rules set by Jhonny" section wins over older prompt text.
2. When you change a routine's schedule, sources or rules, update "How it runs today" in the same session. Use a dated line, for example `2026-12-03: moved the close check to 17:58 ART`.
3. Call a script instead of writing an inline `curl | python` one-liner. If no script fits and you need the same fetch twice, add one to `scripts/` with a test.
4. Mark anything you have not verified as **UNVERIFIED**. Don't guess.
5. Pana is read-only research. It never places orders, signs transactions or moves funds. Jhonny places every trade.

## Token-efficiency principles

Each routine run that calls an LLM costs tokens. Most runs find nothing new. These rules keep the LLM for the part that needs judgment.

1. **Deterministic script first.** Prices, closes, zone checks, calendar checks and diffs are code. Run the script and read its JSON.
2. **LLM only for judgment.** Examples are summarizing a Cava video, weighing an X analyst's call, sizing a buy, and the FOMC council discussion.
3. **Cache.** Keep one state file per routine, for example `~/.pana/<bot>/`. Don't refetch a weekly FRED series every hour. Don't re-read a PDF you already digested.
4. **Diff-only reporting.** Pipe results through `scripts/snapshot_diff.py`. Report only rows you haven't seen before.
5. **Silent when nothing changed.** If the diff is empty, end the run without an LLM message to Jhonny. Nancy's daily scan already works this way.
6. **Failure is not "nothing new".** Every script exits `2` when an upstream source fails. Report that as a data problem. Never report it as a quiet day.
7. **One source of truth.** Keep levels, thresholds and watchlists in one file that every bot reads. Today some of these live in three prompts and in memory, and they drift. See [docs/traditional-portfolio.md](docs/traditional-portfolio.md).

The typical routine shell looks like this:

```bash
set -o pipefail
out=$(python3 scripts/zones.py ~/.pana/levels.json --mode close --alerts-only \
	| python3 scripts/snapshot_diff.py --state ~/.pana/phillip/seen.json \
		--rows rows --key ticker,alerts --rearm --quiet) || {
    status=$?
    printf '%s\n' "$out" >&2
    exit "$status"
}
[ -z "$out" ] && exit 0   # nothing new: no LLM turn, no message
# otherwise hand $out to the bot for wording and judgment
```

## Bots at a glance

| Bot | Owner chat | Schedule (ART) | Uses rocket today | Pana scripts |
|---|---|---|---|---|
| Cava | Cava · Macro fact-check | daily brief, about 10:30 | UNVERIFIED | `fred_series`, `yahoo_closes`, `crypto_derivs` |
| Nancy | Nancy | weekdays 8:45 to 9:00 | yes, `rocket disclosures` | `snapshot_diff` |
| Traditional portfolio | Porto · Traditional, Phillip · Stock timing | Porto 11:45 and 17:45 daily. Phillip 11:07, 14:07, 17:58 and 18:07 weekdays | not observed | `zones`, `yahoo_closes`, `fred_series`, `snapshot_diff` |
| ISM | ISM · ISM stock filter | monthly, after each ISM release | yes, `rocket ism` (pana port `ism_run` ready, not switched) | `ism_run`, `ism_report`, `ism_levels`, `edgar_eps`, `yahoo_closes`, `zones` |
| Perps | Perps (UNVERIFIED chat name) | daily, about 01:15, no Saturday run | not observed | `crypto_derivs`, `fred_series` |
| Fomo | Fomo (UNVERIFIED chat name) | event-driven Cloudflare Worker | no | none |
| Lee | Lee | event-driven CoinSentry webhook | `listings/` UNVERIFIED | `listing_markets` |
| Porto · Crypto | Porto · Crypto | on request plus price alerts | no | `crypto_derivs` |
| Post-FOMC council | routine (UNVERIFIED owner) | cron, real work on FOMC days | no | `fomc_day` |

## Hard rules for this repo

- No secrets. Write env var names, never values. No wallet addresses, mints, API keys, tokens, credential IDs or emails.
- Scripts are stdlib Python 3.9+, read-only, and take credentials from env vars only.
- Every script has `--help` and a test in `scripts/tests/`. Run `python3 -m unittest discover -s scripts/tests -v`.
