"""Offline tests for pana scripts. Run: python3 -m unittest discover -s scripts/tests -v"""

import contextlib
import functools
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(SCRIPTS))

import crypto_derivs  # noqa: E402
import edgar_eps  # noqa: E402
import fomc_day  # noqa: E402
import fred_series  # noqa: E402
import ism_levels  # noqa: E402
import listing_markets  # noqa: E402
import snapshot_diff  # noqa: E402
from _common import Upstream, gather, unwrap  # noqa: E402
import yahoo_closes  # noqa: E402
import zones  # noqa: E402


def run(script, *args, stdin=None):
    return subprocess.run([sys.executable, str(SCRIPTS / script), *args], input=stdin,
                          capture_output=True, text=True, timeout=30)


class Fred(unittest.TestCase):
    def test_skips_missing_dots_and_reports_change(self):
        rows = fred_series.parse_csv("observation_date,DGS10\n2026-11-27,4.89\n2026-11-30,.\n2026-12-01,5.06\n")
        self.assertEqual(rows, [("2026-11-27", 4.89), ("2026-12-01", 5.06)])
        s = fred_series.summarize(rows, 0)
        self.assertEqual((s["date"], s["value"], s["prev_value"]), ("2026-12-01", 5.06, 4.89))
        self.assertAlmostEqual(s["change"], 0.17)


class Yahoo(unittest.TestCase):
    # Two completed sessions (Dec 1, Dec 2) plus today's (Dec 3) partial bar.
    START, END = 1796308200, 1796331600  # 2026-12-03 09:30 / 16:00 ET in UTC seconds
    PAYLOAD = {"chart": {"result": [{
        "meta": {"symbol": "PEP", "currency": "USD", "gmtoffset": -18000,
                 "regularMarketPrice": 139.9, "regularMarketTime": 1796316000,
                 "currentTradingPeriod": {"regular": {"start": START, "end": END}}},
        "timestamp": [START - 2 * 86400, START - 86400, START],
        "indicators": {"quote": [{"close": [141.28, 141.37, 139.9]}]}}]}}

    def test_open_session_uses_yesterday_as_reference(self):
        q = yahoo_closes.parse_chart(self.PAYLOAD, now_ts=self.START + 3600)
        self.assertEqual(q["session"], "OPEN")
        self.assertEqual((q["last_close"], q["prev_close"], q["ref_close"]), (141.37, 141.28, 141.37))

    def test_closed_session_counts_today_as_completed(self):
        q = yahoo_closes.parse_chart(self.PAYLOAD, now_ts=self.END + 60)
        self.assertEqual(q["session"], "CLOSED")
        self.assertEqual((q["last_close"], q["prev_close"]), (139.9, 141.37))


