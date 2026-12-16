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
from unittest import mock
from datetime import date, datetime, timezone
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(SCRIPTS))

import cava_feed  # noqa: E402
import crypto_derivs  # noqa: E402
import disclosures  # noqa: E402
import edgar_eps  # noqa: E402
import fomc_day  # noqa: E402
import fred_series  # noqa: E402
import ism_levels  # noqa: E402
import ism_report  # noqa: E402
import ism_run  # noqa: E402
import levels  # noqa: E402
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

    def test_unavailable_price_does_not_clear_or_silence_alerts(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d) / "seen.json"
            args = ("snapshot_diff.py", "--state", state, "--rows", "rows", "--key", "ticker", "--rearm", "--quiet")
            complete = '{"rows": [{"ticker": "PEP"}], "unavailable": {}}'
            self.assertEqual(run(*args, stdin=complete).returncode, 0)
            before = state.read_bytes()
            for rows in ([], [{"ticker": "NUE"}]):
                missing = {"PEP": "no price"}
                partial = run(*args, stdin=json.dumps({"rows": rows, "unavailable": missing}))
                self.assertEqual(partial.returncode, 2)
                report = json.loads(partial.stdout)
                self.assertEqual(report["unavailable"], missing)
                self.assertEqual(report["new"], rows)
                self.assertEqual(state.read_bytes(), before)
            recovered = run(*args, stdin=complete)
            self.assertEqual((recovered.returncode, recovered.stdout), (0, ""))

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


ISM = FIXTURES / "ism"
DEC2 = json.loads((ISM / "dec2-expected.json").read_text()) if ISM.exists() else {}


def ism_html(name, kind):
    html = (ISM / name).read_text()
    return ism_report.parse_report(html, kind, ism_report.canonical_url(html))


class IsmReport(unittest.TestCase):
    """Recorded PR Newswire releases parse to the lists rocket's Dec 2 run used."""
    DEC1_CLOSE = ism_report.decision_time("2026-12-01")

    def test_dec2_reports_match_rocket(self):
        for kind, name in (("manufacturing", "manufacturing-2026-11.html"), ("services", "services-2026-10.html")):
            got, want = ism_html(name, kind), DEC2["reports"][kind]
            self.assertEqual((got["report_month"], got["pmi"], got["source_url"]),
                             (want["report_month"], want["pmi"], want["source_url"]), kind)
            self.assertEqual(got["expanding"], want["expanding"], kind)
            self.assertEqual(got["contracting"], want["contracting"], kind)

    def test_row_is_current_labeled_publisher_and_ranked(self):
        row = ism_report.report_row(ism_html("manufacturing-2026-11.html", "manufacturing"), self.DEC1_CLOSE)
        self.assertEqual((row["release_status"], row["status"], row["source"]), ("CURRENT", "VALID", "publisher"))
        self.assertEqual(row["publication_date"], "2026-12-01")
        self.assertEqual(row["expanding"][0], {"rank": 1, "industry": "transportation equipment"})

    def test_services_month_follows_the_third_business_day(self):
        nov = ism_html("services-2026-11.html", "services")
        self.assertEqual(nov["pmi"], 55.8)
        self.assertEqual(ism_report.report_row(nov, self.DEC1_CLOSE)["status"], "UNPUBLISHED")
        self.assertEqual(ism_report.report_row(nov, ism_report.decision_time("2026-12-03"))["status"], "VALID")
        october = ism_report.report_row(ism_html("services-2026-10.html", "services"), ism_report.decision_time("2026-12-03"))
        self.assertEqual(october["status"], "STALE")

    def test_wrong_report_type_is_rejected(self):
        html = (ISM / "services-2026-10.html").read_text()
        with self.assertRaises(ValueError):
            ism_report.parse_report(html, "manufacturing", "https://example.invalid/report")

    def test_official_roundup_is_labeled_official(self):
        parsed = {"kind": "manufacturing", "report_month": "November 2026", "pmi": 55.4, "expanding": ["machinery"],
                  "contracting": [], "source_url": "https://www.ismworld.org/x/roundup-november-2026-manufacturing/"}
        row = ism_report.report_row(parsed, self.DEC1_CLOSE)
        self.assertEqual(row["source"], "official")
        self.assertIn("official", row["pmi_source"])


