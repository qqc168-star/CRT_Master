"""Non-weighted company evidence; normalized, source-verified inputs only.

No collection, investment diagnosis, formal model change, or external action.
See docs/TREASURY_COMPANY_CT_V0.1.md for the input and comparison contract.
"""
from __future__ import annotations

import math
import hashlib
import json
import csv
from io import StringIO
from collections import Counter
from copy import deepcopy
from typing import Any

from .diluted_equity_mnav import (
    SCHEMA_VERSION as MNAV_SCHEMA_VERSION,
    FORMULA_VERSION,
    DENOMINATOR_BASIS,
    SEMANTIC_REF as FORMAL_MNAV_REF,
    build_diluted_equity_mnav,
    validate_diluted_mnav_evidence,
)

SCHEMA_VERSION = "CRT_TREASURY_COMPANY_CT_V0.1.1"
OVERLAY_TYPE = "NON_WEIGHTED_EVIDENCE_OVERLAY"
LEGACY_FORMAL_MNAV_REF = "radar/RELEASE/CRT_V1.10_FORMAL_SEAL_20260805.md"
REPLAY_MODES = {"DECISION_REPLAY", "AUDIT_REPLAY"}
MNAV_SEMANTIC_IDENTITIES = {
    "CRT_FORMAL_DILUTED_EQUITY_MNAV",
    "STRATEGYTRACKER_DILUTED_MNAV_RESEARCH",
    "SAYLORTRACKER_DILUTED_MNAV_RESEARCH",
    "STRATEGY_ISSUER_MNAV",
}


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _number(value: Any) -> bool:
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _time(value: Any) -> bool:
    return type(value) is int and value > 0


def _block(section: dict, claim: str, code: str) -> None:
    section["blockers"].append({"claim": claim, "code": code})


def _section() -> dict:
    return {"state": "BLOCKED", "blockers": []}


def _finish(section: dict, usable: bool) -> dict:
    section["state"] = (
        "PARTIAL" if section["blockers"] else "AVAILABLE"
    ) if usable else "BLOCKED"
    return section


def _metadata(raw: Any, section: dict, claim: str, issuer: str, as_of: int,
              replay_mode: str = "DECISION_REPLAY") -> dict | None:
    if not isinstance(raw, dict):
        _block(section, claim, "EVIDENCE_MISSING_OR_INVALID")
        return None
    if (raw.get("issuer_id") != issuer or not _text(raw.get("source_ref"))
            or raw.get("verification_state") != "VALIDATED"):
        _block(section, claim, "SOURCE_OR_ISSUER_NOT_VALIDATED")
        return None
    # Four clocks are deliberately distinct.  Old `*_at_ms` names are not
    # accepted here: silently mapping them would make an audit look like a
    # decision-time observation and permits future-information leakage.
    clocks = {key: raw.get(key) for key in (
        "effective_time", "disclosure_time", "first_seen_time", "retrieval_time")}
    if (replay_mode not in REPLAY_MODES or not all(_time(value) for value in clocks.values())
            or not (clocks["effective_time"] <= clocks["disclosure_time"]
                    <= clocks["first_seen_time"] <= clocks["retrieval_time"])):
        _block(section, claim, "PIT_FOUR_CLOCKS_INVALID")
        return None
    visibility = clocks["disclosure_time"] if replay_mode == "DECISION_REPLAY" else clocks["retrieval_time"]
    if visibility > as_of:
        _block(section, claim, "PIT_FUTURE_LEAKAGE_BLOCKED")
        return None
    semantic = raw.get("source_semantic")
    if (not isinstance(semantic, dict) or not _text(semantic.get("identity"))
            or not _text(semantic.get("version")) or not _time(semantic.get("effective_from"))
            or not (_time(semantic.get("effective_to")) or semantic.get("effective_to") is None)
            or semantic["effective_from"] > clocks["effective_time"]
            or (semantic.get("effective_to") is not None and semantic["effective_to"] < clocks["effective_time"])):
        _block(section, claim, "SOURCE_SEMANTIC_UNBOUND_BLOCKED")
        return None
    return {"issuer_id": raw["issuer_id"], "source_ref": raw["source_ref"],
            "verification_state": raw["verification_state"], **clocks,
            **({"source_evidence": deepcopy(raw["source_evidence"])} if isinstance(raw.get("source_evidence"), dict) else {}),
            "source_semantic": {key: semantic[key] for key in ("identity", "version", "effective_from", "effective_to")}}


def reported_period_capital_flows(observations, *, issuer_id, as_of_ms):
    """Research-only reported period facts, not CT execution events.

    The archive parser establishes source binding. Recheck the actual
    visibility clocks and exact period, without inventing an effective time.
    Never sum totals/components or conflicting revisions.
    """
    from datetime import date, datetime, timezone
    import re

    if not isinstance(observations, list) or not _time(as_of_ms):
        return []
    groups = {}
    def share_check(row):
        # Compare like-for-like effective common share stock and reported ATM
        # flow from the same filing and exact dates. A discrepancy is a question,
        # not proof of an error or a claim that all share changes are ATM sales.
        if row.get("security_id") != "ASST":
            return None
        basis = row.get("share_stock_flow_check")
        if not isinstance(basis, dict):
            points = {}
            for snap in observations:
                if (not isinstance(snap, dict)
                        or snap.get("claim") != "REPORTED_CAPITAL_STRUCTURE_SNAPSHOT"
                        or snap.get("issuer_id") != issuer_id
                        or snap.get("source_ref") != row["source_ref"]
                        or snap.get("verification_state") != "VALIDATED"
                        or snap.get("snapshot_kind") != "COMPARISON_TABLE"
                        or snap.get("basic_share_basis") != "REPORTED_EFFECTIVE_COMMON_SHARES_NOT_WEIGHTED_AVERAGE"
                        or snap.get("share_settlement_scope") != "INCLUDES_SOLD_NOT_YET_ISSUED_SHARES"
                        or snap.get("active_for_calculation") is not False
                        or "basic_shares" in snap.get("field_conflicts", [])
                        or (snap.get("source_evidence") or {}).get("raw_sha256") != row["raw_sha256"]
                        or any(snap.get(k) != row[k] for k in
                               ("disclosure_time", "first_seen_time", "retrieval_time"))):
                    continue
                day = snap.get("reported_date")
                fields = snap.get("reported_fields")
                if day in (row["period_start_date"], row["period_end_date"]) and isinstance(fields, dict):
                    v = fields.get("basic_shares")
                    if _number(v) and v > 0 and float(v).is_integer():
                        points.setdefault(day, set()).add(v)
            a, b = (points.get(row[k], set()) for k in ("period_start_date", "period_end_date"))
            if len(a) != 1 or len(b) != 1 or row["period_start_date"] == row["period_end_date"]:
                return None
            basis = {"previous_basic_shares": next(iter(a)), "current_basic_shares": next(iter(b))}
        a, b, n = (basis.get("previous_basic_shares"), basis.get("current_basic_shares"),
                   row.get("reported_shares_sold"))
        if not all(_number(v) and float(v).is_integer() for v in (a,b,n)) or min(a,b) <= 0 or n < 0:
            return None
        return {"previous_basic_shares": a, "current_basic_shares": b,
                "net_basic_share_change": b-a, "unexplained_net_share_change": b-a-n,
                "state": "ARITHMETIC_MATCH_NOT_CAUSAL_PROOF" if b-a == n else
                         "UNEXPLAINED_STOCK_FLOW_DIFFERENCE",
                "limitation": "OTHER_SHARE_CHANGES_NOT_RECONCILED_RESEARCH_ONLY"}
    for row in observations:
        if not isinstance(row, dict) or row.get("claim") != "PERIOD_CAPITAL_FLOW":
            continue
        if (row.get("issuer_id") != issuer_id
                or row.get("active_for_calculation") is not False
                or row.get("execution_time") is not None
                or row.get("ct_binding_state") != "BLOCKED"
                or row.get("evidence_qualification") != "VERIFIED_REPORTED_PERIOD_FACT"
                or row.get("effective_time_precision") != "PERIOD_ONLY"
                or row.get("period_precision") != "DATE"):
            continue
        clocks = [row.get(k) for k in ("disclosure_time", "first_seen_time", "retrieval_time")]
        if not all(_time(t) for t in clocks) or not clocks[0] <= clocks[1] <= clocks[2] <= as_of_ms:
            continue
        try:
            start, end = (date.fromisoformat(row[k]) for k in ("period_start_date", "period_end_date"))
            if start > end or end > datetime.fromtimestamp(clocks[0] / 1000, timezone.utc).date():
                continue
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            continue
        digest = row.get("raw_sha256")
        evidence = row.get("source_evidence")
        if (not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                or not isinstance(evidence, dict) or evidence.get("raw_sha256") != digest
                or not all(_text(row.get(k)) for k in ("source_ref", "observation_id", "source", "destination"))
                or not _number(row.get("amount_usd")) or row["amount_usd"] < 0):
            continue
        # Preserve source, amount and aggregation role; no calculated impact.
        item = {k: deepcopy(row[k]) for k in (
            "issuer_id", "source_ref", "claim", "observation_id", "source", "destination",
            "amount_usd", "disclosure_time", "first_seen_time", "retrieval_time", "raw_sha256",
            "period_precision", "period_start_date", "period_end_date", "execution_time",
            "ct_binding_state", "active_for_calculation", "effective_time_precision",
            "evidence_qualification", "source_evidence", "aggregation_role", "amount_precision",
            "net_proceeds_scope", "cost_precision", "cost_scope", "new_common_shares_sold",
            "shares_repurchased", "btc_change", "reported_average_price_usd",
            "reported_btc_holdings", "security_id", "reported_shares_sold", "gross_proceeds_scope",
            "corrects_reported_shares_sold", "reported_filing_form", "corrects_original_filing_date") if k in row}
        if any(k in item and (not _number(item[k]) or item[k] < 0) for k in (
                "new_common_shares_sold", "shares_repurchased", "btc_change",
                "reported_average_price_usd", "reported_btc_holdings", "reported_shares_sold")):
            continue
        check = share_check(row)
        if check is not None:
            item["share_stock_flow_check"] = check
        if isinstance(row.get("revision_predecessor"), dict):
            # Revalidate the retained predecessor on compact re-projection.
            predecessor = row["revision_predecessor"]
            if "revision_predecessor" not in predecessor and predecessor.get("reported_filing_form") == "8-K":
                verified = reported_period_capital_flows([predecessor], issuer_id=issuer_id, as_of_ms=as_of_ms)
                if len(verified) == 1:
                    item["revision_predecessor"] = verified[0]
        bucket = groups.setdefault(row["observation_id"], [])
        if item not in bucket:
            bucket.append(item)
    unique = [items[0] for _, items in sorted(groups.items()) if len(items) == 1]
    # Same security and exact ATM window may be restated. Until an explicit
    # correction chain is adjudicated, withhold conflicting amounts/shares.
    atm = {}
    result = []
    for row in unique:
        if row["destination"] == "ISSUER_REPORTED_GROSS_PROCEEDS":
            key = (row.get("security_id"), row["period_start_date"], row["period_end_date"])
            atm.setdefault(key, []).append(row)
        else:
            result.append(row)
    for rows in atm.values():
        values = {(r["amount_usd"], r.get("reported_shares_sold")) for r in rows}
        corrections = [r for r in rows if r.get("reported_filing_form") == "8-K/A"
                       or "corrects_reported_shares_sold" in r]
        if not corrections and len(values) == 1:
            result.append(min(rows, key=lambda r: (r["disclosure_time"], r["observation_id"])))
            continue
        # Require one explicit amendment and one unambiguous original, even
        # when the corrected observation is passed through a second projection.
        if len(corrections) == 1:
            from zoneinfo import ZoneInfo
            new = corrections[0]
            old = [r for r in rows if r is not new]
            if not old and isinstance(new.get("revision_predecessor"), dict):
                old = [new["revision_predecessor"]]
            if len(old) != 1:
                continue
            prior = old[0]
            if (new.get("reported_filing_form") == "8-K/A"
                    and prior.get("reported_filing_form") == "8-K"
                    and prior["source_ref"] != new["source_ref"]
                    and prior["raw_sha256"] != new["raw_sha256"]
                    and all(prior.get(k) == new.get(k) for k in
                            ("security_id", "period_start_date", "period_end_date", "destination", "amount_usd"))
                    and prior["disclosure_time"] < new["disclosure_time"]
                    and datetime.fromtimestamp(prior["disclosure_time"]/1000, ZoneInfo("America/New_York")).date().isoformat()
                        == new.get("corrects_original_filing_date")
                    and prior.get("reported_shares_sold") == new.get("corrects_reported_shares_sold")
                    and _number(new.get("corrects_reported_shares_sold"))):
                new["revision_predecessor"] = prior
                if prior.get("share_stock_flow_check"):
                    # Re-evaluate the same reported stock pair against the corrected flow.
                    new["share_stock_flow_check"] = share_check(dict(new,
                        share_stock_flow_check=prior["share_stock_flow_check"]))
                result.append(new)
    return sorted(result, key=lambda r: r["observation_id"])