class Zones(unittest.TestCase):
    PEP = {"ticker": "PEP", "zone": [137.27, 140.48], "stop": 132.45, "buy_close": 140.16}

    def test_thirds_match_portos_split(self):
        r = zones.classify(self.PEP, 139.0, 138.0, mode="live", allow={"mid", "low"})
        self.assertEqual(r["thirds"], {"low": [137.27, 138.34], "mid": [138.34, 139.41], "top": [139.41, 140.48]})
        self.assertEqual(r["position"], "mid")

    def test_green_mid_third_is_buy_red_is_not(self):
        green = zones.classify(self.PEP, 139.0, 138.0, mode="live", allow={"mid", "low"})
        red = zones.classify(self.PEP, 139.0, 139.5, mode="live", allow={"mid", "low"})
        self.assertEqual(green["alerts"], ["BUY_THIRD"])
        self.assertEqual(red["alerts"], [])

    def test_top_third_needs_risk_on(self):
        neutral = zones.classify(self.PEP, 140.2, 139.0, mode="live", allow={"mid", "low"})
        risk_on = zones.classify(self.PEP, 140.2, 139.0, mode="live", allow={"top", "mid", "low"})
        self.assertNotIn("BUY_THIRD", neutral["alerts"])
        self.assertIn("BUY_THIRD", risk_on["alerts"])

    def test_capped_name_gets_no_buy(self):
        # MSFT on Dec 2: mid third and green, but at the ~$120 per-name cap.
        msft = {"ticker": "MSFT", "zone": [470, 488], "capped": True}
        self.assertEqual(zones.classify(msft, 478.41, 475.46, mode="live", allow={"mid", "low"})["alerts"], [])

    def test_stop_is_close_only(self):
        self.assertEqual(zones.classify(self.PEP, 132.0, 133.0, mode="live", allow={"low"})["alerts"], [])
        self.assertIn("STOP", zones.classify(self.PEP, 132.0, 133.0, mode="close", allow={"low"})["alerts"])

    def test_buy_close_rule_and_above_zone(self):
        inside = zones.classify(self.PEP, 140.0, 141.0, mode="close", allow={"mid", "low"})
        above = zones.classify(self.PEP, 141.37, 141.28, mode="close", allow={"mid", "low"})
        self.assertEqual(inside["alerts"], ["BUY_CLOSE"])
        self.assertEqual((above["position"], above["alerts"]), ("above_zone", []))
        self.assertAlmostEqual(above["distance_to_zone_pct"], 0.63)

    def test_trim_needs_green(self):
        bac = {"ticker": "BAC", "zone": [50, 54], "trims": [60.4, 65.6]}
        self.assertEqual(zones.classify(bac, 60.5, 60.0, mode="live", allow=set())["alerts"], ["TRIM"])
        self.assertEqual(zones.classify(bac, 60.5, 61.0, mode="live", allow=set())["alerts"], [])

    def test_cli_with_price_file(self):
        with tempfile.TemporaryDirectory() as d:
            lv, pr = Path(d, "levels.json"), Path(d, "prices.json")
            lv.write_text(json.dumps({"names": [self.PEP, {"ticker": "JPM", "zone": [310.53, 317.91]}]}))
            pr.write_text(json.dumps({"PEP": {"price": 139.0, "ref_close": 138.0}}))
            p = run("zones.py", str(lv), "--mode", "live", "--prices", str(pr), "--alerts-only")
        self.assertEqual(p.returncode, 2)  # JPM had no price: reported, not hidden
        out = json.loads(p.stdout)
        self.assertEqual([r["ticker"] for r in out["rows"]], ["PEP"])
        self.assertIn("JPM", out["unavailable"])

    def test_bad_levels_file_is_input_error(self):
        with tempfile.TemporaryDirectory() as d:
            lv = Path(d, "levels.json")
            lv.write_text(json.dumps({"names": [{"ticker": "X"}]}))
            self.assertEqual(run("zones.py", str(lv), "--prices", str(lv)).returncode, 1)


class SnapshotDiff(unittest.TestCase):
    def test_only_new_rows_and_quiet_when_none(self):
        rows = json.dumps({"rows": [{"ticker": "PEP", "alerts": ["BUY_THIRD"]}]})
        with tempfile.TemporaryDirectory() as d:
            state = os.path.join(d, "s.json")
            first = run("snapshot_diff.py", "--state", state, "--rows", "rows", "--key", "ticker,alerts", "--quiet", stdin=rows)
            second = run("snapshot_diff.py", "--state", state, "--rows", "rows", "--key", "ticker,alerts", "--quiet", stdin=rows)
        self.assertEqual(json.loads(first.stdout)["new_count"], 1)
        self.assertEqual((second.returncode, second.stdout), (0, ""))

    def test_rearm_lets_a_cleared_alert_fire_again(self):
        a = [{"t": "PEP"}]
        _, seen = snapshot_diff.diff(a, {}, ["t"], "t1", rearm=True)
        _, seen = snapshot_diff.diff([], seen, ["t"], "t2", rearm=True)
        new, _ = snapshot_diff.diff(a, seen, ["t"], "t3", rearm=True)
        self.assertEqual(new, a)
        _, kept = snapshot_diff.diff([], {"PEP": "t1"}, ["t"], "t2", rearm=False)
        self.assertEqual(kept, {"PEP": "t1"})

    def test_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            state = os.path.join(d, "s.json")
            run("snapshot_diff.py", "--state", state, "--key", "id", "--dry-run", stdin='[{"id": 1}]')
            self.assertFalse(os.path.exists(state))


