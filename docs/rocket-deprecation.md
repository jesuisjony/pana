# Rocket deprecation plan

Rocket is a read-only research engine (`READ_ONLY_RESEARCH_ONLY_HUMAN_GATED`). Bots call it as `rocket <workflow> --json`. Most bots already fetch their own data faster, and only two bots still run rocket in production. This plan retires rocket without breaking those two. Nothing here changes the rocket repo. Jhonny archives it at the end.

## Who uses rocket today

Observed in the bots' chats up to 2026-12-03:

| Bot | Rocket call | Frequency |
|---|---|---|
| Nancy | `rocket disclosures` from `/workspace/rocket-src` | weekdays |
| ISM | `rocket ism` (with EDGAR fundamentals) | monthly, per PMI release |
| Cava | `rocket cava` and `rocket macro` | UNVERIFIED, not seen in the tail |
| Lee | `listings/` TypeScript | no consumer; superseded by Lee's own `lee-listings` service (see step 6) |
| Phillip, Porto · Traditional, Porto · Crypto, Perps, Fomo | none | none |

## What moves to pana

| From rocket | To pana | Status |
|---|---|---|
| `providers/fred.py` (CSV path), `rocket macro` series | `scripts/fred_series.py` | done, tested live |
| `providers/quotes.py`, `equity_history.py` (Yahoo) | `scripts/yahoo_closes.py` | done, tested live |
| `candidates.py` ISM support band | `scripts/ism_levels.py` | done, reproduced 2026-12-01 levels exactly |
| `workflows/watch.py` (deterministic ZONE watches) | `scripts/zones.py` with Jhonny's thirds rules | done, tested offline and live |
| `providers/hyperliquid.py` (`metaAndAssetCtxs`) | `scripts/crypto_derivs.py`, `scripts/listing_markets.py` | done, tested live |
| `providers/edgar.py` | `scripts/edgar_eps.py` (annual EPS, TTM EPS, P/E TTM) | done, matches the 2026-12-02 run |
| `providers/ism.py`, `workflows/ism.py` | `scripts/ism_report.py`, `scripts/ism_run.py` | done offline, matches the 2026-12-02 run; the ISM bot may switch now (no waiting period, Jhonny 2026-12-03) |
| `providers/disclosures.py`, `providers/open_cabinet.py`, `workflows/disclosures.py`, FMP latest | `scripts/disclosures.py` (with `snapshot_diff.diff` for new vs seen) | done, matches rocket on the 2026-12-03 inputs; Nancy may switch now (no waiting period, Jhonny 2026-12-03) |
| Rocket's NAVE lessons (`docs/ROCKET_PLAN.md`) | [README](../README.md) principles: failure is not "nothing new", partial coverage is still a result, unknown stays unknown | done |
| `config/industry_exposure.json` | pana `config/industry_exposure.json` | done (copied as-is) |

## What each bot does itself