class EdgarTtm(unittest.TestCase):
    """Slim Dec 2 companyfacts (EPS tags only) reproduce rocket's TTM and P/E."""

    def facts(self, ticker):
        ciks = edgar_eps.cik_map(json.loads((ISM / "companyfacts/company_tickers.json").read_text()))
        return json.loads((ISM / f"companyfacts/CIK{ciks[ticker]:010d}.json").read_text())

    def test_pep_ttm_growth_is_positive_while_fy_is_negative(self):
        out = edgar_eps.fundamentals(self.facts("PEP"), date(2026, 12, 1), 142.665)
        self.assertEqual(out["rows"][-1]["growth_pct"], -13.7)
        self.assertAlmostEqual(out["ttm"]["eps_ttm"], 7.95)
        self.assertAlmostEqual(out["ttm"]["eps_growth"], 0.5114, places=4)
        self.assertEqual(out["ttm"]["eps_window"], "TTM")
        self.assertAlmostEqual(out["pe_ttm"], 17.9453, places=4)

    def test_every_researched_name_matches_rocket(self):
        prices = json.loads((ISM / "prices.json").read_text())
        for want in DEC2["candidates"]:
            if want["eps_ttm"] is None:
                continue
            out = edgar_eps.fundamentals(self.facts(want["ticker"]), date(2026, 12, 1), prices[want["ticker"]])
            self.assertEqual((out["ttm"]["eps_ttm"], out["ttm"]["eps_growth"], out["pe_ttm"]),
                             (want["eps_ttm"], want["eps_growth"], want["pe_ttm"]), want["ticker"])

    def test_negative_eps_has_no_pe_and_filings_after_cutoff_are_ignored(self):
        self.assertIsNone(edgar_eps.pe_ttm(-1.98, 11.88))
        self.assertIsNone(edgar_eps.pe_ttm(7.95, None))
        self.assertIsNone(edgar_eps.ttm_eps(self.facts("PEP"), date(2021, 1, 1)))

    def test_cache_wrapper_is_unwrapped(self):
        raw = {"cik": 1}
        self.assertIs(edgar_eps.unwrap({"day": "2026-12-02", "retrieved_at": "x", "payload": raw}), raw)
        self.assertIs(edgar_eps.unwrap(raw), raw)


class IsmMapping(unittest.TestCase):
    EXPOSURE = json.loads(ism_run.EXPOSURE.read_text())

    def reports(self):
        now = ism_report.decision_time("2026-12-01")
        return {"manufacturing": ism_report.report_row(ism_html("manufacturing-2026-11.html", "manufacturing"), now),
                "services": ism_report.report_row(ism_html("services-2026-10.html", "services"), now)}

    def test_expanding_is_long_contracting_is_short_and_unmapped_listed(self):
        rows, unmapped = ism_run.seeds(self.reports(), self.EXPOSURE)
        self.assertEqual([(r["ticker"], r["direction"]) for r in rows][:2], [("F", "long"), ("TXN", "long")])
        self.assertEqual({r["ticker"] for r in rows if r["direction"] == "short"}, {"VLO", "WY"})
        self.assertEqual([u["industry"] for u in unmapped], DEC2["unmapped_industries"])

    def test_report_that_is_not_current_maps_nothing(self):
        reports = self.reports()
        reports["services"]["release_status"] = "STALE"
        rows, _ = ism_run.seeds(reports, self.EXPOSURE)
        self.assertFalse({"UPS", "GOOGL", "WMT", "JPM"} & {r["ticker"] for r in rows})


class IsmClassify(unittest.TestCase):
    SEED = {"ticker": "X", "industry": "machinery", "direction": "long"}
    LEVELS = {"status": "WATCH", "note": "wait", "as_of": "2026-12-01", "close": 10.0, "zone": [9.0, 9.2],
              "buy_close": 9.18, "invalidation": 8.7, "distance_to_zone_pct": 8.7, "atr14": 0.2, "unit_clamped": False}

    def research(self, growth, pe, levels=LEVELS):
        return {"fundamentals": {"ttm": {"eps_growth": growth, "eps_ttm": 1.0}, "pe_ttm": pe},
                "price": 10.0, "price_basis": "provided", "levels": levels}

    def test_gate_bounds(self):
        self.assertEqual(ism_run.classify(self.SEED, self.research(0.0, 40.0))["classification"], "WATCH")
        self.assertEqual(ism_run.classify(self.SEED, self.research(-0.01, 20.0))["classification"], "NOT_INTERESTING")
        self.assertEqual(ism_run.classify(self.SEED, self.research(0.2, 40.01))["classification"], "NOT_INTERESTING")

    def test_missing_inputs_need_review_before_the_gate(self):
        row = ism_run.classify(self.SEED, self.research(-2.7, None))
        self.assertEqual((row["classification"], row["missing"]), ("NEEDS_REVIEW", ["EPS growth and valuation"]))
        row = ism_run.classify(self.SEED, {"errors": ["yahoo: down"]})
        self.assertEqual(row["missing"], ["current market evidence", "current fundamentals", "EPS growth and valuation"])

    def test_short_is_input_only(self):
        row = ism_run.classify({**self.SEED, "direction": "short"}, {})
        self.assertEqual((row["classification"], row["fundamentals"]), ("SHORT_INPUT", None))