class Crypto(unittest.TestCase):
    def test_hyperliquid_parse_and_delisted(self):
        payload = [{"universe": [{"name": "BTC", "maxLeverage": 40}, {"name": "OLD", "isDelisted": True}]},
                   [{"markPx": "52500", "funding": "-0.0000125", "openInterest": "10", "dayNtlVlm": "1e9"}, {}]]
        btc = crypto_derivs.parse_hl(payload, "BTC")
        self.assertEqual((btc["mark"], btc["open_interest_usd"], btc["max_leverage"]), (52500.0, 525000, 40))
        self.assertIsNone(crypto_derivs.parse_hl(payload, "OLD"))

    def test_distance_to_levels(self):
        # Perps recap Dec 1: BTC ~60,500, 80k ~32% above, 70k ~16% above.
        d = crypto_derivs.distances(60500.0, [80000.0, 70000.0])
        self.assertEqual((round(d["80000"]), round(d["70000"])), (32, 16))


class IsmLevels(unittest.TestCase):
    @staticmethod
    def bars(closes, spread=1.0):
        return [{"date": f"2026-11-{i + 1:02d}", "high": c + spread, "low": c - spread, "close": c}
                for i, c in enumerate(closes)]

    def test_zone_buy_close_invalidation(self):
        # Support 100, true range 2 each day -> unit 2, zone 100-102, buy-close 101.8, invalidation 97.
        lv = ism_levels.levels(self.bars([100.0] * 20 + [101.5]))
        self.assertEqual((lv["zone"], lv["buy_close"], lv["invalidation"]), ([100.0, 102.0], 101.8, 97.0))
        self.assertEqual((lv["status"], lv["unit_clamped"]), ("BUY_CANDIDATE", False))

    def test_unit_is_clamped_to_three_percent_and_below_support_waits(self):
        lv = ism_levels.levels(self.bars([100.0] * 20 + [99.0], spread=10.0))
        self.assertEqual((lv["zone"], lv["unit_clamped"], lv["status"]), ([100.0, 103.0], True, "WATCH"))

    def test_assessed_close_is_not_its_own_support(self):
        lv = ism_levels.levels(self.bars([100.0] * 20 + [90.0]))
        self.assertEqual(lv["zone"][0], 100.0)

    def test_too_little_history(self):
        with self.assertRaises(ValueError):
            ism_levels.levels(self.bars([100.0] * 20))


class ListingMarkets(unittest.TestCase):
    """FIGHT on Dec 3: no Binance spot, USDT-M perp trading, no Hyperliquid perp."""

    def run_main(self, status_for_missing):
        def http_json(url, **kw):
            if url == listing_markets.HL_INFO:
                return [{"universe": []}, []]
            if "premiumIndex" in url and "FIGHTUSDT" in url:
                return {"markPrice": "0.0265"}
            raise Upstream("x", status_for_missing)
        orig = listing_markets.http_json
        listing_markets.http_json = http_json
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                code = listing_markets.main(["fight"])
        finally:
            listing_markets.http_json = orig
        return code, json.loads(buf.getvalue())

    def test_invalid_symbol_is_absent(self):
        code, out = self.run_main(400)
        m = out["markets"]["FIGHT"]
        self.assertEqual(code, 0)
        self.assertEqual(out["unavailable"], {})
        self.assertEqual(m["binance_spot"], {})
        self.assertEqual(m["binance_usdtm_perp"]["mark"], 0.0265)
        self.assertEqual(m["shortable_on"], ["binance_perp"])

    def test_outage_is_not_absent(self):
        code, out = self.run_main(503)
        self.assertEqual(code, 2)
        self.assertNotIn("FIGHT", out["markets"])
        self.assertIn("FIGHT", out["unavailable"])


