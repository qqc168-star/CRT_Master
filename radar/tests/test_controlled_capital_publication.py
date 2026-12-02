"""Issue #174: controlled export, with synthetic fixtures only."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from crt_radar import controlled_capital_publication as gate
from crt_radar.analysis_360_delivery import digest
from test_analysis_360_delivery import sample


class ControlledPublicationTests(unittest.TestCase):
    def setUp(self):
        self.pack, self.report, self.receipt = sample()
        self.event = "a" * 64
        self.main_sha = "b" * 40
        self.now = self.report["analysis_as_of_ms"]
        self.receipt["event_id"] = self.event
        v = self.receipt["capital_validation"]
        v["capital_snapshot_hash"] = "c" * 64
        v["valid_until_ms"] = self.now + 10
        v["validation_hash"] = digest({k:x for k,x in v.items() if k != "validation_hash"})
        self.receipt["receipt_hash"] = digest({k:x for k,x in self.receipt.items() if k != "receipt_hash"})
        self.report["event_id"] = self.event
        self.report["capital_receipt_hash"] = self.receipt["receipt_hash"]
        self.qualification = {"state":"AVAILABLE", "capital_snapshot_hash":"c"*64,
            "evidence_pack_hash": self.pack["evidence_pack_hash"]}
        self.source = {"source_main_sha": self.main_sha}

    def run_gate(self, **kw):
        args = dict(transport_dir=Path("not-a-live-transport"), event_id=self.event,
            event_pack=self.pack, report=self.report, current_pack=self.pack,
            current_source=self.source, current_main_sha=self.main_sha, at_ms=self.now)
        args.update(kw)
        return gate.review_publication(**args)

    def bound(self):
        return (patch.object(gate, "_validated_receipt_from_transport", return_value=self.receipt),
                patch.object(gate, "assert_current"),
                patch.object(gate, "_current_capital_qualification", return_value=self.qualification))

    def test_actual_missing_transport_fails_without_model_receipt_fallback(self):
        with TemporaryDirectory() as tmp:
            r = self.run_gate(transport_dir=Path(tmp))
        self.assertEqual(r["publication_state"], "REJECTED")
        self.assertEqual(r["review_rows"], [])

    def test_q0_is_executed_missing_organ_rejects_even_with_capital_receipt(self):
        del self.report["organs"]["BTC"]["L1"]
        a,b,c = self.bound()
        with a,b,c:
            r = self.run_gate()
        self.assertEqual(r["publication_state"], "REJECTED")
        self.assertEqual(r["q0_receipt"]["publication_state"], "REJECTED")
        self.assertEqual(r["review_rows"], [])

    def test_correct_linkage_with_blockers_allows_review_only_never_trade(self):
        self.report["actions"]["ASST"]["quantity"] = 100
        self.report["actions"]["ASST"]["limit_price_usd"] = 16
        a,b,c = self.bound()
        with a,b,c:
            r = self.run_gate()
        self.assertEqual(r["publication_state"], "REVIEW_ONLY_Q5_PENDING")
        self.assertTrue(r["exact_legs_withheld_due_to_coverage"])
        self.assertFalse(r["may_claim_crt_360_complete"])
        self.assertEqual(len(r["review_rows"]), 4)
        self.assertTrue(all(x["review_legs"] == [] for x in r["review_rows"]))
        self.assertEqual(r["publication_hash"], digest({k:v for k,v in r.items() if k != "publication_hash"}))

    def test_action_mismatch_rejected(self):
        self.report["action_scopes"][0]["action"] = "SELL"
        a,b,c = self.bound()
        with a,b,c:
            r = self.run_gate()
        self.assertEqual(r["publication_state"], "REJECTED")
        self.assertEqual(r["review_rows"], [])

    def test_expired_original_receipt_rejected_before_q0(self):
        a,b,c = self.bound()
        with a,b as current,c:
            current.side_effect = ValueError("RECOMMENDATION_EXPIRED")
            r = self.run_gate()
        self.assertEqual(r["publication_state"], "REJECTED")
        self.assertIsNone(r["q0_receipt"])

    def test_different_current_lineage_rejected(self):
        self.qualification["evidence_pack_hash"] = "d" * 64
        a,b,c = self.bound()
        with a,b,c:
            r = self.run_gate()
        self.assertEqual(r["publication_state"], "REJECTED")
        self.assertEqual(r["review_rows"], [])

    def test_future_report_and_wrong_main_are_rejected(self):
        a,b,c = self.bound()
        with a,b,c:
            self.assertEqual(self.run_gate(current_main_sha="d"*40)["publication_state"], "REJECTED")
            changed = deepcopy(self.report)
            changed["analysis_as_of_ms"] = self.now+1
            self.assertEqual(self.run_gate(report=changed)["publication_state"], "REJECTED")



class ControlledPublicationTransportIntegrationTests(unittest.TestCase):
    """Original validator and on-disk transport are real; market/provider are synthetic."""
    def test_original_transport_to_q0_and_refusal(self):
        from unittest.mock import Mock
        from crt_radar.gpt_transport_worker import deliver_event
        from crt_radar.analysis_360_delivery import initialize_360_manifest
        from tests import test_daily_capital_source as daily
        from tests.test_capital_decision_closure import item, recommendation, full_provider_response
        from test_analysis_coverage_gate import fixture

        case = daily.DailyCapitalSourceTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        assets = ("MSTR", "ASST", "STRC", "SATA")
        rec = recommendation(*(item("WAIT", asset=a, scope=a+"-addition",
                  wait_kind="EVIDENCE_BLOCKED", blockers=["合成情境：正式估值未取得"])
                  for a in assets))
        case.inputs["task"]["scopes"] = [{"decision_scope": a+"-addition",
                    "asset": a, "exposure": "PROPOSED_CHANGE"} for a in assets]
        case.prepare()
        bound = case.bind()
        self.assertEqual(bound["state"], "SOURCE_BOUND", bound)
        source = bound["source"]
        event = case.handoff["event_id"]
        transport = case.root / "transport"
        provider = Mock(side_effect=lambda req: full_provider_response(rec, req))
        delivery = deliver_event(case.root / "outbox" / (event+".json"), transport,
                    transport=provider, now_ms=daily.NOW, capital_source=source,
                    current_main_sha=daily.MAIN)
        self.assertEqual(delivery["state"], "DELIVERED", delivery)
        provider.assert_called_once()
        receipt = gate._validated_receipt_from_transport(transport, event, capital=True)
        report = initialize_360_manifest(case.pack, receipt)
        # Copy the synthetic review descriptions; bind the one source path to
        # the actual daily fixture pack, not the old example pack.
        _, template = fixture()
        report["organs"] = deepcopy(template["organs"])
        report["organs"]["BTC"]["L1"]["evidence_paths"] = ["/layers"]
        report["reasoning"] = template["reasoning"]
        for asset in assets:
            for key in ("reason", "invalidation", "next_trigger"):
                report["actions"][asset][key] = template["actions"][asset][key]
        args = dict(transport_dir=transport, event_id=event, event_pack=case.pack,
                    report=report, current_pack=case.pack, current_source=source,
                    current_main_sha=daily.MAIN, at_ms=daily.NOW)
        positive = gate.review_publication(**args)
        self.assertEqual(positive["publication_state"], "REVIEW_ONLY_Q5_PENDING", positive)
        self.assertEqual(len(positive["review_rows"]), 4)
        self.assertTrue(all(x["review_legs"] == [] for x in positive["review_rows"]))
        self.assertTrue(all(x["validation_state"] == "VALIDATED_NON_TRADING_WAIT"
                            for x in positive["review_rows"]))
        # The exact same transport must refuse an incomplete Q0 report.
        del report["organs"]["BTC"]["L1"]
        negative = gate.review_publication(**args)
        self.assertEqual(negative["publication_state"], "REJECTED", negative)
        self.assertEqual(negative["review_rows"], [])
        # Current-time expiry is tested through the original validator.
        expired = gate.review_publication(**{**args, "at_ms": daily.NOW+400_000})
        self.assertEqual(expired["publication_state"], "REJECTED")
        self.assertEqual(expired["review_rows"], [])


if __name__ == "__main__":
    unittest.main()