class IsmRunDec2(unittest.TestCase):
    """End to end on recorded inputs: same classes, handoff and levels as rocket's Dec 2 run."""

    @classmethod
    def setUpClass(cls):
        cls.proc = run("ism_run.py", "--as-of", "2026-12-01",
                       "--manufacturing-html", str(ISM / "manufacturing-2026-11.html"),
                       "--services-html", str(ISM / "services-2026-10.html"),
                       "--companyfacts-dir", str(ISM / "companyfacts"), "--charts-dir", str(ISM / "charts"),
                       "--prices", str(ISM / "prices.json"))
        cls.out = json.loads(cls.proc.stdout)

    def test_exit_and_status(self):
        self.assertEqual(self.proc.returncode, 0, self.proc.stderr)
        self.assertEqual((self.out["status"], self.out["operational"]), ("ACTION_REQUIRED", "PARTIAL"))
        self.assertEqual(self.out["upstream_failures"], [])

    def test_classifications(self):
        self.assertEqual([(c["ticker"], c["industry"], c["classification"]) for c in self.out["candidates"]],
                         [(c["ticker"], c["industry"], c["classification"]) for c in DEC2["candidates"]])
        self.assertEqual(self.out["handoff"], ["TXN", "CAT", "NUE", "PEP", "GOOGL", "JPM"])
        self.assertEqual(self.out["missing_research"], ["F: EPS growth and valuation", "DOW: EPS growth and valuation"])

    def test_watch_levels_to_the_cent(self):
        got = {c["ticker"]: {k: c["levels"][k] for k in ("zone", "buy_close", "invalidation", "close")}
               for c in self.out["candidates"] if c["levels"]}
        self.assertEqual(got, DEC2["handoff_levels"])

    def test_missing_offline_file_is_input_error(self):
        p = run("ism_run.py", "--as-of", "2026-12-01",
                "--manufacturing-html", str(ISM / "manufacturing-2026-11.html"),
                "--services-html", str(ISM / "services-2026-10.html"),
                "--companyfacts-dir", str(ISM / "companyfacts"), "--charts-dir", str(ISM / "nope"),
                "--prices", str(ISM / "prices.json"))
        self.assertEqual(p.returncode, 1)
        self.assertEqual(json.loads(p.stdout)["status"], "INPUT_ERROR")