def _numeric(raw: dict, key: str, section: dict, claim: str, *, signed: bool = False) -> float | None:
    value = raw.get(key)
    if not _number(value) or (not signed and value < 0):
        _block(section, f"{claim}.{key}", "NUMERIC_EVIDENCE_MISSING_OR_INVALID")
        return None
    return float(value)


def _calc(section: dict, claim: str, values: list, fn) -> float | None:
    if any(value is None for value in values):
        _block(section, claim, "CALCULATION_INPUT_INCOMPLETE")
        return None
    try:
        value = fn(*values)
        if _number(value):
            return value
    except (ZeroDivisionError, OverflowError):
        pass
    _block(section, claim, "CALCULATION_UNDEFINED_OR_NONFINITE")
    return None


def _direction(delta: float | None, *, lower: bool = False) -> str | None:
    if delta is None:
        return None
    if math.isclose(delta, 0, abs_tol=1e-12):
        return "FLAT"
    return "IMPROVING" if (delta < 0 if lower else delta > 0) else "DETERIORATING"


def _comparable(previous: dict | None, current: dict | None) -> bool:
    return bool(previous and current and _text(current.get("basis_ref"))
                and previous.get("basis_ref") == current["basis_ref"]
                and previous["effective_time"] < current["effective_time"])


def _asset(history: Any, issuer: str, as_of: int) -> dict:
    out = _section()
    out.update(observations=[], current=None, previous=None,
               btc_per_diluted_share_change_pct=None, direction=None,
               observation_span_ms=None, growth_observations=[], growth_direction=None)
    if not isinstance(history, list) or not history:
        _block(out, "asset_history", "ASSET_HISTORY_MISSING")
        return out
    dated = [row for row in history if isinstance(row, dict) and _time(row.get("effective_time"))]
    counts = Counter(row["effective_time"] for row in dated)
    invalid_time = len(dated) != len(history)
    if invalid_time:
        _block(out, "current", "ASSET_TIME_UNKNOWN")
    rows = []
    for index, raw in enumerate(sorted(dated, key=lambda row: row["effective_time"])):
        claim = f"asset_history[{index}]"
        row = _metadata(raw, out, claim, issuer, as_of)
        if counts[raw["effective_time"]] != 1:
            _block(out, claim, "DUPLICATE_ASSET_TIME")
            row = None
        if row is not None:
            row["basis_ref"] = raw.get("basis_ref") if _text(raw.get("basis_ref")) else None
            row["btc_holdings"] = _numeric(raw, "btc_holdings", out, claim)
            row["diluted_shares"] = _numeric(raw, "diluted_shares", out, claim)
            # A level also needs a documented dilution / stock-split basis.
            row["btc_per_diluted_share"] = None
            if row["basis_ref"]:
                row["btc_per_diluted_share"] = _calc(out, claim + ".btc_per_diluted_share",
                    [row["btc_holdings"], row["diluted_shares"]], lambda a, b: a / b)
            else:
                _block(out, claim + ".btc_per_diluted_share", "SHARE_BASIS_MISSING")
            out["observations"].append(row)
        # Keep holes: never silently compare across an invalid intervening state.
        rows.append(row)
    if rows and not invalid_time:
        out["current"] = rows[-1]
        out["previous"] = rows[-2] if len(rows) > 1 else None
    for previous, current in zip(rows, rows[1:]):
        if not _comparable(previous, current):
            out["growth_observations"].append(None)
            _block(out, "asset_change", "ASSET_STATES_NOT_COMPARABLE")
            continue
        delta = _calc(out, "asset_change", [previous["btc_per_diluted_share"], current["btc_per_diluted_share"]],
                      lambda before, now: now / before - 1)
        out["growth_observations"].append({
            "from_ms": previous["effective_time"], "to_ms": current["effective_time"],
            "span_ms": current["effective_time"] - previous["effective_time"],
            "change_pct": delta, "source_refs": [previous["source_ref"], current["source_ref"]],
        })
    growth = out["growth_observations"]
    if not invalid_time and growth and growth[-1] is not None:
        out["btc_per_diluted_share_change_pct"] = growth[-1]["change_pct"]
        out["direction"] = _direction(growth[-1]["change_pct"])
        out["observation_span_ms"] = growth[-1]["span_ms"]
    else:
        _block(out, "asset_change", "ASSET_COMPARISON_UNAVAILABLE")
    if (not invalid_time and len(growth) >= 2 and growth[-1] and growth[-2]
            and growth[-1]["span_ms"] == growth[-2]["span_ms"]
            and all(g["change_pct"] is not None for g in growth[-2:])):
        difference = growth[-1]["change_pct"] - growth[-2]["change_pct"]
        out["growth_direction"] = "STABLE" if math.isclose(difference, 0, abs_tol=1e-12) else (
            "DECELERATING" if difference < 0 else "ACCELERATING")
    else:
        _block(out, "growth_direction", "EQUAL_SPAN_GROWTH_HISTORY_UNAVAILABLE")
    return _finish(out, bool(out["observations"]))


def _collection(raw: Any, out: dict, name: str, issuer: str, as_of: int, coverage: Any) -> list:
    """Explicit coverage is separate from the validity of individual observations."""
    out["coverage_state"] = "PARTIAL"
    if isinstance(coverage, dict) and coverage.get("coverage_state") == "COMPLETE":
        meta = _metadata(coverage, out, name + ".coverage", issuer, as_of)
        if meta and _text(coverage.get("scope_ref")):
            out["coverage_state"] = "COMPLETE"
            out["coverage_evidence"] = {**meta, "scope_ref": coverage["scope_ref"]}
        else:
            _block(out, name + ".coverage", "COVERAGE_NOT_VERIFIED")
    if not isinstance(raw, list):
        _block(out, name, "COLLECTION_MISSING_OR_INVALID")
        return []
    if not raw and out["coverage_state"] == "COMPLETE" and coverage.get("empty_reason") == "VERIFIED_NO_MATCH":
        out["empty_reason"] = "VERIFIED_NO_MATCH"
    elif not raw or out["coverage_state"] != "COMPLETE":
        _block(out, name + ".coverage", "COVERAGE_INCOMPLETE")
    return raw