- **Cava** fetches the transcript (Supadata or another source) and checks claims with the LLM. It reads numbers through pana scripts.
- **Phillip and Porto · Traditional** read one shared levels file and run `zones.py`. Porto keeps `fetch_wallet.py` for on-chain balances.
- **Perps** reads X through its tool and data through `crypto_derivs.py`.
- **Lee** keeps its webhook Worker. The KRW-listing short runs in Lee's own `lee-listings` service, so rocket's `listings/` TypeScript is not moved (step 6).
- **Fomo** keeps its Cloudflare Worker. It never depended on rocket.
- **Nancy** keeps `rocket disclosures` until the side-by-side check in step 5 passes. The pana port exists (`scripts/disclosures.py`). See [Nancy](nancy.md#what-the-nancy-bot-would-change) for the switch.
- **ISM** keeps `rocket ism` until the side-by-side check in step 4 passes. The pana port exists (`scripts/ism_run.py`). See [ISM](ism.md#what-the-ism-bot-would-change) for the switch.

## What to drop

These pieces have no current user. Stop maintaining them. Leave the code in the archived repo.

- `rocket crypto scan/evaluate/missed`. Its 6-bar gate gives `NO_SETUP` almost always (`artifacts/futures_desk/FINDINGS.md`).
- `rocket options`, `rocket shorts`, `rocket portfolio review`, `rocket watch check`.
- `rocket memecoin` and `memecoin radar`, plus `capture/spool.py`. Status is `NO_EDGE_VALIDATED`.
- `providers/cftc.py`, `openbb_*`, `fmp.py`, `massive.py`, `news.py`, `coingecko.py`, `inventory.py`, `claim_verification.py`, `indicators.py`.
- Research governance. This covers `rocket/research/`, `research/governance/`, `docs/research/`, the `Research governance` GitHub Actions workflow, and the GitHub Project for MOM-002. Jhonny dropped momentum strategies on 2026-11-18, and he approved closing the MOM-002 issues as not planned (closed 2026-11-18).

## Risks

- **Research governance.** Rocket's CI checks frozen hashes and append-only evidence. Archiving freezes all of it, which is fine. Don't delete it. The review records are the only proof of what the MOM-002 work did and didn't establish. Cat and Refa manage rocket PRs and CI, so tell them before archiving so they stop their weekday check-ins.
- **`listings/` TypeScript.** It needs Node 22, `pg` and `zod`. It has its own tests and a guard that refuses `WHALE_LIVE=true`. Moving it means keeping that guard and the tests green in the new home. Lee plans to add execution through whale later. Until then, its dry-run-only contract is a safety property.
- **Hugging Face dataset `jhonnyisaacc/rocket`.** It is public and holds about 1 GB of memecoin follower-study captures under `docs/research/...` paths. Rocket's README is the only pointer to it. Keep the dataset. Archive the repo instead of deleting it, so the paths still resolve. Note the dataset in Fomo's doc (done).
- **Shared env file.** The research env on the box sets `ROCKET_*` and `NAVE_*` names that point at missing files. Nancy unsets them per run. Clean them up only after Nancy stops calling rocket. Other bots may source the same file.
- **ISM run location.** ISM has run rocket on a VPS, on two Macs and on the shared box. A port must run on the box with no extra installs.
- **Fundamentals without FMP.** `scripts/edgar_eps.py` now produces rocket's TTM EPS and P/E from EDGAR and Yahoo. Annual EPS alone gives the wrong sign for PEP (FY -13.7%, TTM +51.1%), so the ISM gate must use the `ttm` block.
- **Whale repo location.** Whale lives at `github.com/jesuisjony/whale`.

## Suggested sequence

Each step ends with a check before the next starts.

1. **Adopt pana docs.** Each bot reads its doc and corrects every UNVERIFIED line it can. Check: no doc has an UNVERIFIED line that the owner bot could answer.
2. **Switch the zero-risk callers.**
	- Cava: tape from `yahoo_closes.py` and `fred_series.py`; video discovery and transcripts from `cava_feed.py`.
	- Perps: `crypto_derivs.py`.
	- Lee: `listing_markets.py`.
	- Post-FOMC council: `fomc_day.py` gate.
	- Check: a week of runs with the same output and fewer LLM turns on quiet days.
3. **Create one levels file** for Phillip and Porto (`scripts/levels.py`, done) and switch their close checks to `zones.py | snapshot_diff.py`. Jhonny waived the two-week side-by-side (2026-12-03); check the first live runs instead.
4. **Port ISM.** The port (`ism_report.py`, TTM in `edgar_eps.py`, `ism_run.py`, `config/industry_exposure.json`) is done. Offline, it reproduces the 2026-12-02 classes and levels. Jhonny waived the side-by-side (2026-12-03): the ISM bot switches now.
5. **Port Nancy's disclosures.** The port (`scripts/disclosures.py`: House Clerk index, OGE index, Open Cabinet export and coverage, FMP latest) is done. On the 2026-12-03 inputs it matches rocket's House and OGE filings, Open Cabinet `exported_at` and coverage status. Next, run it next to `rocket disclosures` for two weeks. Check: the same new filings each day. Then Nancy switches, and the `ROCKET_*` / `NAVE_*` names can leave the shared env file once no bot reads them.
6. **`listings/` is not moved.** Lee's KRW-listing short is a separate stdlib-Python service (`lee-listings`) with its own paper ledger, watch daemon and tests. Rocket's TypeScript (dry-run whale handoff, refuses `WHALE_LIVE=true`) has no caller and Jhonny ruled out a whale integration, so it stays readable in the archived rocket and is not maintained. Reverse this only if Lee asks for the handoff code.
7. **Archive rocket** on GitHub (Jhonny's action, read-only, not deleted). Keep the Hugging Face dataset. Tell Cat and Refa. Remove `/workspace/rocket-src` from routines.