class Levels(unittest.TestCase):
    """The shared levels file: one writer path, the format zones.py reads, levels only."""

    @classmethod
    def setUpClass(cls):
        cls.ism = run("ism_run.py", "--as-of", "2026-12-01",
                      "--manufacturing-html", str(ISM / "manufacturing-2026-11.html"),
                      "--services-html", str(ISM / "services-2026-10.html"),
                      "--companyfacts-dir", str(ISM / "companyfacts"), "--charts-dir", str(ISM / "charts"),
                      "--prices", str(ISM / "prices.json")).stdout

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.file = self.dir / "nested" / "levels.json"

    def levels(self, *args, stdin=None):
        return run("levels.py", *args, stdin=stdin)

    def read(self):
        return json.loads(self.file.read_text())

    def test_set_show_remove_round_trip(self):
        p = self.levels("set", "pep", str(self.file), "--zone", "137.27", "140.48", "--stop", "132.45",
                        "--buy-close", "140.16", "--trim", "160", "--trim", "170", "--capped",
                        "--source", "porto", "--as-of", "2026-12-01")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.levels("set", "JPM", str(self.file), "--zone", "310.53", "317.91").returncode, 0)
        data = self.read()
        self.assertEqual(data["as_of"], "2026-12-01")
        pep = data["names"][0]
        self.assertEqual({k: pep[k] for k in ("ticker", "zone", "stop", "buy_close", "trims", "capped", "source")},
                         {"ticker": "PEP", "zone": [137.27, 140.48], "stop": 132.45, "buy_close": 140.16,
                          "trims": [160.0, 170.0], "capped": True, "source": "porto"})
        shown = json.loads(self.levels("show", str(self.file)).stdout)
        self.assertEqual(shown, data)
        self.assertIn("PEP", self.levels("show", str(self.file), "--table").stdout)
        self.assertEqual(self.levels("remove", "pep", str(self.file)).returncode, 0)
        self.assertEqual([n["ticker"] for n in self.read()["names"]], ["JPM"])
        self.assertEqual(self.levels("remove", "PEP", str(self.file)).returncode, 1)

    def test_default_file_comes_from_env(self):
        env = {**os.environ, "PANA_LEVELS": str(self.file)}
        p = subprocess.run([sys.executable, str(SCRIPTS / "levels.py"), "set", "NUE", "--zone", "239.62", "246.81"],
                           capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.read()["names"][0]["ticker"], "NUE")

    def test_merge_ism_lands_dec2_watch_levels_and_keeps_trims(self):
        self.levels("set", "PEP", str(self.file), "--zone", "1", "2", "--trim", "160", "--capped",
                    "--as-of", "2026-11-20")
        self.levels("set", "MSFT", str(self.file), "--zone", "470", "488", "--capped", "--as-of", "2026-11-20")
        p = self.levels("merge-ism", "-", str(self.file), stdin=self.ism)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["merged"], ["TXN", "CAT", "NUE", "PEP", "GOOGL", "JPM"])
        data = self.read()
        self.assertEqual(data["as_of"], "2026-12-01")
        by = {n["ticker"]: n for n in data["names"]}
        self.assertEqual([n["ticker"] for n in data["names"]][:2], ["PEP", "MSFT"])
        self.assertEqual(by["MSFT"]["zone"], [470.0, 488.0])  # not in ISM output: untouched
        self.assertEqual((by["PEP"]["trims"], by["PEP"]["capped"]), ([160.0], True))
        for t, lv in DEC2["handoff_levels"].items():
            self.assertEqual((by[t]["zone"], by[t]["buy_close"], by[t]["stop"]),
                             (lv["zone"], lv["buy_close"], lv["invalidation"]), t)
        self.assertEqual(by["PEP"]["source"], "ism November 2026")
        self.assertEqual(by["GOOGL"]["source"], "ism October 2026")
        again = self.levels("merge-ism", "-", str(self.file), stdin=self.ism)
        self.assertEqual(again.returncode, 0)
        self.assertEqual([n["ticker"] for n in self.read()["names"]], [n["ticker"] for n in data["names"]])

    def test_merge_ism_with_upstream_failures_exits_2(self):
        ism = {**json.loads(self.ism), "upstream_failures": ["JPM yahoo: down"]}
        p = self.levels("merge-ism", "-", str(self.file), stdin=json.dumps(ism))
        self.assertEqual(p.returncode, 2)
        self.assertEqual(len(self.read()["names"]), 6)
        self.assertEqual(self.levels("merge-ism", "-", str(self.file), stdin='{"status": "INPUT_ERROR"}').returncode, 1)

    def test_validate_rejects_bad_zone_and_holdings(self):
        ok = {"ticker": "PEP", "zone": [137.27, 140.48]}
        cases = {
            "zone low 140.48 must be below high 137.27": [{"ticker": "PEP", "zone": [140.48, 137.27]}],
            "unknown key 'shares'": [{**ok, "shares": 3}],
            "unknown key 'cost_basis'": [{**ok, "cost_basis": 139.0}],
            "duplicate ticker": [ok, ok],
            "ticker must be a non-empty uppercase string": [{**ok, "ticker": "pep"}],
            "capped must be true or false": [{**ok, "capped": "yes"}],
        }
        for message, names in cases.items():
            self.assertIn(message, "\n".join(levels.validate({"as_of": "2026-12-01", "names": names})))
        self.assertIn("unknown top-level key 'wallet'",
                      levels.validate({"as_of": "2026-12-01", "names": [], "wallet": "x"})[0])
        self.file.parent.mkdir()
        self.file.write_text(json.dumps({"as_of": "2026-12-01", "names": [{**ok, "account": "x"}]}))
        p = self.levels("validate", str(self.file))
        self.assertEqual(p.returncode, 1)
        self.assertIn("unknown key 'account'", p.stderr)
        self.assertEqual(self.levels("set", "JPM", str(self.file), "--zone", "1", "2").returncode, 1)
        self.assertEqual(self.levels("set", "JPM", str(self.dir / "x.json"), "--zone", "2", "1").returncode, 1)
        self.assertFalse((self.dir / "x.json").exists())

    def test_write_keeps_one_deep_bak(self):
        self.levels("set", "PEP", str(self.file), "--zone", "1", "2")
        self.assertFalse(Path(str(self.file) + ".bak").exists())
        self.levels("set", "JPM", str(self.file), "--zone", "3", "4")
        self.levels("set", "NUE", str(self.file), "--zone", "5", "6")
        bak = json.loads(Path(str(self.file) + ".bak").read_text())
        self.assertEqual([n["ticker"] for n in bak["names"]], ["PEP", "JPM"])
        self.assertEqual(sorted(p.name for p in self.file.parent.iterdir()), ["levels.json", "levels.json.bak"])

    def test_zones_reads_a_levels_py_file(self):
        self.levels("merge-ism", "-", str(self.file), stdin=self.ism)
        self.assertEqual(self.read()["as_of"], "2026-12-01")  # a new file takes the levels date
        self.levels("set", "MSFT", str(self.file), "--zone", "470", "488", "--capped", "--source", "porto")
        prices = self.dir / "prices.json"
        prices.write_text(json.dumps({"PEP": {"price": 139.0, "ref_close": 138.0},
                                      "MSFT": {"price": 478.41, "ref_close": 475.46}}))
        p = run("zones.py", str(self.file), "--mode", "live", "--prices", str(prices))
        self.assertEqual(p.returncode, 2)  # names without a price are reported unavailable
        rows = {r["ticker"]: r for r in json.loads(p.stdout)["rows"]}
        self.assertEqual(rows["PEP"]["alerts"], ["BUY_THIRD"])
        self.assertEqual(rows["MSFT"]["alerts"], [])  # capped survives the round trip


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