def _funding(raw: Any, issuer: str, as_of: int, coverage: Any) -> dict:
    out = _section()
    out["instruments"] = []
    records = _collection(raw, out, "funding", issuer, as_of, coverage)
    ids = Counter(r.get("instrument_id") for r in records if isinstance(r, dict) and _text(r.get("instrument_id")))
    for index, record in enumerate(records):
        claim = f"funding[{index}]"
        row = _metadata(record, out, claim, issuer, as_of)
        if row is None:
            continue
        key = record.get("instrument_id")
        if not _text(key) or ids[key] != 1 or not _text(record.get("instrument_type")):
            _block(out, claim, "FUNDING_IDENTITY_INVALID_OR_DUPLICATE")
            continue
        row.update(instrument_id=key, instrument_type=record["instrument_type"])
        for field in ("program_capacity_usd", "cumulative_program_usage_usd", "usable_capacity_usd",
                      "observed_funding_use_usd", "annual_cost_rate_pct"):
            row[field] = _numeric(record, field, out, claim)
        capacity, used = row["program_capacity_usd"], row["cumulative_program_usage_usd"]
        row["remaining_nominal_capacity_usd"] = None
        if capacity is not None and used is not None and used <= capacity:
            row["remaining_nominal_capacity_usd"] = capacity - used
        else:
            _block(out, claim + ".remaining_nominal_capacity_usd", "NOMINAL_CAPACITY_NOT_COMPARABLE")
        if "reported_remaining_nominal_capacity_usd" in record:
            # Directly disclosed remainder is not inferred usable capacity.
            reported = _numeric(record, "reported_remaining_nominal_capacity_usd", out, claim)
            row["reported_remaining_nominal_capacity_usd"] = reported
            if row["remaining_nominal_capacity_usd"] is None:
                row["remaining_nominal_capacity_usd"] = reported
            elif reported is not None and row["remaining_nominal_capacity_usd"] != reported:
                row["remaining_nominal_capacity_usd"] = None
                _block(out, claim + ".remaining_nominal_capacity_usd", "NOMINAL_REMAINDER_CONFLICT")
        if row["usable_capacity_usd"] is not None and not _text(record.get("usability_basis_ref")):
            row["usable_capacity_usd"] = None
            _block(out, claim + ".usable_capacity_usd", "USABILITY_BASIS_MISSING")
        row["usability_basis_ref"] = record.get("usability_basis_ref") if row["usable_capacity_usd"] is not None else None
        remaining = row["remaining_nominal_capacity_usd"]
        if remaining is not None and row["usable_capacity_usd"] is not None and row["usable_capacity_usd"] > remaining:
            row["usable_capacity_usd"] = None
            _block(out, claim + ".usable_capacity_usd", "USABLE_CAPACITY_EXCEEDS_NOMINAL_REMAINDER")
        row["cost_direction"] = None
        previous = record.get("previous_cost")
        if previous is not None:
            meta = _metadata(previous, out, claim + ".previous_cost", issuer, as_of)
            if meta and _text(record.get("cost_basis_ref")) and previous.get("cost_basis_ref") == record["cost_basis_ref"] and meta["effective_time"] < row["effective_time"]:
                before = _numeric(previous, "annual_cost_rate_pct", out, claim + ".previous_cost")
                delta = _calc(out, claim + ".cost_direction", [row["annual_cost_rate_pct"], before], lambda a, b: a - b)
                row["cost_direction"] = _direction(delta, lower=True)
                row["previous_cost"] = {**meta, "annual_cost_rate_pct": before, "cost_basis_ref": previous["cost_basis_ref"]}
            else:
                _block(out, claim + ".cost_direction", "COST_STATES_NOT_COMPARABLE")
        row["cost_basis_ref"] = record.get("cost_basis_ref") if _text(record.get("cost_basis_ref")) else None
        if not row["cost_basis_ref"]:
            row["annual_cost_rate_pct"] = None
            _block(out, claim + ".annual_cost_rate_pct", "COST_BASIS_MISSING")
        row["market_absorption_evidence"] = None
        absorption = record.get("market_absorption_evidence")
        if absorption is not None:
            meta = _metadata(absorption, out, claim + ".market_absorption", issuer, as_of)
            if meta and _text(absorption.get("observation_ref")) and absorption.get("evidence_kind") == "ISSUER_REPORTED_FUNDING_OBSERVATION":
                row["market_absorption_evidence"] = {**meta, "observation_ref": absorption["observation_ref"],
                    "evidence_kind": absorption["evidence_kind"]}
            else:
                _block(out, claim + ".market_absorption", "ABSORPTION_EVIDENCE_INVALID")
        # An issuance level is not a trend. Compare explicitly bound, equal
        # windows only; nominal authorization never substitutes for demand.
        row["market_absorption_direction"] = None
        comparison = record.get("absorption_comparison")
        if comparison is not None:
            pair = []
            for label in ("previous", "current"):
                item = comparison.get(label) if isinstance(comparison, dict) else None
                meta = _metadata(item, out, claim + ".absorption." + label, issuer, as_of)
                if meta and _text(item.get("basis_ref")) and _number(item.get("window_ms")) and item["window_ms"] > 0:
                    value = _numeric(item, "net_proceeds_usd", out, claim + ".absorption." + label)
                    pair.append({**meta, "basis_ref": item["basis_ref"],
                                 "window_ms": item["window_ms"], "net_proceeds_usd": value})
            if (len(pair) == 2 and _comparable(*pair)
                    and pair[0]["window_ms"] == pair[1]["window_ms"]
                    and pair[1]["effective_time"] == row["effective_time"]):
                delta = _calc(out, claim + ".absorption", [p["net_proceeds_usd"] for p in pair], lambda a, b: b - a)
                row["market_absorption_direction"] = _direction(delta)
                row["absorption_comparison"] = dict(zip(("previous", "current"), pair))
            else:
                _block(out, claim + ".absorption", "ABSORPTION_STATES_NOT_COMPARABLE")
        out["instruments"].append(row)
    return _finish(out, bool(out["instruments"]) or out.get("empty_reason") == "VERIFIED_NO_MATCH")


def _burden_snapshot(raw: Any, out: dict, claim: str, issuer: str, as_of: int) -> dict | None:
    row = _metadata(raw, out, claim, issuer, as_of)
    if row is None:
        return None
    row["basis_ref"] = raw.get("basis_ref") if _text(raw.get("basis_ref")) else None
    for field in ("debt_principal_usd", "preferred_liquidation_claims_usd", "annual_debt_interest_usd",
                  "annual_preferred_distributions_usd", "usd_cash_usd", "usd_reserve_usd"):
        row[field] = _numeric(raw, field, out, claim)
    for target, fields in (("annual_carry_usd", ("annual_debt_interest_usd", "annual_preferred_distributions_usd")),
                           ("senior_claims_usd", ("debt_principal_usd", "preferred_liquidation_claims_usd"))):
        row[target] = _calc(out, claim + "." + target, [row[f] for f in fields], lambda a, b: a + b) if row["basis_ref"] else None
    if not row["basis_ref"]:
        _block(out, claim + ".derived_burden", "BURDEN_BASIS_MISSING")
    cash, reserve = row["usd_cash_usd"], row["usd_reserve_usd"]
    row["usable_liquidity_usd"] = cash
    row["coverage_basis"] = "USD_CASH_ONLY"
    # Opt-in legal/use attestation for health interpretation; preserve legacy
    # cash metrics without treating an unspecified cash balance as unrestricted.
    row["cash_usability_basis_ref"] = (
        raw.get("cash_usability_basis_ref")
        if raw.get("usd_cash_usable_for_carry") is True
        and _text(raw.get("cash_usability_basis_ref")) else None
    )
    if reserve is not None and reserve > 0:
        usable, separate = raw.get("reserve_usable_for_carry"), raw.get("reserve_separate_from_cash")
        if usable is True and separate is True:
            row["usable_liquidity_usd"] = _calc(out, claim + ".liquidity", [cash, reserve], lambda a, b: a + b)
            row["coverage_basis"] = "USD_CASH_PLUS_SEPARATE_USABLE_RESERVE"
        elif usable is not False:
            _block(out, claim + ".reserve", "RESERVE_USABILITY_OR_NONOVERLAP_UNVERIFIED")
    if row.get("source_evidence", {}).get("cash_conflict_fields"):
        # A conflicting component cannot silently disappear from liquidity and
        # turn a cash-only fallback into a comparable total.
        row["usable_liquidity_usd"] = None
        _block(out, claim + ".liquidity", "CASH_COMPONENT_CONFLICT")
    row["carry_coverage_years"] = _calc(out, claim + ".carry_coverage_years",
        [row["usable_liquidity_usd"], row["annual_carry_usd"]], lambda a, b: a / b)
    return row


def _burden(current: Any, previous: Any, maturities: Any, issuer: str, as_of: int, coverage: Any) -> dict:
    out = _section()
    out["current"] = _burden_snapshot(current, out, "burden_current", issuer, as_of)
    out["previous"] = _burden_snapshot(previous, out, "burden_previous", issuer, as_of) if previous is not None else None
    for metric, lower in (("annual_carry", True), ("senior_claims", True), ("carry_coverage", False)):
        field = metric + ("_years" if metric == "carry_coverage" else "_usd")
        out[metric + "_change_pct"] = None
        out[metric + "_direction"] = None
        before, now = out["previous"], out["current"]
        if _comparable(before, now) and (metric != "carry_coverage" or before["coverage_basis"] == now["coverage_basis"]):
            delta = _calc(out, metric + "_change", [before[field], now[field]], lambda a, b: b / a - 1)
            out[metric + "_change_pct"] = delta
            out[metric + "_direction"] = _direction(delta, lower=lower)
        else:
            _block(out, metric + "_change", "BURDEN_STATES_NOT_COMPARABLE")
    out["maturities"] = []
    records = _collection(maturities, out, "maturities", issuer, as_of, coverage)
    ids = Counter(r.get("maturity_id") for r in records if isinstance(r, dict) and _text(r.get("maturity_id")))
    for index, raw in enumerate(records):
        claim = f"maturities[{index}]"
        row = _metadata(raw, out, claim, issuer, as_of)
        if row is None:
            continue
        key, due = raw.get("maturity_id"), raw.get("due_at_ms")
        if not _text(key) or ids[key] != 1 or not _time(due):
            _block(out, claim, "MATURITY_ID_OR_TIME_INVALID")
            continue
        amount = _numeric(raw, "principal_due_usd", out, claim)
        row.update(maturity_id=key, due_at_ms=due, principal_due_usd=amount,
                   days_to_maturity=(due - as_of) / 86_400_000)
        out["maturities"].append(row)
    return _finish(out, out["current"] is not None or out["previous"] is not None or bool(out["maturities"]))


def _events(raw: Any, issuer: str, as_of: int, coverage: Any, *, management: bool) -> dict:
    out = _section()
    out["events"] = []
    records = _collection(raw, out, "events", issuer, as_of, coverage)
    ids = Counter(r.get("event_id") for r in records if isinstance(r, dict) and _text(r.get("event_id")))
    for index, record in enumerate(records):
        claim = f"events[{index}]"
        row = _metadata(record, out, claim, issuer, as_of)
        if row is None:
            continue
        key = record.get("event_id")
        fields = ("action_type", "action_ref") if management else ("source", "destination")
        if not _text(key) or ids[key] != 1 or any(not _text(record.get(f)) for f in fields):
            _block(out, claim, "EVENT_IDENTITY_OR_ROUTE_INVALID")
            continue
        row.update(event_id=key, **{f: record[f] for f in fields})
        if record.get("execution_time", "UNSPECIFIED") is None or record.get("aggregation_role") == "CUMULATIVE_NOT_ADDITIVE_WITH_CONTAINED_EVENTS":
            _block(out, claim, "PERIOD_AGGREGATE_NOT_REALIZED_CONVERSION")
            continue
        if "funding_stage" in record and not (
                record["funding_stage"] == "SETTLED" and _time(record.get("settlement_time"))
                and record["settlement_time"] <= record["effective_time"]
                and _text(record.get("settlement_basis_ref"))):
            _block(out, claim, "UNSETTLED_FUNDING_NOT_REALIZED_CONVERSION")
            continue
        # Superseded actions remain traceable but never enter active calculations.
        active = record.get("active_for_calculation")
        row["active_for_calculation"] = active is True
        if type(active) is not bool:
            _block(out, claim, "EVENT_ACTIVE_STATE_UNKNOWN")
        if not management:
            row["amount_usd"] = _numeric(record, "amount_usd", out, claim)
            basis = record.get("consequence_basis_ref")
            row["consequence_basis_ref"] = basis if _text(basis) else None
            for field in ("btc_change", "diluted_share_change", "senior_claim_change_usd",
                          "annual_carry_change_usd", "liquidity_change_usd"):
                row[field] = _numeric(record, field, out, claim, signed=True) if row["consequence_basis_ref"] else None
            if not row["consequence_basis_ref"]:
                _block(out, claim + ".economic_consequences", "CONSEQUENCE_BASIS_MISSING")
        out["events"].append(row)
    out["events"].sort(key=lambda row: (row["effective_time"], row["event_id"]))
    # No cross-event sum: accounting scopes may overlap even when IDs differ.
    return _finish(out, bool(out["events"]) or out.get("empty_reason") == "VERIFIED_NO_MATCH")


