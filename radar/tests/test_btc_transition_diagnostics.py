from __future__ import annotations

import sys
import unittest
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from crt_radar.btc_transition_diagnostics import (
    BAR_MS, SPOT_KLINES,
    blocked_transition_diagnostic,
    build_transition_diagnostic_case,
    fetch_live_transition_bundle,
    run_live_btc_transition_diagnostics,
    summarize_transition_bundle,
    evaluate_transition_mechanisms,
    not_requested_transition_diagnostic,
)


class BtcTransitionDiagnosticsTests(unittest.TestCase):
    def test_2026_08_19_golden_replay_supports_absorption_without_bull_confirmation(self):
        summaries = {
            "impulse_window": {
                "oi_change_pct": -2.40,
            },
            "recent_60m": {
                "oi_change_pct": 1.891,
                "premium_mean_bp": -1.948,
                "spot_buy_share_pct": 56.24,
                "spot_cvd_proxy_usd": 41_600_000.0,
                "price_change_pct": 0.879,
            },
        }
        liquidation = {
            "state": "VALID",
            "time_resolution": "EVENT_WINDOW",
            "short_liquidation_usd": 142_333_169.57,
            "long_liquidation_usd": 3_187_249.39,
            "short_share_pct": 97.81,
        }

        result = evaluate_transition_mechanisms(
            summaries,
            funding_latest_bp=-1.0,
            liquidation_context=liquidation,
        )

        # Retained golden summary lacks impulse price; do not fabricate it.
        self.assertEqual(result["short_squeeze"], "PLAUSIBLE")
        self.assertEqual(result["long_fomo_rebuild"], "NOT_SUPPORTED")
        self.assertEqual(result["spot_demand_absorption"], "SUPPORTED")
        self.assertEqual(result["spot_demand_persistence"], "NOT_YET_CONFIRMED")
        self.assertEqual(result["leverage_quality"], "CONSTRUCTIVE")
        self.assertIsNone(result["machine_regime_judgment"])
        self.assertFalse(result["machine_may_confirm_bull_transition"])
        self.assertTrue(result["analyst_judgment_required"])

    def test_positive_oi_positive_premium_positive_funding_flags_long_fomo(self):
        summaries = {
            "impulse_window": {"oi_change_pct": 0.2},
            "recent_60m": {
                "oi_change_pct": 2.0,
                "premium_mean_bp": 3.0,
                "spot_buy_share_pct": 49.0,
                "spot_cvd_proxy_usd": -1_000_000.0,
            },
        }
        result = evaluate_transition_mechanisms(
            summaries,
            funding_latest_bp=2.0,
            liquidation_context=None,
        )
        self.assertEqual(result["long_fomo_rebuild"], "SUPPORTED")
        self.assertEqual(result["spot_demand_absorption"], "INCONCLUSIVE")
        self.assertEqual(result["leverage_quality"], "CAUTION")

    def test_nonpositive_cvd_does_not_disprove_passive_absorption(self):
        for cvd in (-1_000_000.0, 0.0, None):
            with self.subTest(cvd=cvd):
                summaries = {"recent_60m": {
                    "oi_change_pct": 1.0,
                    "premium_mean_bp": -1.0,
                    "spot_buy_share_pct": 49.0,
                    "spot_cvd_proxy_usd": cvd,
                }}
                original = deepcopy(summaries)
                result = evaluate_transition_mechanisms(
                    summaries, funding_latest_bp=-1.0,
                )
                self.assertEqual(result["spot_demand_absorption"], "INCONCLUSIVE")
                semantics = result["spot_demand_absorption_semantics"]
                self.assertEqual(semantics["scope"], "AGGRESSIVE_BUYING_COMBINATION_ONLY")
                self.assertEqual(semantics["passive_absorption"], "NOT_EVALUATED")
                self.assertEqual(semantics["version"], "CRT_SPOT_DEMAND_ABSORPTION_V0.2")
                self.assertEqual(summaries, original)
                self.assertFalse(result["machine_may_confirm_bull_transition"])

    def test_persistence_requires_both_half_hour_windows(self):
        summaries = {
            "impulse_window": {"oi_change_pct": -1.0},
            "recent_60m": {
                "oi_change_pct": 1.0,
                "premium_mean_bp": -1.0,
                "spot_buy_share_pct": 54.0,
                "spot_cvd_proxy_usd": 10_000_000.0,
            },
            "prior_30m": {
                "spot_buy_share_pct": 52.0,
                "spot_cvd_proxy_usd": 4_000_000.0,
            },
            "recent_30m": {
                "spot_buy_share_pct": 55.0,
                "spot_cvd_proxy_usd": 5_000_000.0,
            },
        }
        result = evaluate_transition_mechanisms(
            summaries,
            funding_latest_bp=-0.5,
            liquidation_context=None,
        )
        self.assertEqual(result["spot_demand_persistence"], "SUPPORTED")

    def _spot_fixture(self):
        cutoff = 1_800_000_000_000 + 1000
        last = cutoff // BAR_MS * BAR_MS - BAR_MS
        rows = []
        for i in range(23, -1, -1):
            start = last - i * BAR_MS
            row = [start, "100", "102", "99", "101", "10", start+BAR_MS-1,
                   "1000", 1, "4", "400"]
            rows.append(row)
        # Open bar must not affect the closed 60m window.
        rows.append([last+BAR_MS, "101", "200", "100", "199", "100",
                     last+2*BAR_MS-1, "90000", 100, "99", "89000"])
        return cutoff, rows

    def test_spot_evidence_survives_all_derivatives_http_451(self):
        from urllib.error import HTTPError
        cutoff, rows = self._spot_fixture()
        calls = []
        def getter(url):
            calls.append(url)
            if url.startswith(SPOT_KLINES):
                return rows
            raise HTTPError(url, 451, "restricted", None, None)
        result = run_live_btc_transition_diagnostics(
            wake={"state": "REANALYSIS_REQUESTED"}, liquidation_snapshot=None,
            now_ms=cutoff, http_json=getter)
        self.assertEqual(len(calls), 4)
        self.assertEqual(result["state"], "READY_FOR_ANALYST")
        self.assertEqual(result["data_health"]["state"], "PARTIAL_DIAGNOSTIC")
        self.assertEqual(len(result["data_health"]["source_failures"]), 3)
        self.assertTrue(all(x["http_status"] == 451 for x in result["data_health"]["source_failures"].values()))
        w = result["windows"]["recent_60m"]
        self.assertEqual(w["bars"], 12)
        self.assertEqual(w["spot_quote_volume"], 12000)
        self.assertEqual(w["spot_cvd_proxy_usd"], -2400)
        self.assertEqual(w["spot_buy_share_pct"], 40)
        self.assertIsNone(w["oi_change_pct"])
        self.assertIsNone(w["premium_mean_bp"])
        self.assertIsNone(result["funding_latest_bp"])
        m = result["mechanism_findings"]
        self.assertEqual(m["spot_sell_flow_price_response"]["state"],
                         "NET_SELL_FLOW_WITH_NONNEGATIVE_PRICE")
        self.assertFalse(m["spot_sell_flow_price_response"]["passive_absorption_confirmed"])
        self.assertEqual(m["short_squeeze"], "INCONCLUSIVE")
        self.assertEqual(m["spot_demand_absorption"], "INCONCLUSIVE")
        self.assertNotEqual(m["leverage_quality"], "CONSTRUCTIVE")
        self.assertFalse(m["machine_may_confirm_bull_transition"])
        self.assertFalse(result["gpt_handoff"]["machine_may_confirm_bull_transition"])
        self.assertEqual(result["action_output"], "NONE")

    def test_closed_grid_missing_duplicate_stale_or_invalid_spot_blocked(self):
        cutoff, rows = self._spot_fixture()
        for bad in (rows[:-4]+rows[-3:], rows+[rows[-3]], rows[:-2],
                    [*rows[:-2], [*rows[-2][:10], "2000"], rows[-1]]):
            with self.subTest(case=len(bad)):
                with self.assertRaises(ValueError):
                    summarize_transition_bundle({"as_of_ms": cutoff, "spot_klines_5m": bad})

    def test_derivative_gaps_and_future_funding_do_not_qualify_missing_values(self):
        cutoff, rows = self._spot_fixture()
        bundle = {"as_of_ms": cutoff, "spot_klines_5m": rows,
                  "oi_history_5m": [{"timestamp": row[0], "sumOpenInterest": "100"} for row in rows[:-3]],
                  "premium_klines_5m": [[row[0], 0, 0, 0, "-0.0001"] for row in rows],
                  "funding_history": [{"fundingTime": cutoff+1, "fundingRate": "0.002"}]}
        result = build_transition_diagnostic_case(bundle, wake={}, liquidation_snapshot={
            "quality_state": "VALID_FRESH", "windows": {"1h": {"short_liquidation_usd": 50}}})
        self.assertIsNone(result["windows"]["recent_60m"]["oi_change_pct"])
        self.assertAlmostEqual(result["windows"]["recent_60m"]["premium_mean_bp"], -1)
        self.assertIsNone(result["funding_latest_bp"])
        self.assertEqual(result["liquidation_context"]["state"], "BLOCKED")
        self.assertIsNone(result["liquidation_context"]["long_liquidation_usd"])

    def test_squeeze_requires_rising_impulse_and_event_scope(self):
        summary = {"impulse_window": {"oi_change_pct": -1, "price_change_pct": 1}}
        liq = {"state": "VALID", "time_resolution": "ROLLING_1H",
               "short_liquidation_usd": 100, "long_liquidation_usd": 1}
        def squeeze():
            return evaluate_transition_mechanisms(summary, funding_latest_bp=None,
                                                  liquidation_context=liq)["short_squeeze"]
        self.assertEqual(squeeze(), "PLAUSIBLE")
        liq["time_resolution"] = "EVENT_WINDOW"
        self.assertEqual(squeeze(), "SUPPORTED")
        summary["impulse_window"]["price_change_pct"] = -1
        self.assertEqual(squeeze(), "NOT_SUPPORTED")

    def test_safety_envelopes_never_emit_action_or_regime(self):
        for payload in (
            not_requested_transition_diagnostic("TEST"),
            blocked_transition_diagnostic("TEST"),
        ):
            self.assertEqual(payload["action_output"], "NONE")
            self.assertEqual(payload["external_action_authority"], "NONE")
            self.assertFalse(payload["external_action_performed"])
            self.assertIsNone(payload["machine_regime_judgment"])
            self.assertFalse(payload["machine_may_confirm_bull_transition"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
