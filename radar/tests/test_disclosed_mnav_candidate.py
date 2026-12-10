from copy import deepcopy
import unittest

from crt_radar.diluted_equity_mnav import (
    ISSUERS, SEMANTIC_REF, build_disclosed_mnav_candidate,
    build_diluted_equity_mnav,
)


def fixture(asset="MSTR"):
    values = dict(diluted_shares=100, equity_price_usd=.8, btc_holdings=100, btc_price_usd=1)
    rows = {}
    for key, value in values.items():
        market = key in ("equity_price_usd", "btc_price_usd")
        t = 1000 if market else 800
        rows[key] = dict(value=value, asset_id="BTC" if key == "btc_price_usd" else asset,
            issuer_id=ISSUERS[asset], currency="USD", verification_state="VALIDATED",
            source_ref="synthetic:" + key, raw_sha256="a" * 64, effective_time=t,
            disclosure_time=t, first_seen_time=t, retrieval_time=t,
            price_basis="ALIGNED_COMPLETED_INTERVAL" if market else None)
    rows["diluted_shares"].update(basis_ref="approved-synthetic",
        dilution_scope="All synthetic shares", coverage_state="COMPLETE")
    scan = dict(verification_state="VALIDATED", coverage_state="COMPLETE",
        issuer_id=ISSUERS[asset], coverage_through_ms=1000, retrieval_time=1001,
        source_ref="synthetic:verified-issuer-scan", raw_sha256="b" * 64,
        selected_facts={k:{f:rows[k][f] for f in ("source_ref", "raw_sha256", "effective_time", "value")}
                        for k in ("diluted_shares", "btc_holdings")})
    return dict(asset_id=asset, **values, share_basis_ref="approved-synthetic",
                input_evidence=rows, as_of_ms=1001, valuation_ms=1000, issuer_selection=scan)


class DisclosedMnavCandidateTests(unittest.TestCase):
    def test_two_issuers_research_only_and_no_clock_rewrite(self):
        for asset in ISSUERS:
            args = fixture(asset)
            before = deepcopy(args)
            out = build_disclosed_mnav_candidate(**args)
            self.assertEqual(out["state"], "RESEARCH_AVAILABLE")
            self.assertAlmostEqual(out["research_mnav"], .8)
            self.assertEqual(out["formal_action_critical_state"], "BLOCKED")
            self.assertNotIn("mnav", out)
            self.assertEqual(out["external_action_authority"], "NONE")
            self.assertEqual(args, before)
            self.assertEqual(out["input_evidence"], before["input_evidence"])

    def test_formal_contract_not_relaxed(self):
        args = fixture()
        args.pop("issuer_selection")
        args.pop("valuation_ms")
        result = build_diluted_equity_mnav(**args, semantic_ref=SEMANTIC_REF,
                                         evidence_alignment_state="VALIDATED")
        self.assertEqual(result["reason"], "MNAV_COMPONENT_EFFECTIVE_TIME_MISMATCH")

    def test_issuer_scan_missing_partial_or_wrong_issuer_blocked(self):
        for k, v in (("coverage_state", "PARTIAL"), ("issuer_id", ISSUERS["ASST"]),
                     ("coverage_through_ms", 999), ("raw_sha256", ""), ("retrieval_time", 1002)):
            args = fixture()
            args["issuer_selection"][k] = v
            self.assertEqual(build_disclosed_mnav_candidate(**args)["state"], "BLOCKED")
        args = fixture()
        args["issuer_selection"] = None
        self.assertEqual(build_disclosed_mnav_candidate(**args)["state"], "BLOCKED")

    def test_revised_or_superseded_fact_not_accepted(self):
        args = fixture()
        args["issuer_selection"]["selected_facts"]["btc_holdings"]["source_ref"] = "synthetic:new"
        self.assertEqual(build_disclosed_mnav_candidate(**args)["reason"],
                         "CANDIDATE_ISSUER_SELECTION_MISMATCH")

    def test_market_timing_or_basis_mismatch(self):
        for field, value in (("effective_time", 999), ("price_basis", "LAST_TRADE")):
            args = fixture()
            args["input_evidence"]["btc_price_usd"][field] = value
            self.assertEqual(build_disclosed_mnav_candidate(**args)["state"], "BLOCKED")

    def test_future_issuer_disclosure_not_backfilled(self):
        args = fixture()
        row = args["input_evidence"]["btc_holdings"]
        row.update(disclosure_time=1001, first_seen_time=1001, retrieval_time=1001)
        self.assertEqual(build_disclosed_mnav_candidate(**args)["reason"],
                         "CANDIDATE_ISSUER_FACT_NOT_VISIBLE_AT_VALUATION")

    def test_quality_scope_expiry_and_hash_still_required(self):
        for key, value in (("coverage_state", "PARTIAL"), ("quality_state", "STALE"),
                           ("valid_until_ms", 1001), ("raw_sha256", None)):
            args = fixture()
            args["input_evidence"]["diluted_shares"][key] = value
            self.assertEqual(build_disclosed_mnav_candidate(**args)["state"], "BLOCKED")