def _price(raw: Any, issuer: str, as_of: int) -> dict:
    out = _section()
    out.update(mnav=None, semantic_ref=None)
    meta = _metadata(raw, out, "price_financing_state", issuer, as_of, "AUDIT_REPLAY")
    if meta is None:
        return out
    semantic = meta["source_semantic"]
    if semantic["identity"] != "CRT_FORMAL_DILUTED_EQUITY_MNAV":
        _block(out, "mnav", "MNAV_SEMANTIC_LINE_NOT_FORMAL_CRT")
        return out
    valid = (raw.get("schema_version") == MNAV_SCHEMA_VERSION and raw.get("state") == "AVAILABLE"
             and raw.get("semantic_ref") == FORMAL_MNAV_REF and raw.get("evidence_alignment_state") == "VALIDATED"
             and raw.get("action_output") == "NONE" and raw.get("external_action_authority") == "NONE"
             and raw.get("external_action_performed") is False
             and raw.get("formula_version") == FORMULA_VERSION
             and raw.get("denominator_basis") == DENOMINATOR_BASIS
             and raw.get("asset_id") in ("MSTR", "ASST")
             and {"MSTR": "CIK-0001050446", "ASST": "CIK-0001920406"}.get(raw.get("asset_id")) == issuer)
    value = raw.get("mnav")
    if not valid or not _number(value) or value <= 0:
        _block(out, "mnav", "FORMAL_MNAV_EVIDENCE_NOT_VALIDATED")
        return out
    # Recompute from the four qualified components. An internally consistent
    # cap / NAV ratio cannot prove that NAV means BTC holdings market value.
    try:
        upstream = build_diluted_equity_mnav(
            asset_id=raw["asset_id"],
            diluted_equity_market_cap_usd=raw.get("diluted_equity_market_cap_usd"),
            asset_nav_usd=raw.get("asset_nav_usd"),
            diluted_shares=raw.get("diluted_shares"),
            equity_price_usd=raw.get("equity_price_usd"),
            btc_holdings=raw.get("btc_holdings"),
            btc_price_usd=raw.get("btc_price_usd"),
            share_basis_ref=raw.get("share_basis_ref"),
            input_evidence=raw.get("input_evidence"), as_of_ms=as_of,
            semantic_ref=FORMAL_MNAV_REF, evidence_alignment_state="VALIDATED",
        )
    except (ValueError, TypeError, OverflowError):
        _block(out, "mnav", "MNAV_UPSTREAM_INPUTS_INVALID")
        return out
    if upstream["state"] != "AVAILABLE":
        _block(out, "mnav", upstream["reason"])
        return out
    if not upstream["comparison_eligible"]:
        _block(out, "mnav", "MNAV_COMPARISON_INPUTS_UNQUALIFIED")
        return out
    if meta["effective_time"] != upstream.get("effective_time"):
        _block(out, "mnav", "MNAV_COMPONENT_EFFECTIVE_TIME_MISMATCH")
        return out
    if not _number(upstream["mnav"]) or not math.isclose(value, upstream["mnav"], rel_tol=1e-12):
        _block(out, "mnav", "MNAV_UPSTREAM_RESULT_MISMATCH")
        return out
    for key in ("diluted_equity_market_cap_usd", "btc_market_value_usd", "asset_nav_usd"):
        if (not _number(raw.get(key)) or not _number(upstream.get(key)) or
                not math.isclose(raw[key], upstream[key], rel_tol=1e-12)):
            _block(out, "mnav", "MNAV_UPSTREAM_RESULT_MISMATCH")
            return out
    out.update(deepcopy(upstream))
    out.update(meta)
    return _finish(out, True)


def build_net_bps_attribution(*, opening_btc: Any, closing_btc: Any,
                              opening_shares: Any, closing_shares: Any,
                              components: Any, semantic_state: str = "FORMAL") -> dict:
    """Evidence-only bridge from two verified per-share levels to explicit causes.

    It intentionally does not infer a missing residual: an unbound issuer
    semantic (notably Strive) is a blocked research candidate, never a metric.
    """
    labels = ("Market Translation", "Asset Action", "Claim Action", "Reserve Action", "Share Denominator")
    out = {"state": "BLOCKED", "unit": "NET_BPS", "components": {label: None for label in labels},
           "net_bps_change": None, "blockers": [], "classification": None}
    if semantic_state not in ("FORMAL", "RESEARCH_CANDIDATE"):
        out["blockers"].append("NET_BPS_SEMANTIC_UNBOUND_BLOCKED")
        return out
    out["classification"] = semantic_state
    numbers = (opening_btc, closing_btc, opening_shares, closing_shares)
    if not all(_number(value) and value >= 0 for value in numbers) or opening_shares <= 0 or closing_shares <= 0:
        out["blockers"].append("NET_BPS_LEVELS_INVALID")
        return out
    if not isinstance(components, dict) or any(not _number(components.get(label)) for label in labels):
        out["blockers"].append("NET_BPS_ATTRIBUTION_COMPONENTS_INCOMPLETE")
        return out
    out["components"] = {label: float(components[label]) for label in labels}
    out["net_bps_change"] = (closing_btc / closing_shares - opening_btc / opening_shares) * 10_000
    out["state"] = "RESEARCH_CANDIDATE" if semantic_state == "RESEARCH_CANDIDATE" else "AVAILABLE"
    return out


def validate_pit_replay(record: dict, *, issuer_id: str, replay_at: int, mode: str) -> dict:
    """Validate one record at a replay cutoff without calculating a claim."""
    section = _section()
    metadata = _metadata(record, section, "replay", issuer_id, replay_at, mode)
    return {"state": "AVAILABLE" if metadata else "BLOCKED", "mode": mode,
            "record": metadata, "blockers": section["blockers"]}


def admit_saylortracker_sensor(record: Any) -> dict:
    """Admit only a human-approved, offline research sensor; no crawler exists."""
    required = ("sensor_id", "admission_ref", "approved_by", "approved_at", "coverage")
    if not isinstance(record, dict) or any(not _text(record.get(key)) for key in required):
        return {"state": "BLOCKED", "code": "SENSOR_ADMISSION_RECORD_INVALID"}
    if record.get("source_class") != "RESEARCH_SECONDARY" or record.get("collection_method") != "OFFLINE_CSV_IMPORT":
        return {"state": "BLOCKED", "code": "SAYLORTRACKER_RESEARCH_ONLY_OFFLINE_ONLY"}
    return {"state": "ADMITTED", **{key: record[key] for key in required},
            "source_class": "RESEARCH_SECONDARY", "collection_method": "OFFLINE_CSV_IMPORT"}


def import_saylortracker_offline_csv(csv_text: str, admission_record: dict, *, retrieval_time: int) -> dict:
    """Parse supplied bytes only; provenance and raw hash make it audit-replayable."""
    admission = admit_saylortracker_sensor(admission_record)
    if admission["state"] != "ADMITTED" or not isinstance(csv_text, str) or not _time(retrieval_time):
        return {"state": "BLOCKED", "code": "OFFLINE_CSV_IMPORT_INVALID"}
    digest = hashlib.sha256(csv_text.encode("utf-8")).hexdigest()
    rows = []
    for row in csv.DictReader(StringIO(csv_text)):
        try:
            effective = int(row["effective_time"])
            disclosure = int(row["disclosure_time"])
            first_seen = int(row["first_seen_time"])
        except (KeyError, TypeError, ValueError):
            return {"state": "BLOCKED", "code": "OFFLINE_CSV_CLOCKS_INVALID"}
        rows.append({**row, "effective_time": effective, "disclosure_time": disclosure,
                     "first_seen_time": first_seen, "retrieval_time": retrieval_time,
                     "provenance": admission["admission_ref"], "raw_hash": digest,
                     "coverage": admission["coverage"], "source_class": "RESEARCH_SECONDARY",
                     "formula_version": "LEGACY_UNQUALIFIED",
                     "formula_qualification": "UNPROVEN_COMPONENTS",
                     "source_semantic": {"identity": "STRATEGYTRACKER_DILUTED_MNAV_RESEARCH", "version": "OFFLINE_CSV_V1",
                         "effective_from": effective, "effective_to": None}})
    return {"state": "RESEARCH_SECONDARY", "sensor": admission, "raw_hash": digest,
            "retrieval_time": retrieval_time, "first_seen_time": min((row["first_seen_time"] for row in rows), default=None),
            "coverage": admission["coverage"], "rows": rows, "trading_threshold_eligible": False,
            "formula_version": "LEGACY_UNQUALIFIED", "formal_history_eligible": False}


# Historical call sites remain callable; newly imported records use the corrected
# source identity. Existing stored legacy observations are not rewritten.
admit_strategytracker_sensor = admit_saylortracker_sensor
import_strategytracker_offline_csv = import_saylortracker_offline_csv


def build_treasury_company_ct(*, issuer_id: str, as_of_ms: int,
        asset_history: Any = None, funding_instruments: Any = None,
        burden_current: Any = None, burden_previous: Any = None,
        maturities: Any = None, capital_conversion_events: Any = None,
        management_events: Any = None, price_financing_state: Any = None,
        coverage: Any = None, source_binding: Any = None,
        preferred_funding_events: Any = None, fixed_obligations: Any = None) -> dict:
    """Synthesize five independent organs. `_pct` changes are fractions (0.1 = 10%)."""
    if not _text(issuer_id) or not _time(as_of_ms):
        raise ValueError("issuer_id and positive integer as_of_ms are required")
    issuer_id = issuer_id.strip()
    coverage = coverage if isinstance(coverage, dict) else {}
    organs = {
        "per_share_asset_engine": _asset(asset_history, issuer_id, as_of_ms),
        "funding_engine": _funding(funding_instruments, issuer_id, as_of_ms, coverage.get("funding")),
        "capital_burden_resilience": _burden(burden_current, burden_previous, maturities, issuer_id, as_of_ms, coverage.get("maturities")),
        "capital_conversion": _events(capital_conversion_events, issuer_id, as_of_ms, coverage.get("capital_conversion"), management=False),
        "management_evidence": _events(management_events, issuer_id, as_of_ms, coverage.get("management"), management=True),
    }
    if isinstance(source_binding, dict):
        facts = []
        observations = source_binding.get("observations", [])
        if not isinstance(observations, list):
            _block(organs["funding_engine"], "reported_financing_fact", "SOURCE_BINDING_OBSERVATIONS_INVALID")
            observations = []
        for fact in observations:
            if not isinstance(fact, dict) or fact.get("claim") not in {
                    "ATM_PROGRAM_TERMS", "REPORTED_FINANCING_CASH_FLOWS", "SATS_RESERVE_TERMS"}:
                continue
            if _metadata(fact, organs["funding_engine"], "reported_financing_fact", issuer_id, as_of_ms, "AUDIT_REPLAY"):
                facts.append(deepcopy(fact))
        if facts:
            organs["funding_engine"]["reported_financing_facts"] = facts
        period_facts = reported_period_capital_flows(observations, issuer_id=issuer_id, as_of_ms=as_of_ms)
        if period_facts:
            organs["funding_engine"]["reported_period_capital_flows"] = period_facts
        if organs["funding_engine"]["state"] == "AVAILABLE" and organs["funding_engine"]["blockers"]:
            organs["funding_engine"]["state"] = "PARTIAL"
    if preferred_funding_events is not None:
        organs["funding_engine"]["preferred_funding_attribution"] = build_preferred_funding_attribution(
            events=preferred_funding_events, issuer_id=issuer_id, as_of_ms=as_of_ms)
    if fixed_obligations is not None:
        organs["capital_burden_resilience"]["fixed_obligation_windows"] = build_fixed_obligation_windows(
            burden=burden_current, obligations=fixed_obligations, issuer_id=issuer_id,
            as_of_ms=as_of_ms, coverage=coverage.get("fixed_obligations"), maturities=maturities)
    for organ, field in (("funding_engine", "preferred_funding_attribution"),
                         ("capital_burden_resilience", "fixed_obligation_windows")):
        section = organs[organ]
        if field in section and section[field]["blockers"]:
            section["blockers"].extend({**b, "claim": field + "." + b["claim"]} for b in section[field]["blockers"])
            if section["state"] == "AVAILABLE":
                section["state"] = "PARTIAL"
    price = _price(price_financing_state, issuer_id, as_of_ms)
    sections = {**organs, "price_financing_state": price}
    blockers = [{"section": name, **blocker} for name, section in sections.items() for blocker in section["blockers"]]
    if isinstance(source_binding, dict):
        blockers.extend({"section": "source_binding", **b} for b in source_binding.get("blockers", []))
    states = [section["state"] for section in sections.values()]
    return {"schema_version": SCHEMA_VERSION, "issuer_id": issuer_id, "as_of_ms": as_of_ms,
            "state": "COMPLETE" if all(s == "AVAILABLE" for s in states) else (
                "BLOCKED" if all(s == "BLOCKED" for s in states) else "PARTIAL"),
            "organs": organs, "price_financing_state": price, "blockers": blockers,
            "source_binding": deepcopy(source_binding),
            "reflexivity_diagnosis": {"state": "GPT_JUDGMENT_REQUIRED"},
            "action_output": "NONE", "external_action_authority": "NONE", "external_action_performed": False}


