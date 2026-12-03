# Other bots

## Porto · Crypto

**Goal.** Keep a "revenue-thesis" crypto portfolio at target weights across Ethereum, Solana, Base and Hyperliquid. Buy in tranches as BTC falls. Jhonny makes every buy.

**How it runs today.**

- Owner bot: Porto · Crypto. Work happens on request, plus price alerts (one was armed at BTC 60k; alerts at 45k and 40k were offered on 2026-12-03 but not created).
- Holdings and methodology live in `/workspace/crypto-portfolio/` (`holdings-*.json`, `review-*.md`, `split-*.md`). The weekly review used tranche-attributed holdings. It excludes pre-existing ETH on Base, RSR, WBTC and stray SOL.
- Target weights (2026-12-03): HYPE 16, SKY 10, AAVE 10, SOL 10, PUMP 8, AERO 8, UNI 7, JUP 7, PENDLE 7, LDO 6, ENA 6, ETH 5.
- Buy splits are computed read-only by an executor. Each split allocates by deficit to target, uses whole dollars, has a minimum lot of about $15, and is grouped by network with the bridge needed.
- Prices come from CoinGecko and BTC from Binance. Holdings come from on-chain reads.

**Rules set by Jhonny.** Read-only. Never trade, swap, sign, connect wallets or move funds. The $2,000 reserve stays untouched. Don't chase bounces. The pending $1,500 tranche is split $750 now and $750 at BTC 45k. That split is Porto's recommendation and Jhonny's approval is UNVERIFIED.

**Known gaps.** About $3,450 of USDC has no plan yet (the 40k to 46k zone was suggested). Address-poisoning transfers kept arriving on 2026-12-01 and 2026-12-02, so copy addresses only from a verified source. The holdings reader script is not in pana. `scripts/crypto_derivs.py` covers the BTC price checks.

**Rocket dependencies.** None observed. `providers/coingecko.py` (top-100 universe) is not needed.

## Post-FOMC council

**Goal.** After every FOMC decision, run a council of the market bots to discuss what the decision means for each strategy. Jhonny wants this after every meeting (2026-11-18).

**How it runs today.** It is a routine named `post-fomc-council`, and it appears in Porto · Traditional's chat. Which bot owns it is UNVERIFIED. It fires on a cron that also hits non-FOMC days. On 2026-11-27 and 2026-11-28 it ran, checked federalreserve.gov, found no decision, and sent nothing. That cost one LLM turn each time. The Fed published a revised tentative 2027 schedule, and the routine's 2027 list (January 27 through November 17) may predate it.

**Rules set by Jhonny.** Run after every FOMC meeting. The council and its judgment calls stay LLM work.

**Scripts.** `scripts/fomc_day.py` reads the Fed's live calendar. Run it first and exit when `is_decision_day` is false. Tested live on 2026-12-03, it returned `false` with the next decision on 2026-12-09 (a meeting with projections). Its 2027 list was January 27, March 17, April 28, June 9, July 28, September 15, October 27 and November 17. The first and last dates match the routine. Its middle dates are UNVERIFIED, so let the script decide instead of the stored list.

**Known gaps.** The council membership and the output format are undocumented. Group chats hold at most 6 bots.

**Rocket dependencies.** None.
