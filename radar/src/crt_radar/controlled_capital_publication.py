"""Issue #174: controlled read-only capital review export.

Use the original transport reconstruction, current capital qualification and
Q0 audit; no model text is a published trading leg. Q5 and production remain
unapproved. This is not a ChatGPT platform interception or a notification change.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from .analysis_360_delivery import digest, review_360_delivery
from .capital_decision_closure import assert_current
from .gpt_notification_boundary import (
    _current_capital_qualification, _validated_receipt_from_transport,
)

VERSION = "CRT_CONTROLLED_CAPITAL_PUBLICATION_V0.1"


def review_publication(*, transport_dir, event_id, event_pack, report,
                       current_pack, current_source, current_main_sha, at_ms):
    """One event, one original transport receipt, one current source.

    All paths are supplied by the trusted runtime, never by a model answer.
    An archived pack is not a substitute for the runtime's current pack.
    Strict same-pack qualification is deliberately conservative until a
    cross-pack freshness protocol is separately approved.
    """
    result = {
        "schema_version": VERSION, "event_id": event_id,
        "evaluated_at_ms": at_ms, "publication_state": "REJECTED",
        "problems": [], "q0_receipt": None, "review_rows": [],
        "may_claim_crt_360_complete": False, "reasoning_state": "NOT_YET_PROVEN",
        "production": "NOT_APPROVED", "external_action_authority": "NONE",
        "capital_decision_authority": "USER_ONLY", "machine_execution": "FORBIDDEN",
    }

    def finish():
        return {**result, "publication_hash": digest(result)}

    try:
        if not isinstance(event_id, str) or len(event_id) != 64 or any(
                c not in "0123456789abcdef" for c in event_id):
            raise ValueError("INVALID_EVENT_ID")
        if type(at_ms) is not int or at_ms <= 0:
            raise ValueError("INVALID_CLOCK")
        if not all(isinstance(x, dict) for x in
                   (event_pack, report, current_pack, current_source)):
            raise ValueError("MISSING_PUBLICATION_INPUT")
        if (not isinstance(current_main_sha, str) or len(current_main_sha) != 40
                or any(c not in "0123456789abcdef" for c in current_main_sha)
                or current_source.get("source_main_sha") != current_main_sha):
            raise ValueError("CURRENT_MAIN_MISMATCH")
        receipt = _validated_receipt_from_transport(transport_dir, event_id, capital=True)
        validated = receipt["capital_validation"]
        if receipt.get("event_id") != event_id:
            raise ValueError("CAPITAL_EVENT_MISMATCH")
        assert_current(validated, current_source, at_ms=at_ms)
        qualification = _current_capital_qualification(current_pack, at_ms=at_ms)
        if qualification.get("state") != "AVAILABLE":
            raise ValueError("CURRENT_CAPITAL_NOT_AVAILABLE")
        if (qualification.get("evidence_pack_hash") != event_pack.get("evidence_pack_hash")
                or qualification.get("evidence_pack_hash") != validated.get("evidence_lineage")
                or qualification.get("capital_snapshot_hash") != validated.get("capital_snapshot_hash")):
            raise ValueError("CURRENT_EVENT_LINEAGE_MISMATCH")
        if type(report.get("analysis_as_of_ms")) is not int or report["analysis_as_of_ms"] > at_ms:
            raise ValueError("REPORT_CLOCK_NOT_CURRENT")
        q0 = review_360_delivery(report, event_pack, receipt)
        result["q0_receipt"] = q0
        if q0["publication_state"] == "REJECTED":
            result["problems"] = ["Q0_REJECTED"]
            return finish()
        if q0["publication_state"] not in {
                "COVERAGE_READY_Q5_PENDING", "REVIEWED_WITH_BLOCKERS_Q5_PENDING"}:
            raise ValueError("Q0_STATE_UNKNOWN")
        # Q0 validates action scopes, not the prose or numbers in a report.
        # Never export analyst-provided prices, quantities or free text.
        # With unresolved coverage no mapping proves a leg unaffected; withhold
        # exact legs rather than implicitly certify them or imply HOLD.
        clean = q0["publication_state"] == "COVERAGE_READY_Q5_PENDING"
        for item in validated["items"]:
            row = {key: item.get(key) for key in
                   ("decision_scope", "asset", "action", "validation_state", "wait_kind")}
            row["review_legs"] = [
                {key: leg.get(key) for key in
                 ("leg_id", "asset", "action", "quantity", "order_type", "limit_price_usd",
                  "validation_state", "claim_blockers")}
                for leg in item.get("validated_legs", [])
                if clean and leg.get("validation_state") == "VALIDATED"
            ]
            result["review_rows"].append(row)
        result["publication_state"] = "REVIEW_ONLY_Q5_PENDING"
        result["exact_legs_withheld_due_to_coverage"] = not clean
        result["valid_until_ms"] = validated["valid_until_ms"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        # Do not echo untrusted input or private source contents.
        result["problems"] = ["PUBLICATION_INPUT_OR_CURRENT_CAPITAL_NOT_QUALIFIED"]
        result["review_rows"] = []
        result["publication_state"] = "REJECTED"
    return finish()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transport-state-dir", required=True, type=Path)
    parser.add_argument("--event-id", required=True)
    parser.add_argument("--event-pack", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--current-pack", required=True, type=Path)
    parser.add_argument("--current-source", required=True, type=Path)
    parser.add_argument("--current-main-sha", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        def load(path):
            return json.loads(path.read_text(encoding="utf-8"))
        result = review_publication(transport_dir=args.transport_state_dir,
            event_id=args.event_id, event_pack=load(args.event_pack),
            report=load(args.report), current_pack=load(args.current_pack),
            current_source=load(args.current_source), current_main_sha=args.current_main_sha,
            at_ms=int(time.time() * 1000))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
            f.write("\n")
    except (OSError, ValueError, TypeError):
        print("CRT_CONTROLLED_PUBLICATION_REJECTED_INPUT_OR_OUTPUT")
        return 2
    print("CRT_CONTROLLED_PUBLICATION_" + result["publication_state"])
    return 2 if result["publication_state"] == "REJECTED" else 0


if __name__ == "__main__":
    raise SystemExit(main())