class Gather(unittest.TestCase):
    def test_order_is_input_order_not_finish_order(self):
        def slow(i):
            time.sleep(0.05 * (3 - i))
            return i
        self.assertEqual(gather([functools.partial(slow, i) for i in range(4)]), [0, 1, 2, 3])

    def test_one_failure_keeps_the_others(self):
        def boom():
            raise Upstream("down", 503)
        res = gather([lambda: "a", boom, lambda: "c"])
        self.assertEqual([res[0], res[2]], ["a", "c"])
        with self.assertRaises(Upstream):
            unwrap(res[1])

    def test_calls_overlap(self):
        t = time.perf_counter()
        gather([functools.partial(time.sleep, 0.2)] * 21)
        self.assertLess(time.perf_counter() - t, 1.0)

    def test_fred_failed_series_is_unavailable_and_others_survive(self):
        def http_get(url, **kw):
            if "BAD" in url:
                raise Upstream("x", 503)
            return b"DATE,X\n2026-12-01,4.0\n2026-12-02,4.1\n"
        orig = fred_series.http_get
        fred_series.http_get = http_get
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                code = fred_series.main(["DGS10", "BAD", "DGS2"])
        finally:
            fred_series.http_get = orig
        out = json.loads(buf.getvalue())
        self.assertEqual(code, 2)
        self.assertEqual(list(out["series"]), ["DGS10", "DGS2"])
        self.assertEqual(out["series"]["DGS2"]["value"], 4.1)
        self.assertEqual(list(out["unavailable"]), ["BAD"])


class Edgar(unittest.TestCase):
    def fact(self, start, end, val, filed, form="10-K"):
        return {"start": start, "end": end, "val": val, "filed": filed, "form": form}

    def test_annual_rows_latest_filing_wins_quarters_ignored(self):
        facts = {"facts": {"us-gaap": {"EarningsPerShareDiluted": {"units": {"USD/shares": [
            self.fact("2023-01-01", "2023-12-31", 4.0, "2024-02-01"),
            self.fact("2024-01-01", "2024-12-31", 5.0, "2025-02-01"),
            self.fact("2024-01-01", "2024-12-31", 5.2, "2025-06-01", "10-K/A"),
            self.fact("2025-01-01", "2025-03-31", 1.5, "2025-04-25", "10-Q"),
            self.fact("2025-07-01", "2025-09-30", 1.4, "2026-02-01"),  # quarter inside a 10-K
        ]}}}}}
        out = edgar_eps.annual_eps(facts, years=3)
        self.assertEqual(out["tag"], "EarningsPerShareDiluted")
        self.assertEqual([(r["fy_end"], r["eps"]) for r in out["rows"]], [("2023-12-31", 4.0), ("2024-12-31", 5.2)])
        self.assertEqual(out["rows"][1]["growth_pct"], 30.0)

    def test_falls_back_to_basic(self):
        facts = {"facts": {"us-gaap": {"EarningsPerShareBasic": {"units": {"USD/shares": [
            self.fact("2025-01-01", "2025-12-31", 2.0, "2026-02-01")]}}}}}
        self.assertEqual(edgar_eps.annual_eps(facts, 3)["tag"], "EarningsPerShareBasic")


class Fomc(unittest.TestCase):
    def setUp(self):
        self.meetings = fomc_day.parse_calendar((FIXTURES / "fomc_calendar.htm").read_text())

    def test_decision_day_is_last_day_and_cross_month(self):
        dates = [m["decision_date"] for m in self.meetings if m["kind"] == "scheduled"]
        self.assertIn("2026-12-09", dates)
        self.assertIn("2027-01-27", dates)
        self.assertIn("2019-05-01", dates)  # "Apr/May 30-1" row

    def test_false_cron_hits_and_real_day(self):
        self.assertFalse(fomc_day.check(self.meetings, "2026-11-27")["is_decision_day"])
        self.assertEqual(fomc_day.check(self.meetings, "2026-11-28")["next_decision"]["decision_date"], "2026-12-09")
        today = fomc_day.check(self.meetings, "2026-12-09")
        self.assertTrue(today["is_decision_day"])
        self.assertTrue(today["meeting"]["sep"])

    def test_notation_vote_is_not_a_decision_day(self):
        self.assertFalse(fomc_day.check(self.meetings, "2025-08-22")["is_decision_day"])


class HelpFlags(unittest.TestCase):
    def test_every_script_has_help(self):
        for s in ("fred_series.py", "yahoo_closes.py", "zones.py", "crypto_derivs.py",
                  "edgar_eps.py", "fomc_day.py", "snapshot_diff.py", "listing_markets.py", "ism_levels.py"):
            p = run(s, "--help")
            self.assertEqual(p.returncode, 0, s)
            self.assertIn("usage", p.stdout, s)


if __name__ == "__main__":
    unittest.main()