def add_treasury_company_ct(pack: dict, ct_input: dict) -> None:
    """Called by the pack builder before hashing; no parallel top-level surface."""
    ct = build_treasury_company_ct(**ct_input)
    if ct["as_of_ms"] > pack["generated_at_ms"]:
        raise ValueError("CT as-of must not be later than Evidence Pack generation")
    common = {"overlay_id": SCHEMA_VERSION, "overlay_type": OVERLAY_TYPE,
              "issuer_id": ct["issuer_id"], "as_of_ms": ct["as_of_ms"]}
    for name, section in {**ct["organs"], "price_financing_state": ct["price_financing_state"]}.items():
        if name in ("capital_conversion", "management_evidence"):
            for event in section["events"]:
                pack["decision_relevant_events"]["items"].append({
                    **common, "ct_section": name, **deepcopy(event),
                    "source_event_id": event["event_id"],
                    "event_id": f"{SCHEMA_VERSION}:{ct['issuer_id']}:{name}:{event['event_id']}",
                })
        pack["asset_facts"]["items"].append({**common,
            "asset_fact_id": f"{SCHEMA_VERSION}:{ct['issuer_id']}:{name}",
            "fact_type": "TREASURY_COMPANY_CT", "ct_section": name, "evidence": deepcopy(section)})
    if ct.get("source_binding") is not None:
        pack["asset_facts"]["items"].append({**common,
            "asset_fact_id": f"{SCHEMA_VERSION}:{ct['issuer_id']}:source_binding",
            "fact_type": "ISSUER_CT_SOURCE_BINDING", "evidence": ct["source_binding"]})
    for blocker in ct["blockers"]:
        pack["blockers"]["items"].append({**common, **blocker, "scope": "CALCULATION",
            "affected_ids": [f"{ct['issuer_id']}:{blocker['section']}:{blocker['claim']}"],
            "reason": blocker["code"]})
    for name in ("asset_facts", "decision_relevant_events", "blockers"):
        section = pack[name]
        relevant = ([ct["organs"][key] for key in ("capital_conversion", "management_evidence")]
                    if name == "decision_relevant_events" else [*ct["organs"].values(), ct["price_financing_state"]])
        complete = all(row["state"] == "AVAILABLE" for row in relevant)
        # Keep the original contributor hash explicit; it must not masquerade
        # as a digest of a section whose items have now changed.
        if "overlay_hash" in section:
            section["upstream_overlay_hash"] = section.pop("overlay_hash")
        section["ct_contribution"] = {**common, "state": "COMPLETE" if complete else "PARTIAL",
                                      "reflexivity_diagnosis": ct["reflexivity_diagnosis"]}
        if section["items"]:
            section.pop("empty_reason", None)
        if name == "blockers" and ct["blockers"]:
            section["section_state"] = "BLOCKED"
        elif name != "blockers" and not complete and section["section_state"] == "READY":
            section["section_state"] = "PARTIAL"
        if name != "blockers" and section.get("coverage_state") == "COMPLETE" and any(
                row.get("coverage_state", "COMPLETE") != "COMPLETE" for row in relevant):
            section["coverage_state"] = "PARTIAL"
    material = {name: pack[name] for name in ("asset_facts", "decision_relevant_events", "blockers")}
    digest = hashlib.sha256(json.dumps(material, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    for section in material.values():
        section["overlay_hash"] = digest


# Context extends CT's validated organs; it owns neither NAV composition nor a
# second fact store. Change percentages remain fractions; CDF ranks are 0..100.
VALUATION_VERSION = "CRT_TREASURY_VALUATION_CONTEXT_V0.1"
DAY_MS = 86_400_000
MIN_BASELINE_COUNT = 20
FORMAL_IDENTITY = "CRT_FORMAL_DILUTED_EQUITY_MNAV"
RESEARCH_IDENTITY = "STRATEGYTRACKER_DILUTED_MNAV_RESEARCH"
LEGACY_RESEARCH_IDENTITY = "SAYLORTRACKER_DILUTED_MNAV_RESEARCH"
OFFICIAL_CLASSES = {"ISSUER", "SEC", "VERIFIED_DETERMINISTIC"}
ISSUERS = {"MSTR": "CIK-0001050446", "ASST": "CIK-0001920406"}


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def _claim(reason: str) -> dict:
    return {"state": "BLOCKED", "value": None, "reason": reason}


def _valuation_row(raw: Any, asset: str, as_of: int, out: dict) -> dict | None:
    meta = _metadata(raw, out, "mnav_history", ISSUERS[asset], as_of, "AUDIT_REPLAY")
    if meta is None:
        return None
    identity = meta["source_semantic"]["identity"]
    if identity not in {FORMAL_IDENTITY, RESEARCH_IDENTITY, LEGACY_RESEARCH_IDENTITY}:
        _block(out, "mnav_history", "DILUTED_MNAV_SEMANTIC_MISMATCH")
        return None
    if not _text(raw.get("basis_ref")) or raw.get("asset_id") != asset:
        _block(out, "mnav_history", "MNAV_ASSET_OR_BASIS_UNBOUND")
        return None
    if (raw.get("schema_version") != MNAV_SCHEMA_VERSION
            or raw.get("formula_version") != FORMULA_VERSION
            or raw.get("denominator_basis") != DENOMINATOR_BASIS
            or raw.get("semantic_ref") != FORMAL_MNAV_REF):
        # Preserve reported history under its original explicit qualification.
        # An unverified old denominator is never relabelled by changing a tag.
        out["legacy_mnav_observations"].append({**meta,
            "asset_id": asset, "basis_ref": raw["basis_ref"],
            "reported_mnav": raw.get("mnav") if _number(raw.get("mnav")) else None,
            "reported_schema_version": raw.get("schema_version"),
            "reported_formula_version": raw.get("formula_version"),
            "reported_semantic_ref": raw.get("semantic_ref"),
            "denominator_basis": raw.get("denominator_basis", "LEGACY_UNPROVEN"),
            "qualification": "LEGACY_RESEARCH_ONLY_NOT_CURRENT_FORMAL_MNAV"})
        _block(out, "mnav_history", "MNAV_LEGACY_FORMULA_NOT_ADMITTED")
        return None
    if identity == FORMAL_IDENTITY:
        if raw.get("source_class") not in OFFICIAL_CLASSES:
            _block(out, "mnav_history", "OFFICIAL_INPUTS_REQUIRED")
            return None
        price = _price(raw, ISSUERS[asset], as_of)
        out["blockers"].extend(price["blockers"])
        value = price["mnav"]
        authority = "FORMAL_ACTION_CRITICAL"
    else:
        # Same formula does not upgrade a secondary source to formal authority.
        # Recompute its components rather than trusting a tracker ratio/tag.
        calculated = validate_diluted_mnav_evidence(raw, as_of_ms=as_of, asset_id=asset)
        value = raw.get("mnav")
        if not calculated.get("comparison_eligible"):
            _block(out, "mnav_history", "RESEARCH_MNAV_FORMULA_COMPONENTS_UNQUALIFIED")
            return None
        authority = "RESEARCH_SECONDARY_EVIDENCE"
    if not _number(value) or value <= 0:
        _block(out, "mnav_history", "MNAV_VALUE_INVALID")
        return None
    return {**meta, "asset_id": asset, "basis_ref": raw["basis_ref"],
            "mnav": value, "evidence_authority": authority,
            **{key: deepcopy(raw.get(key)) for key in (
                "formula_version", "denominator_basis", "semantic_ref", "share_basis_ref",
                "schema_version", "state", "evidence_alignment_state",
                "diluted_shares", "equity_price_usd", "btc_holdings", "btc_price_usd",
                "btc_market_value_usd", "diluted_equity_market_cap_usd", "input_evidence")}}


def _valuation_history(raw: Any, asset: str, as_of: int, out: dict) -> list:
    if not isinstance(raw, list):
        _block(out, "mnav_history", "MNAV_HISTORY_MISSING")
        return []
    # Only already retrieved records enter this local, reproducible view. Future
    # records are not holes in the current view; invalid visible records are.
    visible = [r for r in raw if not isinstance(r, dict) or
               not _time(r.get("retrieval_time")) or r["retrieval_time"] <= as_of]
    if any(not isinstance(r, dict) or not _time(r.get("effective_time")) for r in visible):
        _block(out, "mnav_history", "MNAV_HISTORY_TIME_UNKNOWN")
        return []
    groups = {}
    for r in visible:
        groups.setdefault(r["effective_time"], []).append(r)
    rows = []
    for at, group in sorted(groups.items()):
        candidates = []
        for r in group:
            row = _valuation_row(r, asset, as_of, out)
            if (r.get("schema_version") == MNAV_SCHEMA_VERSION
                    and r.get("formula_version") == FORMULA_VERSION
                    and r.get("denominator_basis") == DENOMINATOR_BASIS
                    and r.get("semantic_ref") == FORMAL_MNAV_REF):
                candidates.append(row)
        # A retained old version is not a second current-formula observation.
        # Conflicting/duplicate current declarations still block this point;
        # a latest legacy-only point remains a hole, never a fallback.
        row = candidates[0] if len(candidates) == 1 else None
        if len(candidates) > 1:
            _block(out, "mnav_history", "DUPLICATE_MNAV_TIME")
        rows.append(row)
    return rows


def _same_valuation_basis(a: dict, b: dict) -> bool:
    # The legacy label stays valid but is not silently pooled with new history.
    return (a["basis_ref"] == b["basis_ref"] and
            all(a.get(k) == b.get(k) and a.get(k) is not None for k in (
                "formula_version", "denominator_basis", "share_basis_ref")) and
            a["input_evidence"]["diluted_shares"]["dilution_scope"]
                == b["input_evidence"]["diluted_shares"]["dilution_scope"] and
            all(a["source_semantic"][k] == b["source_semantic"][k]
                for k in ("identity", "version")))


def _cdf(current: dict | None, baseline: list, *, reason: str = "INSUFFICIENT_BASELINE") -> dict:
    result = {**_claim(reason), "baseline_count": len(baseline),
        "history_start": baseline[0]["effective_time"] if baseline else None,
        "history_end": baseline[-1]["effective_time"] if baseline else None,
        "current_value": current["mnav"] if current else None,
        "source_semantic": current["source_semantic"] if current else None,
        "calculation_version": "EMPIRICAL_CDF_LE_V1_MIN20",
        "baseline": deepcopy(baseline)}
    if current and len(baseline) >= MIN_BASELINE_COUNT:
        result.update(state="AVAILABLE", reason="PIT_COMPARABLE_BASELINE",
            value=100 * sum(r["mnav"] <= current["mnav"] for r in baseline) / len(baseline))
    return result


def build_preferred_funding_attribution(*, events: Any, issuer_id: str, as_of_ms: int) -> dict:
    """Per-event research accounting, never aggregate possibly overlapping events."""
    out = _section()
    out.update(research_only=True, events=[])
    if not isinstance(events, list) or not events:
        _block(out, "preferred_funding_attribution", "VERIFIED_PREFERRED_EVENTS_MISSING")
        return out
    ids = Counter(r.get("event_id") for r in events if isinstance(r, dict) and _text(r.get("event_id")))
    for raw in events:
        meta = _metadata(raw, out, "preferred_event", issuer_id, as_of_ms, "AUDIT_REPLAY")
        if meta is None:
            continue
        key = raw.get("event_id")
        if (not _text(key) or ids[key] != 1 or raw.get("source_class") not in OFFICIAL_CLASSES
                or meta["source_semantic"]["identity"] in {RESEARCH_IDENTITY, LEGACY_RESEARCH_IDENTITY}
                or (raw.get("active_for_calculation") is not True and raw.get("funding_stage") not in {"ANNOUNCED", "PRICED", "SETTLED"})
                or not _text(raw.get("consequence_basis_ref"))):
            _block(out, "preferred_event", "PREFERRED_EVENT_UNBOUND")
            continue
        row = {**meta, "event_id": key, "basis_ref": raw["consequence_basis_ref"],
               "calculation_inputs": {}, "effective_preferred_funding_cost": None,
               "claim_adjusted_reserve_delta_usd": None, "components": {}}
        stage = raw.get("funding_stage", "LEGACY_UNSPECIFIED")
        row["funding_stage"] = stage
        row["settlement_time"] = raw.get("settlement_time")
        if stage == "SETTLED":
            row["component_evidence"] = {}
        if stage != "LEGACY_UNSPECIFIED":
            row["conditional_terms"] = deepcopy(raw.get("conditional_terms"))
            settled = (stage == "SETTLED" and _time(raw.get("settlement_time"))
                and raw["settlement_time"] <= raw["effective_time"]
                and _text(raw.get("settlement_basis_ref")))
            accounting_qualified = (settled and raw.get("active_for_calculation") is True
                and raw.get("net_proceeds_verification_state") == "VALIDATED"
                and _text(raw.get("net_proceeds_basis_ref"))
                and _number(raw.get("verified_net_proceeds_usd")) and raw["verified_net_proceeds_usd"] > 0)
            row["realized_accounting_state"] = "AVAILABLE" if accounting_qualified else "BLOCKED"
            if not settled or raw.get("active_for_calculation") is not True:
                row["components"] = {k: None for k in (
                    "ASSET_ACTION", "CLAIM_ACTION", "CARRY", "RESERVE_ACTION", "SHARE_DENOMINATOR")}
                if stage == "SETTLED":
                    row.update(deployment_attribution_state="BLOCKED", round_accounting=deepcopy(raw.get("round_accounting")))
                _block(out, key + ".settlement", "SETTLED_NET_ACCOUNTING_UNBOUND" if settled else
                    "SETTLED_SOURCE_REQUIRED" if stage in {"ANNOUNCED", "PRICED", "SETTLED"} else "FUNDING_STAGE_UNKNOWN")
                out["events"].append(row)
                continue
        else:
            row["realized_accounting_state"] = "LEGACY_NOT_SETTLEMENT_PROOF"
        for label, field in (("ASSET_ACTION", "btc_change"), ("CLAIM_ACTION", "senior_claim_change_usd"),
                ("CARRY", "annual_carry_change_usd"), ("RESERVE_ACTION", "liquidity_change_usd"),
                ("SHARE_DENOMINATOR", "diluted_share_change")):
            # A closing/net receipt is not proof of each economic consequence.
            # Reuse CT source/four-clock validation per fact, independently of
            # the round's net accounting and financing-to-deployment causality.
            qualified = True
            if stage == "SETTLED":
                inputs = raw.get("input_evidence")
                proof = inputs.get(field) if isinstance(inputs, dict) else None
                evidence = _metadata(proof, out, key + "." + field, issuer_id, as_of_ms, "AUDIT_REPLAY")
                qualified = bool(evidence and proof.get("source_class") in OFFICIAL_CLASSES
                    and evidence["source_semantic"]["identity"] not in {RESEARCH_IDENTITY, LEGACY_RESEARCH_IDENTITY}
                    and proof.get("event_id") == key
                    and evidence["effective_time"] == row["effective_time"]
                    and _text(proof.get("basis_ref"))
                    and _number(proof.get("value")) and _number(raw.get(field))
                    and proof["value"] == raw[field])
                if qualified:
                    row["component_evidence"][label] = {**evidence, "source_class": proof["source_class"],
                        "event_id": key, "basis_ref": proof["basis_ref"], "value": proof["value"]}
                else:
                    _block(out, key + "." + field, "COMPONENT_SOURCE_SCOPE_OR_VALUE_UNPROVEN")
            row["components"][label] = _numeric(raw, field, out, key, signed=True) if qualified else None
            row["calculation_inputs"][field] = row["components"][label]
        proceeds = raw.get("verified_net_proceeds_usd")
        annual = raw.get("annual_preferred_distributions_usd")
        net_proceeds_qualified = (raw.get("net_proceeds_verification_state") == "VALIDATED"
            and _text(raw.get("net_proceeds_basis_ref")))
        if (net_proceeds_qualified
                and _text(raw.get("cost_basis_ref"))
                and _number(proceeds) and proceeds > 0 and _number(annual) and annual >= 0):
            row["effective_preferred_funding_cost"] = _calc(out, key + ".cost",
                [annual, proceeds], lambda a, b: a / b)
            row["calculation_inputs"].update(verified_net_proceeds_usd=proceeds,
                annual_preferred_distributions_usd=annual,
                net_proceeds_basis_ref=raw["net_proceeds_basis_ref"], cost_basis_ref=raw["cost_basis_ref"])
        else:
            _block(out, key + ".cost", "VERIFIED_NET_PROCEEDS_AND_COST_BASIS_REQUIRED")
        # Annual run-rate is context, not today's liability. No future carry is
        # subtracted; only explicitly verified, realized reserve/claim deltas.
        if raw.get("reserve_change_state") == "REALIZED_VERIFIED":
            row["claim_adjusted_reserve_delta_usd"] = _calc(out, key + ".reserve",
                [row["components"]["RESERVE_ACTION"], row["components"]["CLAIM_ACTION"]], lambda a, b: a - b)
        else:
            _block(out, key + ".reserve", "REALIZED_RESERVE_CHANGE_REQUIRED")
        if stage == "SETTLED":
            accounting = raw.get("round_accounting")
            row["round_accounting"] = deepcopy(accounting) if isinstance(accounting, dict) else None
            fields = ("gross_proceeds_usd", "fees_usd", "new_claims_usd", "extinguished_claims_usd",
                "btc_purchase_usd", "other_asset_deployment_usd", "old_claim_retirement_cash_usd",
                "undeployed_cash_usd")
            values = {f: accounting.get(f) for f in fields} if isinstance(accounting, dict) else {}
            bound = (net_proceeds_qualified and isinstance(accounting, dict) and _text(accounting.get("funding_round_id"))
                and _text(accounting.get("attribution_basis_ref"))
                and all(_number(values.get(f)) and values[f] >= 0 for f in fields)
                and _number(proceeds) and proceeds > 0)
            reconciled = bool(bound and math.isclose(values["gross_proceeds_usd"]-values["fees_usd"], proceeds, abs_tol=.01)
                and math.isclose(sum(values[f] for f in ("btc_purchase_usd", "other_asset_deployment_usd",
                    "old_claim_retirement_cash_usd", "undeployed_cash_usd")), proceeds, abs_tol=.01)
                and _number(row["components"]["CLAIM_ACTION"])
                and math.isclose(values["new_claims_usd"]-values["extinguished_claims_usd"],
                    row["components"]["CLAIM_ACTION"], abs_tol=.01))
            row["deployment_attribution_state"] = "SOURCE_BOUND_RECONCILED" if reconciled else "BLOCKED"
            if not reconciled:
                _block(out, key + ".deployment", "ROUND_NET_USES_CLAIMS_AND_ATTRIBUTION_REQUIRED")
            # V1.44: compare equal net funding against no issuance, assuming
            # unchanged nominal claims and annual distributions, zero cash
            # yield and no subsequent financing. Do not infer a pure round
            # from a refinancing, mixed deployment, or unproved share scope.
            annual = row["calculation_inputs"].get("annual_preferred_distributions_usd")
            comp = row["components"]
            if (row["realized_accounting_state"] == "AVAILABLE" and reconciled
                    and values["new_claims_usd"] > 0
                    and 0 <= values["undeployed_cash_usd"] <= proceeds
                    and all(values[k] == 0 for k in ("extinguished_claims_usd",
                        "old_claim_retirement_cash_usd", "other_asset_deployment_usd"))
                    and comp["SHARE_DENOMINATOR"] == 0 and "SHARE_DENOMINATOR" in row["component_evidence"]
                    and _number(annual) and annual >= 0 and comp["CARRY"] == annual
                    and "CARRY" in row["component_evidence"]
                    and "CLAIM_ACTION" in row["component_evidence"]
                    and comp["CLAIM_ACTION"] == values["new_claims_usd"]):
                claims, cash = values["new_claims_usd"], values["undeployed_cash_usd"]
                def route(held):
                    invested = proceeds - held
                    return {"cash_held_usd": held,
                            "btc_deployment_usd": invested,
                            "immediate_flat_btc_residual_delta_usd": proceeds-claims,
                            "one_year_flat_btc_residual_delta_usd": proceeds-claims-annual,
                            "one_year_btc_break_even_factor": (claims+annual-held)/invested
                                if invested > 0 else None}
                candidates = {"ALL_BTC": route(0), "REPORTED_CASH_BTC_MIX": route(cash),
                              "ALL_CASH": route(proceeds)}
                if all(v is None or _number(v) for entry in candidates.values() for v in entry.values()):
                    row["economic_competition"] = {"qualification": "RESEARCH_ONLY",
                        "baseline": "NO_ISSUANCE_SAME_SHARE_SCOPE",
                        "net_proceeds_usd": proceeds, "new_nominal_claims_usd": claims,
                        "annual_distributions_usd": annual, "horizon_years": 1,
                        "routes": candidates, "action_output": "NONE",
                        "limitation": "CONDITIONAL_NOMINAL_RESIDUAL_NOT_CAUSAL_RETURN_OR_SOLVENCY"}
        out["events"].append(row)
    return _finish(out, bool(out["events"]))


def build_fixed_obligation_windows(*, burden: Any, obligations: Any, issuer_id: str,
        as_of_ms: int, coverage: Any = None, maturities: Any = None) -> dict:
    """Dated known obligations vs qualified cash, not a survival forecast.

    A complete schedule is needed to claim sufficiency. A known subtotal may
    establish a minimum shortfall, never a complete funded/no-gap conclusion.
    Annual undeclared carry is not silently prorated into confirmed payments.
    """
    out = _section()
    out.update(as_of_ms=as_of_ms, confirmed=[], undeclared_terms_scenarios=[], windows=[],
        first_proven_shortfall_date_ms=None, action_output="NONE")
    cash = _burden_snapshot(burden, out, "liquidity", issuer_id, as_of_ms)
    usable = None
    if (cash and cash["retrieval_time"] <= as_of_ms and cash.get("cash_usability_basis_ref") and isinstance(burden, dict)
            and _time(burden.get("liquidity_valid_until_ms"))
            and burden["liquidity_valid_until_ms"] >= as_of_ms
            and _text(burden.get("liquidity_validity_basis_ref"))):
        usable = cash["usable_liquidity_usd"]
    if usable is None:
        _block(out, "liquidity", "CURRENT_USABLE_LIQUIDITY_REQUIRED")
    out["qualified_usable_liquidity_usd"] = usable
    out["liquidity_evidence"] = cash
    liquidity_complete = bool(usable is not None and burden.get("liquidity_coverage_state") == "COMPLETE"
        and burden.get("liquidity_scope_ref") == "ALL_USABLE_LIQUIDITY"
        and not any(b["claim"].endswith((".reserve", ".liquidity")) for b in out["blockers"]))
    out["liquidity_complete"] = liquidity_complete
    if not liquidity_complete:
        _block(out, "liquidity", "COMPLETE_USABLE_LIQUIDITY_SCOPE_REQUIRED_FOR_COMPANY_SHORTFALL")
    cover = _metadata(coverage, out, "coverage", issuer_id, as_of_ms, "AUDIT_REPLAY")
    complete = bool(cover and coverage.get("coverage_state") == "COMPLETE"
        and coverage.get("scope_ref") == "ALL_FIXED_OBLIGATIONS"
        and _time(coverage.get("covered_until_ms")) and coverage["covered_until_ms"] >= as_of_ms+180*DAY_MS)
    raw_rows = list(obligations) if isinstance(obligations, list) else []
    if maturities is not None and not isinstance(maturities, list):
        complete = False
    # Reuse the existing maturity records. A shared economic payment reference
    # prevents an interest/dividend schedule from counting the same principal twice.
    for raw in maturities if isinstance(maturities, list) else []:
        raw_rows.append({**raw, "amount_usd": raw.get("principal_due_usd"),
            "amount_basis_ref": raw.get("amount_basis_ref", raw.get("basis_ref")),
            "obligation_kind": "DEBT_PRINCIPAL", "recognition": "CONFIRMED"} if isinstance(raw, dict) else raw)
    ids = Counter(r.get("payment_reference") for r in raw_rows if isinstance(r, dict) and _text(r.get("payment_reference")))
    for raw in raw_rows:
        row = _metadata(raw, out, "obligation", issuer_id, as_of_ms, "AUDIT_REPLAY")
        if not row:
            complete = False
            continue
        key, due, amount = raw.get("payment_reference"), raw.get("due_at_ms"), raw.get("amount_usd")
        state, kind = raw.get("recognition"), raw.get("obligation_kind")
        if (not _text(key) or ids[key] != 1 or not _time(due) or due <= as_of_ms
                or not _number(amount) or amount < 0 or not _text(raw.get("amount_basis_ref"))
                or raw.get("source_class") not in OFFICIAL_CLASSES
                or kind not in {"PREFERRED_DIVIDEND", "DEBT_INTEREST", "DEBT_PRINCIPAL"}
                or state not in {"CONFIRMED", "UNDECLARED_TERMS_SCENARIO"}
                or (kind == "PREFERRED_DIVIDEND" and not (
                    _time(raw.get("security_outstanding_at_ms")) and raw["security_outstanding_at_ms"] <= as_of_ms))):
            _block(out, "obligation", "PAYMENT_ID_TIME_AMOUNT_OR_ISSUANCE_UNQUALIFIED")
            complete = False
            continue
        row.update(payment_reference=key, due_at_ms=due, amount_usd=amount,
            obligation_kind=kind, recognition=state, security_id=raw.get("security_id"))
        out["confirmed" if state == "CONFIRMED" else "undeclared_terms_scenarios"].append(row)
    if not isinstance(obligations, list):
        complete = False
    out["schedule_complete"] = complete
    if not complete:
        _block(out, "coverage", "COMPLETE_DATED_FIXED_OBLIGATION_SCHEDULE_REQUIRED")
    # Carry eligibility (in particular a dividend/interest-only USD Reserve)
    # does not establish permission to repay principal. The explicit basis must
    # cover the entire included liquidity pool under this validated snapshot.
    # Each included component needs independently source-validated use rights,
    # bound to this balance snapshot, not merely a carry attestation or flag.
    principal_evidence = []
    required_components = {"USD_CASH": cash["usd_cash_usd"]} if usable is not None else {}
    if required_components and cash["coverage_basis"] == "USD_CASH_PLUS_SEPARATE_USABLE_RESERVE":
        required_components["USD_RESERVE"] = cash["usd_reserve_usd"]
    proofs = burden.get("principal_usability_evidence") if isinstance(burden, dict) else None
    covered = set()
    proofs_valid = isinstance(proofs, list) and bool(proofs)
    for raw in proofs if isinstance(proofs, list) else []:
        row = _metadata(raw, out, "liquidity.principal", issuer_id, as_of_ms, "AUDIT_REPLAY")
        if row is None:
            proofs_valid = False
            continue
        component = raw.get("component")
        semantic_end = row["source_semantic"]["effective_to"]
        if (not required_components or not _text(component) or component not in required_components or component in covered
                or raw.get("source_class") not in OFFICIAL_CLASSES
                or raw.get("permitted_use") != "DEBT_PRINCIPAL"
                or not _text(raw.get("basis_ref"))
                or raw["basis_ref"] != burden.get("principal_usability_basis_ref")
                or raw.get("liquidity_source_ref") != cash["source_ref"]
                or not _time(raw.get("liquidity_effective_time"))
                or raw["liquidity_effective_time"] != cash["effective_time"]
                or not _number(raw.get("amount_usd"))
                or raw["amount_usd"] != required_components[component]
                or not _time(raw.get("valid_until_ms")) or raw["valid_until_ms"] < as_of_ms
                or (semantic_end is not None and semantic_end < as_of_ms)):
            proofs_valid = False
            _block(out, "liquidity.principal", "PRINCIPAL_SOURCE_SCOPE_OR_VALIDITY_UNPROVEN")
            continue
        covered.add(component)
        row.update({key: raw[key] for key in ("source_class", "basis_ref", "permitted_use",
            "component", "amount_usd", "liquidity_source_ref", "liquidity_effective_time", "valid_until_ms")})
        principal_evidence.append(row)
    out["principal_usability_evidence"] = principal_evidence
    principal_qualified = bool(usable is not None and proofs_valid
        and covered == set(required_components)
        and burden.get('liquidity_usable_for_principal') is True
        and _text(burden.get('principal_usability_basis_ref')))
    out['principal_liquidity_qualified'] = principal_qualified
    out['principal_usability_basis_ref'] = burden.get('principal_usability_basis_ref') if principal_qualified else None
    principal_dates = [r['due_at_ms'] for r in out['confirmed'] if r['obligation_kind'] == 'DEBT_PRINCIPAL']
    if principal_dates and not principal_qualified:
        _block(out, 'liquidity.principal', 'PRINCIPAL_USE_OF_INCLUDED_LIQUIDITY_UNPROVEN')

    def purpose_qualified(until):
        return principal_qualified or not any(due <= until for due in principal_dates)

    cumulative = 0
    for due in sorted({r["due_at_ms"] for r in out["confirmed"]}):
        cumulative += sum(r["amount_usd"] for r in out["confirmed"] if r["due_at_ms"] == due)
        if liquidity_complete and purpose_qualified(due) and cumulative > usable:
            out["first_proven_shortfall_date_ms"] = due
            break
    for days in (30, 90, 180):
        end = as_of_ms+days*DAY_MS
        subtotal = sum(r["amount_usd"] for r in out["confirmed"] if r["due_at_ms"] <= end)
        scenario = sum(r["amount_usd"] for r in out["undeclared_terms_scenarios"] if r["due_at_ms"] <= end)
        purpose = purpose_qualified(end)
        out["windows"].append(dict(days=days, known_confirmed_subtotal_usd=subtotal,
            confirmed_total_usd=subtotal if complete else None,
            undeclared_terms_scenario_usd=scenario,
            liquidity_use_qualified=purpose,
            known_cash_only_gap_usd=max(0, subtotal-usable) if usable is not None and purpose else None,
            proven_minimum_shortfall_usd=max(0, subtotal-usable) if liquidity_complete and purpose else None,
            complete_schedule_balance_usd=usable-subtotal if liquidity_complete and complete and purpose else None))
    return _finish(out, bool(out["confirmed"] or out["undeclared_terms_scenarios"] or usable is not None))


def build_treasury_valuation_context(*, asset_id: str, as_of_ms: int,
        mnav_history: Any = None, asset_history: Any = None,
        preferred_funding_events: Any = None, benchmark: Any = None,
        history_coverage: str = "UNSPECIFIED") -> dict:
    if asset_id not in ISSUERS or not _time(as_of_ms):
        raise ValueError("MSTR/ASST and positive as-of required")
    out = _section()
    out.update(schema_version=VALUATION_VERSION, asset_id=asset_id,
        as_of=as_of_ms, action_output="NONE", external_action_authority="NONE",
        capital_decision_authority="USER_ONLY", machine_execution="FORBIDDEN",
        production="NOT_APPROVED", calculation_version=VALUATION_VERSION)
    out["history_coverage"] = history_coverage
    out["legacy_mnav_observations"] = []
    rows = _valuation_history(mnav_history, asset_id, as_of_ms, out)
    current = rows[-1] if rows else None
    out["mnav_observations"] = rows
    out["current_observation"] = current
    out["diluted_mnav"] = current["mnav"] if current else None
    out["source_semantic"] = current["source_semantic"] if current else None
    out["formula_version"] = current["formula_version"] if current else FORMULA_VERSION
    out["denominator_basis"] = DENOMINATOR_BASIS
    out["semantic_ref"] = FORMAL_MNAV_REF
    out["evidence_authority"] = current["evidence_authority"] if current else "BLOCKED"
    out["formal_action_critical_state"] = (
        "AVAILABLE" if current and current["evidence_authority"] == "FORMAL_ACTION_CRITICAL" else "BLOCKED")
    baseline = [r for r in rows[:-1] if r and current and _same_valuation_basis(r, current)]
    out["own_history_empirical_cdf_pct"] = _cdf(current, baseline)
    # Main has candidate weather outputs but no PIT history binding to issuer
    # mNAV observations. Never synthesize a bull/bear router from those outputs.
    out["regime_empirical_cdf_pct"] = {**_cdf(None, [], reason="PIT_REGIME_BINDING_UNAVAILABLE"),
        "regime_identity": None}
    benchmark_id = benchmark.get("identity") if isinstance(benchmark, dict) else None
    b_rows = []
    if _text(benchmark_id) and benchmark.get("asset_id") in ISSUERS:
        b_rows = _valuation_history(benchmark.get("history"), benchmark["asset_id"], as_of_ms, out)
    b_rows = [r for r in b_rows if r and current and r["effective_time"] < current["effective_time"]
              and _same_valuation_basis(r, current)]
    out["benchmark_empirical_cdf_pct"] = {**_cdf(current, b_rows,
        reason="COMPARABLE_BENCHMARK_HISTORY_UNAVAILABLE"), "benchmark_identity": benchmark_id}
    five = _claim("FIVE_WEEK_COMPARABLE_OBSERVATION_UNAVAILABLE")
    five["policy"] = "NEAREST_35D_PLUS_MINUS_3D_TIE_EARLIER_NO_INTERPOLATION"
    if current:
        target = current["effective_time"] - 35 * DAY_MS
        candidates = [r for r in baseline if abs(r["effective_time"] - target) <= 3 * DAY_MS]
        if candidates:
            prior = min(candidates, key=lambda r: (abs(r["effective_time"] - target), r["effective_time"]))
            delta = _calc(out, "five_week_mnav_change_pct", [current["mnav"], prior["mnav"]], lambda a, b: a / b - 1)
            if delta is not None:
                five.update(state="AVAILABLE", value=delta, reason="COMPARABLE_OBSERVATIONS",
                    previous=prior, current=current, observation_span_ms=current["effective_time"] - prior["effective_time"])
    out["five_week_mnav_change_pct"] = five
    # Reuse CT's ratio and comparison algorithm. Research rows cannot provide
    # official holdings/shares; invalid visible rows remain holes, not fallbacks.
    official_assets = []
    for raw in asset_history if isinstance(asset_history, list) else []:
        if isinstance(raw, dict) and _time(raw.get("retrieval_time")) and raw["retrieval_time"] > as_of_ms:
            continue
        record = deepcopy(raw)
        check = _section()
        valid = _metadata(raw, check, "btc_share", ISSUERS[asset_id], as_of_ms, "AUDIT_REPLAY")
        if (not valid or raw.get("source_class") not in OFFICIAL_CLASSES or
                (raw.get("source_semantic") or {}).get("identity") in {RESEARCH_IDENTITY, LEGACY_RESEARCH_IDENTITY}):
            record = {**raw, "verification_state": "BLOCKED"} if isinstance(raw, dict) else raw
        official_assets.append(record)
    per_share = _asset(official_assets, ISSUERS[asset_id], as_of_ms)
    out["btc_per_diluted_share"] = per_share
    for label in ("current", "previous"):
        out[label + "_btc_per_diluted_share"] = (per_share[label] or {}).get("btc_per_diluted_share")
    out["btc_per_diluted_share_change_pct"] = per_share["btc_per_diluted_share_change_pct"]
    out["preferred_funding_attribution"] = build_preferred_funding_attribution(
        events=preferred_funding_events, issuer_id=ISSUERS[asset_id], as_of_ms=as_of_ms)
    for field in ("own_history_empirical_cdf_pct", "regime_empirical_cdf_pct",
                  "benchmark_empirical_cdf_pct", "five_week_mnav_change_pct"):
        if out[field]["state"] == "BLOCKED":
            _block(out, field, out[field]["reason"])
    if out["formal_action_critical_state"] == "BLOCKED":
        _block(out, "formal_action_critical", "OFFICIAL_COMPARABLE_MNAV_INPUTS_REQUIRED")
    for name, section in (("btc_per_diluted_share", per_share),
                          ("preferred_funding_attribution", out["preferred_funding_attribution"])):
        out["blockers"].extend({**b, "claim": name + "." + b["claim"]} for b in section["blockers"])
    _finish(out, current is not None or out["current_btc_per_diluted_share"] is not None)
    out["context_hash"] = _digest(out)
    return out


def add_treasury_valuation_context(pack: dict, inputs: dict) -> None:
    if not isinstance(inputs, dict) or set(inputs) - set(ISSUERS):
        raise ValueError("Treasury context input must map MSTR/ASST")
    for asset in ISSUERS:
        context = build_treasury_valuation_context(asset_id=asset,
            as_of_ms=pack["generated_at_ms"], **inputs.get(asset, {}))
        pack["asset_facts"]["items"].append({"asset_fact_id": VALUATION_VERSION + ":" + asset,
            "fact_type": "TREASURY_VALUATION_CONTEXT", "issuer_id": ISSUERS[asset],
            "asset_id": asset, "evidence": context})
    pack["asset_facts"].pop("empty_reason", None)
    if pack["asset_facts"].get("section_state") == "READY":
        pack["asset_facts"]["section_state"] = "PARTIAL"
    # Preserve contributor provenance without claiming its old hash covers the
    # newly attached evidence; the enclosing pack is hashed after this call.
    if "overlay_hash" in pack["asset_facts"]:
        pack["asset_facts"]["upstream_overlay_hash"] = pack["asset_facts"].pop("overlay_hash")


def compact_treasury_valuation_context(pack: dict) -> dict:
    result = {}
    for fact in pack.get("asset_facts", {}).get("items", []):
        if fact.get("fact_type") != "TREASURY_VALUATION_CONTEXT":
            continue
        context = deepcopy(fact["evidence"])
        digest = context.pop("context_hash", None)
        if digest != _digest(context):
            raise ValueError("Treasury valuation context hash mismatch")
        asset = context["asset_id"]
        if asset in result or asset not in ISSUERS:
            raise ValueError("Duplicate or unsupported Treasury context")
        row = {k: context[k] for k in ("diluted_mnav", "source_semantic", "as_of",
            "evidence_authority", "formal_action_critical_state", "current_btc_per_diluted_share",
            "previous_btc_per_diluted_share", "btc_per_diluted_share_change_pct")}
        row["source_semantic"] = (context["source_semantic"] or {}).get("identity")
        row["source_semantic_version"] = (context["source_semantic"] or {}).get("version")
        row["formula_version"] = context.get("formula_version")
        row["denominator_basis"] = context.get("denominator_basis")
        row["semantic_ref"] = context.get("semantic_ref")
        current_mnav = context["current_observation"] or {}
        row["mnav_schema_version"] = current_mnav.get("schema_version")
        row["mnav_evidence_alignment_state"] = current_mnav.get("evidence_alignment_state")
        row["share_basis_ref"] = current_mnav.get("share_basis_ref")
        row["mnav_input_evidence"] = deepcopy(current_mnav.get("input_evidence"))
        row["mnav_calculation_inputs"] = {key: current_mnav.get(key) for key in (
            "diluted_shares", "equity_price_usd", "btc_holdings", "btc_price_usd",
            "diluted_equity_market_cap_usd", "btc_market_value_usd")}
        current_bps = context["btc_per_diluted_share"]["current"] or {}
        row["btc_share_basis"] = current_bps.get("basis_ref")
        row["btc_share_as_of"] = current_bps.get("effective_time")
        row["mnav_as_of"] = (context["current_observation"] or {}).get("effective_time")
        row["baseline_counts"] = {}
        for label, name in (("own", "own_history_empirical_cdf_pct"),
                ("regime", "regime_empirical_cdf_pct"), ("benchmark", "benchmark_empirical_cdf_pct")):
            row[name] = context[name]["value"]
            row["baseline_counts"][label] = context[name]["baseline_count"]
        row["benchmark_identity"] = context["benchmark_empirical_cdf_pct"]["benchmark_identity"]
        row["five_week_mnav_change_pct"] = context["five_week_mnav_change_pct"]["value"]
        funding = context["preferred_funding_attribution"]
        row["preferred_funding_attribution_summary"] = {"state": funding["state"], "research_only": True,
            "events": [{k: e[k] for k in ("event_id", "components", "effective_preferred_funding_cost",
                "claim_adjusted_reserve_delta_usd")} for e in funding["events"]]}
        for compact, event in zip(row["preferred_funding_attribution_summary"]["events"], funding["events"]):
            for field in ("funding_stage", "settlement_time", "realized_accounting_state", "conditional_terms",
                          "deployment_attribution_state", "round_accounting", "component_evidence", "economic_competition"):
                if field in event:
                    compact[field] = deepcopy(event[field])
        row.update(quality_state=context["state"], context_hash=digest,
            blockers=sorted({b["code"] for b in context["blockers"]
                if b["claim"] != "btc_per_diluted_share.growth_direction"}))
        receipt = {**current_mnav, "asset_nav_usd": current_mnav.get("btc_market_value_usd"),
            "action_output": "NONE", "external_action_authority": "NONE",
            "external_action_performed": False}
        checked = validate_diluted_mnav_evidence(receipt, asset_id=asset,
            as_of_ms=pack.get("generated_at_ms"))
        if not checked.get("comparison_eligible"):
            old_value = row["diluted_mnav"]
            if _number(old_value):
                row["legacy_reported_valuation"] = {
                    "reported_mnav": old_value, "formula_version": row["formula_version"] or "LEGACY_UNPROVEN",
                    "source_semantic": row["source_semantic"], "qualification": "RESEARCH_ONLY"}
            row.update(diluted_mnav=None, formal_action_critical_state="BLOCKED",
                evidence_authority="LEGACY_RESEARCH_ONLY", formula_version="LEGACY_UNPROVEN",
                own_history_empirical_cdf_pct=None, regime_empirical_cdf_pct=None,
                benchmark_empirical_cdf_pct=None, five_week_mnav_change_pct=None)
            row["blockers"] = sorted(set(row["blockers"] + ["MNAV_FORMULA_COMPONENTS_UNQUALIFIED"]))
            # Old immutable packs remain readable, but missing new proof is not
            # manufactured into a current-formula receipt or a row of null facts.
            for key in ("mnav_input_evidence", "mnav_calculation_inputs", "mnav_schema_version",
                        "mnav_evidence_alignment_state", "share_basis_ref"):
                row.pop(key, None)
            for key in ("source_semantic_version", "denominator_basis", "semantic_ref"):
                if row.get(key) is None:
                    row.pop(key, None)
        result[asset] = row
    return result
