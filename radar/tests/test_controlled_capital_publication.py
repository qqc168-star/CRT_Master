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


if __name__ == "__main__":
    unittest.main()
