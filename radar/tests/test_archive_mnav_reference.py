"""Synthetic transport cases and separately identified historical arithmetic."""
import hashlib
import json
import unittest

import test_issuer_ct_binding as fixtures
from crt_radar.daily_quantitative_report import build_report, render_markdown
from crt_radar.diluted_equity_mnav import _research_result, archive_references
from crt_radar.evidence_pack import build_evidence_pack
from crt_radar.issuer_disclosed_selection import _select
from crt_radar.observation_store import ObservationStore
from test_first_evidence_slice import gate

T = fixtures.NOW + 180 * 86400000
S = T // 60000 * 60


class ArchiveReferenceTests(unittest.TestCase):
    def setUp(self):
        case = fixtures.IssuerCtBindingTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.shares_archive()
        self.root = case.root
        self.folder = self.root / "market-raw"
        self.folder.mkdir()
        self.store = ObservationStore(self.root / "test.db")
        self.addCleanup(self.store.close)
        for symbol in ("MSTR", "ASST", "BTC-USD"):
            self.quote(symbol, S - (5 if symbol == "BTC-USD" else 10))

    def quote(self, symbol, second, extended=False, end=S + 60):
        periods = dict(regular=dict(start=S - 600, end=end),
                       pre=dict(start=S - 900, end=S - 600),
                       post=dict(start=end, end=end + 600))
        meta = dict(symbol=symbol, currency="USD", dataGranularity="1m",
                    regularMarketPrice=20, regularMarketTime=second, currentTradingPeriod=periods)
        data = dict(meta=meta, timestamp=[S - 120], indicators={"quote": [{"close": [21]}]})
        raw = json.dumps({"chart": {"result": [data]}}).encode()
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1m&range=1d"
        receipt = dict(raw_sha256=hashlib.sha256(raw).hexdigest(), retrieval_time=T,
                       source_ref=url + ("&includePrePost=true" if extended else ""))
        (self.folder / (symbol + ".raw")).write_bytes(raw)
        (self.folder / (symbol + ".json")).write_text(json.dumps(receipt))

    def read(self):
        return {r["asset_id"]: r for r in archive_references(self.root, self.store, T)}

    def test_old_disclosures_distinct_clocks_partial_scope_no_percentile(self):
        rows = self.read()
        for asset in ("MSTR", "ASST"):
            r = rows[asset]
            self.assertGreater(r["mnav"], 0)
            self.assertIn("DIFFERENT_PRICE_CLOCKS", r["limitations"])
            self.assertFalse(r["comparison_eligible"] or r["capital_eligible"])
            self.assertEqual(r["input_evidence"]["equity_price_usd"]["session"], "REGULAR")
            self.assertIsNone(r["input_evidence"]["diluted_shares"]["effective_time"])
        self.assertIn("EXCLUDES_TRADITIONAL", rows["ASST"]["input_evidence"]["diluted_shares"]["source_scope"])
        self.assertEqual(self.store.count(), 0)

    def test_extended_closed(self):
        self.quote("MSTR", S - 300, True, S - 240)
        self.quote("ASST", S - 300, False, S - 240)
        rows = self.read()
        trade = rows["MSTR"]["input_evidence"]["equity_price_usd"]
        self.assertEqual((trade["session"], trade["value"]), ("EXTENDED", 21))
        self.assertEqual(rows["ASST"]["input_evidence"]["equity_price_usd"]["session"], "CLOSED_LAST_REGULAR")
        self.assertTrue(all(r["mnav"] for r in rows.values()))

    def test_regression_outage_corruption_future_and_recovery(self):
        self.read()
        self.quote("ASST", S - 11)
        self.assertIn("REGRESSION", self.read()["ASST"]["reason"])
        self.quote("ASST", S - 1)
        (self.folder / "MSTR.raw").unlink()
        self.assertGreater(self.read()["ASST"]["mnav"], 0)
        self.assertIsNone(self.read()["MSTR"]["mnav"])
        self.quote("MSTR", S + 120)
        self.assertIsNone(self.read()["MSTR"]["mnav"])
        (self.folder / "BTC-USD.raw").write_bytes(b"{}")
        self.assertTrue(all(r["mnav"] is None for r in self.read().values()))

    def test_new_filing_and_correction(self):
        r = self.read()["ASST"]["input_evidence"]["btc_holdings"]
        amended = dict(r, disclosure_time=r["disclosure_time"] + 1, value=999)
        newer = dict(amended, effective_date="2026-09-30", value=998)
        for facts, expected in (([amended, r], 999), ([newer, r, amended], 998)):
            self.assertEqual(_select(facts, T)[0]["btc_holdings"]["value"], expected)

    def test_sealed_daily_projection(self):
        pack = build_evidence_pack(gate(0), observation_db=self.root / "pack.db",
                                   generated_at_ms=T, issuer_ct_archive=self.root)
        report = build_report(pack, generated_at_ms=T)
        rows = [r for r in report["rows"] if "current diluted" in r["metric"]]
        self.assertEqual(len(rows), 2)
        for r in rows:
            self.assertEqual(r["qualification"], "FORMAL_CURRENT_VALUATION")
            self.assertIn(str(r["value"]), render_markdown(report))

    def test_historical_arithmetic_only(self):
        for shares, price, btc, expected in (
            (469360000, 58.89, 853500, 0.7098980170484062),
            (131658646, 8.41, 44310, 0.5477665262165828),
        ):
            values = dict(diluted_shares=shares, equity_price_usd=price,
                          btc_holdings=btc, btc_price_usd=45619.25)
            self.assertAlmostEqual(_research_result({}, values, "REPLAY")["research_mnav"], expected)

    def test_formal_receipt_bridge_and_no_authority_escalation(self):
        from crt_radar.diluted_equity_mnav import validate_diluted_mnav_evidence
        from crt_radar.gpt_handoff import _bridge_market_context
        pack = build_evidence_pack(gate(0), observation_db=self.root / "bridge.db",
                                   generated_at_ms=T, issuer_ct_archive=self.root)
        projected = _bridge_market_context(pack)["current_diluted_mnav"]
        for asset, row in self.read().items():
            self.assertTrue(row["schema_version"].endswith("V0.3"))
            self.assertEqual(row["state"], "AVAILABLE")
            self.assertEqual(projected[asset]["mnav"], row["mnav"])
            self.assertFalse(row["percentile_eligible"])
            self.assertNotIn("research_mnav", row)
            for key in ("comparison_eligible", "percentile_eligible", "capital_eligible"):
                forged = dict(row, **{key: True})
                self.assertIsNone(validate_diluted_mnav_evidence(forged, as_of_ms=T)["mnav"])

    def test_failed_live_capture_never_reuses_old_files(self):
        from unittest.mock import patch
        from crt_radar.issuer_ratio_market_health_source import capture_mnav_quotes
        self.assertTrue(self.read()["MSTR"]["mnav"])
        with patch("urllib.request.urlopen", side_effect=TimeoutError):
            batch = capture_mnav_quotes(self.root)
        self.assertTrue((batch / "BTC-USD.json").exists())
        for row in self.read().values():
            self.assertIsNone(row["mnav"])
            self.assertIn("MARKET_RAW_MISSING_OR_INVALID", row["reason"])