class Disclosures(unittest.TestCase):
    """Replays the 2026-12-03 House, OGE and Open Cabinet responses (Open Cabinet sliced to
    149 of 32,479 rows, every 278-T kept). rocket-expected.json is rocket's own providers on
    the same files, per scenario. FMP latest is Nancy's public 2026-12-02 and 12-03 pulls."""

    DIR = FIXTURES / "disclosures"
    NOW = "2026-12-03T16:00:00+00:00"
    STALE_NOW = "2026-12-18T16:00:00+00:00"
    DROPPED = "Donald-J-Trump-11.01.2026-278T"

    @classmethod
    def setUpClass(cls):
        cls.expected = json.loads((cls.DIR / "rocket-expected.json").read_text())

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.seen = self.tmp / "seen.json"

    def fixtures(self, drop=(), payload=None, fmp_from=None):
        folder = self.tmp / f"fx{len(list(self.tmp.iterdir()))}"
        folder.mkdir()
        for f in self.DIR.iterdir():
            if f.is_file() and f.name not in drop:
                (folder / f.name).write_bytes(f.read_bytes())
        if payload is not None:
            (folder / "open-cabinet.json").write_text(json.dumps(payload))
        for f in (fmp_from.iterdir() if fmp_from else ()):
            (folder / f.name).write_bytes(f.read_bytes())
        return folder

    def scan(self, folder=None, *args, now=NOW, fmp_key=None):
        env = {k: v for k, v in os.environ.items() if k != "FMP_API_KEY"}
        if fmp_key:
            env["FMP_API_KEY"] = fmp_key
        p = subprocess.run([sys.executable, str(SCRIPTS / "disclosures.py"), "--fixtures", str(folder or self.DIR),
                            "--now", now, "--seen", str(self.seen), *args],
                           capture_output=True, text=True, timeout=60, env=env)
        return p.returncode, json.loads(p.stdout) if p.stdout else None

    def without_dropped_document(self):
        payload = json.loads((self.DIR / "open-cabinet.json").read_text())
        trump = payload["officials"][-1]
        trump["transactions"] = [t for t in trump["transactions"] if self.DROPPED not in t["sourceUrl"]]
        trump["transactionCount"] = len(trump["transactions"])
        return payload

    def assert_matches_rocket(self, out, scenario):
        want = self.expected[scenario]
        cov = out["open_cabinet"]["coverage"]
        self.assertEqual(sorted(f["source_url"] for f in out["house"]["filings"]), want["house_urls"])
        self.assertEqual(sorted([f["source_url"], f["index_added_at"]] for f in out["oge"]["filings"]), want["oge"])
        self.assertEqual(out["provider_status"]["open_cabinet"]["status"], want["open_cabinet_status"])
        self.assertEqual((cov["exported_at"], cov["status"], cov["export_lag_days"]),
                         (want["exported_at"], want["coverage_status"], want["export_lag_days"]))
        self.assertEqual(sorted(r["source_url"] for r in cov["uncovered_filings"]), want["uncovered"])
        self.assertEqual(sorted({r["status"] for r in cov["uncovered_filings"]}), want["uncovered_status"])
        self.assertEqual(out["open_cabinet"]["transaction_records"], want["transaction_records"])
        self.assertEqual(out["open_cabinet"]["common_stock_records"], want["eligible_records"])

    def test_parsers_on_recorded_pages(self):
        self.assertEqual(disclosures.discover_oge_api_url((self.DIR / "oge-index.html").read_text()),
                         "https://extapps2.oge.gov/201/Presiden.nsf/API.xsp/v3/rest")
        rows = disclosures.parse_house_results((self.DIR / "house-2026.html").read_text(), "Nancy Pelosi", 2026)
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[0]["subject"], "Pelosi, Hon.. Nancy")
        self.assertTrue(all(r["source_url"].startswith("https://disclosures-clerk.house.gov/public_disc/") for r in rows))
        with self.assertRaises(disclosures.SourceError):
            disclosures.parse_house_results("<html>maintenance</html>", "Nancy Pelosi", 2026)
        page = disclosures.oge_page((self.DIR / "oge-page-0.json").read_bytes())
        self.assertEqual(len(disclosures.parse_oge_rows(page, "Donald Trump")), 24)
        page["data"][0]["name"] = "Someone, Else"
        with self.assertRaises(disclosures.SourceError) as err:
            disclosures.parse_oge_rows(page, "Donald Trump")
        self.assertEqual(err.exception.reason, "oge_subject_filter_ignored")

    def test_first_run_matches_rocket_and_second_run_is_quiet(self):
        code, first = self.scan()
        self.assertEqual(code, 0)
        self.assert_matches_rocket(first, "base")
        self.assertEqual((first["research_result"], first["operational"]), ("NEW_RECORDS", "HEALTHY"))
        self.assertEqual(first["new_counts"], {"house": 15, "oge": 24, "open_cabinet_documents": 22})
        code, second = self.scan()
        self.assertEqual(code, 0)
        self.assertEqual((second["research_result"], second["operational"]), ("NO_NEW_RECORDS", "HEALTHY"))
        self.assertEqual(second["new_counts"], {"house": 0, "oge": 0, "open_cabinet_documents": 0})

    def test_missing_fmp_key_is_optional(self):
        code, out = self.scan()
        self.assertEqual(code, 0)
        self.assertEqual(out["provider_status"]["fmp_latest"],
                         {"status": "UNAVAILABLE", "failure_kind": "NotConfigured", "family": "secondary", "optional": True})
        self.assertNotIn("fmp_latest", out["new_counts"])

    def test_fmp_latest_new_vs_yesterday_and_rate_limit(self):
        self.scan(self.fixtures(drop=("fmp-house-latest.json", "fmp-senate-latest.json"),
                                fmp_from=self.DIR / "fmp-2026-12-02"), fmp_key="test-key")
        code, out = self.scan(fmp_key="test-key")
        self.assertEqual(code, 0)
        self.assertEqual(out["provider_status"]["fmp_latest"]["rows"], 50)
        self.assertEqual(out["new_counts"]["fmp_latest"], 34)  # distinct keys absent on 12-02: 25 house, 9 senate
        self.assertNotIn("test-key", json.dumps(out))
        bonds = [r for r in out["fmp_latest"]["rows"] if r["asset_type"] in ("Corporate Bond", "Municipal Security")]
        self.assertTrue(bonds and not any(r["is_stock"] for r in bonds))
        limited = self.fixtures()
        (limited / "fmp-house-latest.json").write_bytes((self.DIR / "fmp-limit-reach.json").read_bytes())
        before = json.loads(self.seen.read_text())["fmp_latest"]
        code, out = self.scan(limited, fmp_key="test-key")
        self.assertEqual(code, 0)
        self.assertEqual(out["provider_status"]["fmp_latest"]["failure_kind"], "RateLimit")
        self.assertEqual(json.loads(self.seen.read_text())["fmp_latest"], before)

    def test_stale_export_is_oc_stale_and_does_not_fail(self):
        code, out = self.scan(now=self.STALE_NOW)
        self.assertEqual(code, 0)
        self.assert_matches_rocket(out, "stale")
        self.assertEqual(out["operational"], "HEALTHY")
        self.assertTrue(out["open_cabinet"]["coverage"]["needs_pdf_read"])
        self.assertEqual(out["open_cabinet"]["new_documents"], [])

    def test_missing_document_rows_and_lagging_export(self):
        code, out = self.scan(self.fixtures(payload=self.without_dropped_document()), "--dry-run")
        self.assertEqual(code, 0)
        self.assert_matches_rocket(out, "missing")
        lagging = self.without_dropped_document()
        lagging["exportedAt"] = "2026-11-18T12:00:00.000Z"
        code, out = self.scan(self.fixtures(payload=lagging), "--dry-run")
        self.assertEqual(code, 0)
        self.assert_matches_rocket(out, "lagging")

    def test_bonds_funds_and_notes_are_never_common_stock(self):
        self.assertEqual(disclosures.instrument_class(
            {"description": "B/E PTC 5.00 % Due 2030", "instrumentType": None, "resolvedTicker": None}), "municipal_bond")
        self.assertEqual(disclosures.instrument_class(
            {"description": "PTC INC", "instrumentType": None, "resolvedTicker": None}), "unresolved")
        self.assertEqual(disclosures.instrument_class(
            {"description": "AES CORP", "instrumentType": "common_stock", "resolvedTicker": "AES",
             "resolutionTier": "T1 name unconfirmed", "verificationState": "checked"}), "common_stock_needs_review")
        _, out = self.scan()
        classes = {}
        for doc in out["open_cabinet"]["new_documents"]:
            for cls, types in doc["by_class"].items():
                classes[cls] = classes.get(cls, 0) + sum(types.values())
            for buy in doc["common_stock_purchases"]:
                self.assertRegex(buy["ticker"], r"^[A-Z][A-Z0-9.\-]{0,9}$")
        self.assertEqual(classes["common_stock"], 19)
        for kind in ("municipal_bond", "corporate_note", "etf", "mutual_fund", "treasury"):
            self.assertIn(kind, classes)

    def test_official_outage_exits_2_and_keeps_seen_state(self):
        self.scan()
        before = json.loads(self.seen.read_text())["oge"]
        code, out = self.scan(self.fixtures(drop=("oge-index.html",)))
        self.assertEqual(code, 2)
        self.assertEqual((out["research_result"], out["operational"]), ("PROVIDER_FAILURE", "PARTIAL"))
        self.assertEqual(out["provider_status"]["oge"], {"status": "UNAVAILABLE", "reason": "fixture_missing", "family": "official"})
        self.assertEqual(json.loads(self.seen.read_text())["oge"], before)
        code, out = self.scan()
        self.assertEqual((code, out["research_result"]), (0, "NO_NEW_RECORDS"))

    def test_unknown_person_is_bad_input(self):
        code, out = self.scan(None, "--person", "Someone Else")
        self.assertEqual((code, out), (1, None))


