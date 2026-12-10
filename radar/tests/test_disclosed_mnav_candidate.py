from copy import deepcopy
import unittest

from crt_radar.diluted_equity_mnav import (
    ISSUERS, SEMANTIC_REF, DISCLOSED_SCOPE, build_disclosed_mnav_candidate,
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
        if market:
            rows[key].update(interval_start_ms=940, interval_end_ms=1000,
                adjustment_basis="UNADJUSTED_TRADE_PRICE", price_kind="COMPLETED_INTERVAL_LAST_TRADE",
                instrument_ref="synthetic:instrument:"+key)
    rows["diluted_shares"].update(basis_ref="approved-synthetic",
        dilution_scope=DISCLOSED_SCOPE[asset], coverage_state="COMPLETE")
    scan = dict(verification_state="VALIDATED", coverage_state="COMPLETE",
        issuer_id=ISSUERS[asset], coverage_through_ms=1000, retrieval_time=1001,
        source_ref="synthetic:verified-issuer-scan", raw_sha256="b" * 64,
        selected_facts={k:{f:rows[k].get(f) for f in ("source_ref", "raw_sha256", "effective_time", "value",
                          "disclosure_time", "first_seen_time", "retrieval_time", "effective_precision", "effective_date")}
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
            self.assertEqual(out["source_qualification"], "UNVERIFIED_NORMALIZED_INPUTS")
            self.assertEqual(out["trusted_selection_state"], "BLOCKED_TRUSTED_PRODUCER_NOT_IMPLEMENTED")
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

    def test_interval_start_and_adjustment_scope(self):
        for key,value in (("interval_start_ms", 700), ("adjustment_basis", "UNKNOWN"),
                          ("price_kind", "OFFICIAL_CLOSE"), ("instrument_ref", "")):
            args=fixture()
            args["input_evidence"]["btc_price_usd"][key]=value
            self.assertEqual(build_disclosed_mnav_candidate(**args)["state"], "BLOCKED")
        args=fixture()
        args["input_evidence"]["diluted_shares"]["dilution_scope"]="FDSO"
        self.assertEqual(build_disclosed_mnav_candidate(**args)["state"], "BLOCKED")

    def test_explicit_scan_blockers(self):
        for key in ("unresolved_conflicts","unresolved_relevant_pre_t_events"):
            args=fixture()
            args["issuer_selection"][key]=["synthetic unresolved event"]
            self.assertEqual(build_disclosed_mnav_candidate(**args)["state"], "BLOCKED")

    def test_scan_clock_binding(self):
        args=fixture()
        args["input_evidence"]["btc_holdings"]["retrieval_time"]=801
        self.assertEqual(build_disclosed_mnav_candidate(**args)["reason"],"CANDIDATE_ISSUER_SELECTION_MISMATCH")

    def test_consistent_native_date_unknown_publication_not_rewritten(self):
        args=fixture()
        # Consistent synthetic 1970-01-01 dates, not a 2026 date combined
        # with a 1970-era millisecond timestamp.
        t=172800000
        args.update(valuation_ms=t, as_of_ms=t+1000)
        args["issuer_selection"].update(coverage_through_ms=t,retrieval_time=t+1)
        for key,row in args["input_evidence"].items():
            if key in ("equity_price_usd","btc_price_usd"):
                row.update(effective_time=t,disclosure_time=t,first_seen_time=t,
                           retrieval_time=t,interval_start_ms=t-60000,interval_end_ms=t)
            else:
                row.update(effective_time=None,effective_date="1970-01-01",effective_precision="DATE",
                           disclosure_time=None,publication_time_state="UNKNOWN_FIRST_SEEN_UPPER_BOUND",
                           first_seen_time=t-1000,retrieval_time=t-1000)
                args["issuer_selection"]["selected_facts"][key]={f:row.get(f) for f in
                    ("source_ref","raw_sha256","effective_time","value","disclosure_time","first_seen_time",
                     "retrieval_time","effective_precision","effective_date")}
        before=deepcopy(args)
        out=build_disclosed_mnav_candidate(**args)
        self.assertEqual(out["state"],"RESEARCH_AVAILABLE")
        self.assertEqual(out["input_evidence"],before["input_evidence"])
        self.assertEqual(args,before)
        self.assertIsNone(out["input_evidence"]["diluted_shares"]["effective_time"])
        self.assertIsNone(out["input_evidence"]["diluted_shares"]["disclosure_time"])
        self.assertEqual(out["trusted_selection_state"],"BLOCKED_TRUSTED_PRODUCER_NOT_IMPLEMENTED")
        args["input_evidence"]["diluted_shares"]["effective_date"]="2026-12-06"
        self.assertEqual(build_disclosed_mnav_candidate(**args)["state"],"BLOCKED")