class CavaFeed(unittest.TestCase):
    DIR = FIXTURES / "cava"
    KEY = "sd-test-key-do-not-print"
    NOW = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)

    def cli(self, *args, key=None):
        env = {k: v for k, v in os.environ.items() if k != "SUPADATA_API_KEY"}
        if key:
            env["SUPADATA_API_KEY"] = key
        p = subprocess.run([sys.executable, str(SCRIPTS / "cava_feed.py"), *args],
                           capture_output=True, text=True, timeout=30, env=env)
        return p.returncode, (json.loads(p.stdout) if p.stdout.strip() else None), p

    def in_process(self, argv, key, rss_error=None, supadata=None):
        """Run main() with RSS failing and Supadata answered by supadata(url) -> payload."""
        sent = []

        def fake_json(url, headers=None, **kw):
            sent.append(headers)
            return supadata(url)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"SUPADATA_API_KEY": key} if key else {}, clear=False), \
                mock.patch.object(cava_feed, "http_get", side_effect=rss_error or Upstream("rss down", 503)), \
                mock.patch.object(cava_feed, "http_json", side_effect=fake_json), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            if not key:
                os.environ.pop("SUPADATA_API_KEY", None)
            code = cava_feed.main(argv)
        return code, json.loads(out.getvalue()), out.getvalue() + err.getvalue(), sent

    def metadata(self, **override):
        m = json.loads((self.DIR / "metadata.json").read_text())
        rows = {r["id"]: r for r in m["videos"]}
        for vid, patch in override.items():
            rows[vid] = {**rows[vid], **patch}

        def answer(url):
            if "/channel/videos" in url:
                return m["channel_videos"]
            return rows[url.split("id=")[1]]
        return answer

    def test_rss_parses_newest_first_and_skips_incomplete_entries(self):
        videos = cava_feed.parse_rss((self.DIR / "feed.xml").read_text())
        self.assertEqual([v["id"] for v in videos], ["EupAFEXwvNs", "UkGJ0KYHubA", "e9_vjyor-ro"])
        self.assertEqual(videos[0], {"id": "EupAFEXwvNs", "title": "Trump nos Avisará Cuándo Invertir. José Luis Cava",
                                     "published": "2026-12-03T10:53:13+00:00",
                                     "url": "https://www.youtube.com/watch?v=EupAFEXwvNs", "source": "youtube.rss"})

    def test_since_is_strictly_after_and_limit_applies_after_it(self):
        feed = str(self.DIR / "feed.xml")
        code, out, _ = self.cli("list", "--rss-file", feed, "--since", "2026-12-02T20:40:27Z")
        self.assertEqual((code, out["status"], [v["id"] for v in out["videos"]]), (0, "OK", ["EupAFEXwvNs"]))
        code, out, _ = self.cli("list", "--rss-file", feed, "--since", "2026-12-01", "--limit", "2")
        self.assertEqual([v["id"] for v in out["videos"]], ["EupAFEXwvNs", "UkGJ0KYHubA"])
        code, out, _ = self.cli("list", "--rss-file", feed, "--since", "2026-12-03T10:53:13+00:00")
        self.assertEqual((code, out["status"], out["videos"]), (0, "NO_NEW_VIDEOS", []))

    def test_bad_inputs_exit_1(self):
        self.assertEqual(self.cli("list", "--rss-file", str(self.DIR / "metadata.json"))[0], 1)
        self.assertEqual(self.cli("list", "--rss-file", str(self.DIR / "feed.xml"), "--since", "yesterday")[0], 1)
        self.assertEqual(self.cli("transcript", "not-a-video-id")[0], 1)

    def test_metadata_identity_checks(self):
        m = json.loads((self.DIR / "metadata.json").read_text())
        ids, rows = m["channel_videos"]["videoIds"], m["videos"]
        videos = cava_feed.videos_from_metadata(ids, rows, self.NOW)
        self.assertEqual([v["id"] for v in videos], ["EupAFEXwvNs", "UkGJ0KYHubA"])  # live stream dropped
        bad = [{"channel": {"id": "UCsomeoneElse000000000000"}}, {"id": "otherVideo1"},
               {"uploadDate": "2026-12-04T10:00:00Z"}, {"uploadDate": None}]
        for patch in bad:
            with self.subTest(patch=patch), self.assertRaises(Upstream):
                cava_feed.videos_from_metadata(ids, [{**rows[0], **patch}, *rows[1:]], self.NOW)

    def test_fallback_runs_only_with_key_and_rejects_mismatch(self):
        code, out, text, sent = self.in_process(["list"], self.KEY, supadata=self.metadata())
        self.assertEqual((code, out["status"], out["source"]), (0, "OK", "supadata.metadata"))
        self.assertEqual([v["source"] for v in out["videos"]], ["supadata.metadata"] * 2)
        self.assertEqual(out["unavailable"][0]["source"], "youtube.rss")
        self.assertEqual(sent[0]["x-api-key"], self.KEY)
        self.assertNotIn(self.KEY, text)

        code, out, text, _ = self.in_process(
            ["list"], self.KEY, supadata=self.metadata(UkGJ0KYHubA={"channel": {"id": "UCimpostor"}}))
        self.assertEqual((code, out["status"], out["videos"]), (2, "UPSTREAM_UNAVAILABLE", []))
        self.assertIn("identity mismatch", out["unavailable"][1]["error"])
        self.assertNotIn(self.KEY, text)

        code, out, _, sent = self.in_process(["list"], None, supadata=self.metadata())
        self.assertEqual((code, out["status"], sent), (2, "UPSTREAM_UNAVAILABLE", []))
        self.assertIn("NotConfigured", out["unavailable"][1]["error"])

    def test_missing_key_is_exit_2_not_an_empty_success(self):
        code, out, p = self.cli("transcript", "EupAFEXwvNs")
        self.assertEqual((code, out["status"]), (2, "TRANSCRIPT_UNAVAILABLE"))
        self.assertIn("SUPADATA_API_KEY is not set", out["reason"])
        self.assertNotIn("text", out)

    def test_transcript_ready_and_async_job(self):
        code, out, _ = self.cli("transcript", "EupAFEXwvNs", "--transcript-file", str(self.DIR / "transcript-ready.json"))
        self.assertEqual(code, 0)
        self.assertEqual({k: out[k] for k in ("video_id", "language", "source")},
                         {"video_id": "EupAFEXwvNs", "language": "es", "source": "supadata"})
        self.assertIn("reloj corto", out["text"])
        self.assertIn("retrieved_at", out)
        code, out, _ = self.cli("transcript", "EupAFEXwvNs", "--transcript-file", str(self.DIR / "transcript-job.json"))
        self.assertEqual((code, out["text"]), (0, "Buenos días. El reloj largo es bajista."))
        code, out, _ = self.cli("transcript", "EupAFEXwvNs", "--transcript-file", str(self.DIR / "transcript-failed.json"))
        self.assertEqual((code, out["status"]), (2, "TRANSCRIPT_UNAVAILABLE"))
        self.assertIn("ended failed", out["reason"])

    def test_polling_gives_up_after_four_checks(self):
        calls, sleeps = [], []

        def get(path, params):
            calls.append((path, params))
            return {"jobId": "j1"} if len(calls) == 1 else {"status": "active"}
        with self.assertRaises(cava_feed.TranscriptUnavailable) as ctx:
            cava_feed.fetch_transcript("EupAFEXwvNs", "es", get, sleep=sleeps.append)
        self.assertEqual([c[0] for c in calls], ["transcript"] + ["transcript/j1"] * 4)
        self.assertEqual(calls[0][1]["lang"], "es")
        self.assertEqual(sleeps, [2.0, 2.0, 2.0])
        self.assertIn("not ready after 4 checks", str(ctx.exception))

    def test_live_transcript_failure_never_prints_the_key(self):
        def supadata(url):
            if url.endswith("/transcript/j1"):
                raise Upstream(url.split("?")[0] + ": HTTPError: 500", 500)
            return {"jobId": "j1"}
        code, out, text, sent = self.in_process(["transcript", "EupAFEXwvNs"], self.KEY, supadata=supadata)
        self.assertEqual((code, out["status"]), (2, "TRANSCRIPT_UNAVAILABLE"))
        self.assertEqual(sent[0]["x-api-key"], self.KEY)
        self.assertNotIn(self.KEY, text)


class HelpFlags(unittest.TestCase):
    def test_every_script_has_help(self):
        scripts = sorted(p.name for p in SCRIPTS.glob("*.py") if not p.name.startswith("_"))
        self.assertIn("levels.py", scripts)
        self.assertNotIn("_common.py", scripts)
        for s in scripts:
            with self.subTest(script=s):
                p = run(s, "--help")
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertIn("usage", p.stdout)


if __name__ == "__main__":
    unittest.main()
