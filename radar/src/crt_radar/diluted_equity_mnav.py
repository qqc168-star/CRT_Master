from __future__ import annotations

import math
import re
from datetime import date, datetime, timezone
from copy import deepcopy
from typing import Any

SCHEMA_VERSION = "CRT_DILUTED_EQUITY_MNAV_EVIDENCE_V0.3"
FORMULA_VERSION = "CRT_DILUTED_MNAV_BTC_MARKET_VALUE_V1"
SEMANTIC_REF = "radar/RELEASE/CRT_DILUTED_MNAV_SEMANTIC_REVISION_20261013.md"
DENOMINATOR_BASIS = "BTC_HOLDINGS_MARKET_VALUE_USD"
FORMULA = "(diluted_shares * equity_price_usd) / (btc_holdings * btc_price_usd)"
VALIDATED_ALIGNMENT_STATE = "VALIDATED"
ISSUERS = {"MSTR": "CIK-0001050446", "ASST": "CIK-0001920406"}
COMPONENTS = ("diluted_shares", "equity_price_usd", "btc_holdings", "btc_price_usd")


def _is_positive_number(value: Any) -> bool:
    try:
        return (type(value) in (int, float) and math.isfinite(float(value))
                and float(value) > 0.0)
    except OverflowError:
        return False


def _finite_copy(value):
    # Invalid source numerics remain unknown in a JSON-safe blocked diagnostic;
    # their immutable original bytes are retained by the source archive.
    if isinstance(value, dict):
        return {k: _finite_copy(v) for k, v in value.items() if isinstance(k, str)}
    if isinstance(value, (list, tuple)):
        return [_finite_copy(v) for v in value]
    if type(value) is float:
        return value if math.isfinite(value) else None
    return value if value is None or type(value) in (str, int, bool) else None


def _component_reason(asset: str, values: dict, evidence: Any,
                      share_basis_ref: Any, as_of_ms: Any, *,
                      current: bool = True) -> str | None:
    if type(as_of_ms) is not int or as_of_ms <= 0:
        return "MNAV_EVALUATION_TIME_REQUIRED"
    if not isinstance(evidence, dict):
        return "MNAV_COMPONENT_EVIDENCE_REQUIRED"
    if not isinstance(share_basis_ref, str) or not share_basis_ref.strip():
        return "MNAV_DILUTION_BASIS_REQUIRED"

    for field, value in values.items():
        row = evidence.get(field)
        if not isinstance(row, dict):
            return "MNAV_COMPONENT_EVIDENCE_REQUIRED"
        if (row.get("verification_state") != "VALIDATED"
                or not isinstance(row.get("source_ref"), str) or not row["source_ref"].strip()):
            return "MNAV_COMPONENT_SOURCE_NOT_VALIDATED"
        if row.get("quality_state") in ("STALE", "BLOCKED", "PARTIAL", "INVALID"):
            return "MNAV_COMPONENT_SOURCE_NOT_QUALIFIED"
        if "valid_until_ms" in row and (type(row["valid_until_ms"]) is not int
                or as_of_ms >= row["valid_until_ms"]):
            return "MNAV_COMPONENT_SOURCE_EXPIRED"
        source_proof = row.get("source_evidence")
        raw_hash = row.get("raw_sha256", source_proof.get("raw_sha256")
                           if isinstance(source_proof, dict) else None)
        if not isinstance(raw_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", raw_hash):
            return "MNAV_COMPONENT_RAW_HASH_REQUIRED"
        expected_asset = "BTC" if field == "btc_price_usd" else asset
        if row.get("asset_id") != expected_asset:
            return "MNAV_COMPONENT_ASSET_MISMATCH"
        if field in ("diluted_shares", "btc_holdings") and row.get("issuer_id") != ISSUERS[asset]:
            return "MNAV_COMPONENT_ISSUER_MISMATCH"
        if field in ("equity_price_usd", "btc_price_usd") and row.get("currency") != "USD":
            return "MNAV_PRICE_CURRENCY_NOT_USD"
        if not _is_positive_number(row.get("value")) or not math.isclose(
                float(row["value"]), float(value), rel_tol=1e-12, abs_tol=0):
            return "MNAV_COMPONENT_VALUE_MISMATCH"
        clocks = [row.get(k) for k in ("effective_time", "disclosure_time", "first_seen_time", "retrieval_time")]
        if current and field in ("btc_holdings", "diluted_shares") and row.get("effective_precision") == "DATE":
            from .issuer_disclosed_selection import _date_end_ms, _native_date
            try:
                end = _date_end_ms(_native_date(row.get("effective_date")))
            except (ValueError, OverflowError):
                return "MNAV_COMPONENT_TIME_NOT_QUALIFIED"
            if (clocks[0] is not None or end > as_of_ms or type(clocks[2]) is not int
                    or end - 86_399_999 > clocks[2]):
                return "MNAV_COMPONENT_TIME_NOT_QUALIFIED"
            clocks = clocks[1:]
        if current and row.get("disclosure_time") is None:
            # Unknown publication stays null. Local visibility is the upper bound.
            clocks.pop(-3)
        if (any(type(t) is not int or t <= 0 for t in clocks)
                or clocks != sorted(clocks) or clocks[-1] > as_of_ms):
            return "MNAV_COMPONENT_TIME_NOT_QUALIFIED"
    shares = evidence["diluted_shares"]
    if (shares.get("basis_ref") != share_basis_ref
            or not isinstance(shares.get("dilution_scope"), str) or not shares["dilution_scope"].strip()
            or (not current and shares.get("coverage_state") != "COMPLETE")):
        return "MNAV_DILUTION_SCOPE_NOT_QUALIFIED"
    return None


def _comparison_inputs(rows):
    """Input eligibility only. CT still checks identity, history and source authority."""
    stock, btc = (rows[k] for k in ("equity_price_usd", "btc_price_usd"))
    return (rows["diluted_shares"].get("coverage_state") == "COMPLETE"
            and stock["effective_time"] == btc["effective_time"]
            and stock.get("price_basis") == btc.get("price_basis")
            and all(type(r.get("disclosure_time")) is int
                    and type(r.get("effective_time")) is int
                    and r.get("quality_state") != "RESEARCH_ONLY"
                    and r.get("source_class") != "RESEARCH_SECONDARY"
                    and not r.get("archive_component") for r in rows.values())
            and all(rows[k]["first_seen_time"] <= stock["effective_time"]
                    for k in ("diluted_shares", "btc_holdings")))


def _market_values(values: dict) -> tuple[float, float]:
    return (float(values['diluted_shares']) * float(values['equity_price_usd']),
            float(values['btc_holdings']) * float(values['btc_price_usd']))


def build_diluted_equity_mnav(
    *, asset_id: str,
    diluted_equity_market_cap_usd: float | None = None,
    asset_nav_usd: float | None = None,
    semantic_ref: str | None = None,
    evidence_alignment_state: str | None = None,
    diluted_shares: float | None = None,
    equity_price_usd: float | None = None,
    btc_holdings: float | None = None,
    btc_price_usd: float | None = None,
    share_basis_ref: str | None = None,
    input_evidence: dict | None = None,
    as_of_ms: int | None = None,
) -> dict[str, Any]:
    """The single formal formula; reported aggregates never define its NAV.

    Consume qualified normalized source facts; raw capture/authority validation
    stays with the existing source pipeline. Hashes are provenance references,
    not evidence that a caller's self-signed source is trustworthy. Original
    dilution scope and each source clock remain available for revalidation.
    """
    asset = str(asset_id).strip().upper()
    if asset not in ISSUERS:
        raise ValueError("diluted mNAV is only enabled for MSTR or ASST")
    values = dict(diluted_shares=diluted_shares, equity_price_usd=equity_price_usd,
                  btc_holdings=btc_holdings, btc_price_usd=btc_price_usd)
    result = dict(schema_version=SCHEMA_VERSION, asset_id=asset, state="BLOCKED", mnav=None,
        calculation_eligible=False, comparison_eligible=False, percentile_eligible=False, capital_eligible=False,
        semantic_ref=semantic_ref, formula_version=FORMULA_VERSION,
        denominator_basis=DENOMINATOR_BASIS, formula=FORMULA,
        evidence_alignment_state=evidence_alignment_state, **values,
        share_basis_ref=share_basis_ref, input_evidence=deepcopy(input_evidence), as_of_ms=as_of_ms,
        effective_time=None, diluted_equity_market_cap_usd=None,
        btc_market_value_usd=None, asset_nav_usd=None,
        action_output="NONE", external_action_authority="NONE", external_action_performed=False)

    def blocked(reason):
        result["reason"] = reason
        return _finite_copy(result)

    if not isinstance(semantic_ref, str) or not semantic_ref.strip():
        return blocked("FORMAL_MNAV_SEMANTIC_REF_REQUIRED")
    if semantic_ref != SEMANTIC_REF:
        return blocked("FORMAL_MNAV_SEMANTIC_VERSION_MISMATCH")
    if evidence_alignment_state != VALIDATED_ALIGNMENT_STATE:
        return blocked("MNAV_EVIDENCE_ALIGNMENT_NOT_VALIDATED")
    if any(v is None for v in values.values()):
        return blocked("MNAV_COMPONENT_INPUT_MISSING")
    if any(not _is_positive_number(v) for v in values.values()):
        return blocked("MNAV_COMPONENT_INPUT_INVALID")
    reason = _component_reason(asset, values, input_evidence, share_basis_ref, as_of_ms)
    if reason:
        return blocked(reason)
    cap, btc_value = _market_values(values)
    if not _is_positive_number(cap) or not _is_positive_number(btc_value):
        return blocked("MNAV_PRODUCT_NONFINITE")
    # Backward field names are checked aliases, never alternative formulas.
    for supplied, computed in ((diluted_equity_market_cap_usd, cap), (asset_nav_usd, btc_value)):
        if supplied is not None and (not _is_positive_number(supplied)
                or not math.isclose(float(supplied), computed, rel_tol=1e-12, abs_tol=0)):
            return blocked("MNAV_REPORTED_AGGREGATE_MISMATCH")
    ratio = cap / btc_value
    if not _is_positive_number(ratio):
        return blocked("MNAV_RESULT_NONFINITE")
    result.update(state="AVAILABLE", mnav=ratio, diluted_equity_market_cap_usd=cap,
        btc_market_value_usd=btc_value, asset_nav_usd=btc_value,
        effective_time=max(input_evidence[k]["effective_time"] for k in ("equity_price_usd", "btc_price_usd")),
        calculation_eligible=True, percentile_eligible=False, capital_eligible=False,
        comparison_eligible=_comparison_inputs(input_evidence),
        reason="QUALIFIED_DILUTED_MARKET_CAP_OVER_BTC_MARKET_VALUE")
    return result


def validate_diluted_mnav_evidence(raw: Any, *, as_of_ms: int, asset_id: str | None = None) -> dict:
    """Independently rederive an existing receipt; a version label is not proof."""
    fields = {k: raw.get(k) for k in COMPONENTS} if isinstance(raw, dict) else {}
    invalid = dict(state="BLOCKED", mnav=None, reason="FORMAL_MNAV_EVIDENCE_NOT_VALIDATED")
    if (type(as_of_ms) is not int or not isinstance(raw, dict)
            or raw.get("asset_id") not in tuple(ISSUERS)
            or (asset_id is not None and raw["asset_id"] != asset_id)
            or raw.get("schema_version") != SCHEMA_VERSION
            or raw.get("formula_version") != FORMULA_VERSION
            or raw.get("denominator_basis") != DENOMINATOR_BASIS
            or raw.get("state") != "AVAILABLE" or raw.get("action_output") != "NONE"
            or raw.get("external_action_authority") != "NONE"
            or raw.get("external_action_performed") is not False):
        return invalid
    result = build_diluted_equity_mnav(asset_id=raw["asset_id"], **fields,
        semantic_ref=raw.get("semantic_ref"), evidence_alignment_state=raw.get("evidence_alignment_state"),
        diluted_equity_market_cap_usd=raw.get("diluted_equity_market_cap_usd"),
        asset_nav_usd=raw.get("asset_nav_usd"), share_basis_ref=raw.get("share_basis_ref"),
        input_evidence=raw.get("input_evidence"), as_of_ms=as_of_ms)
    if result["state"] != "AVAILABLE":
        return result
    if (any(key in raw and raw[key] is not result[key] for key in (
                "calculation_eligible", "comparison_eligible", "percentile_eligible", "capital_eligible"))
            or not _is_positive_number(raw.get("mnav"))
            or not _is_positive_number(raw.get("btc_market_value_usd"))
            or not math.isclose(float(raw["mnav"]), result["mnav"], rel_tol=1e-12, abs_tol=0)
            or not math.isclose(float(raw["btc_market_value_usd"]), result["btc_market_value_usd"], rel_tol=1e-12, abs_tol=0)
            or raw.get("effective_time") != result["effective_time"]):
        return {**invalid, "reason": "MNAV_UPSTREAM_RESULT_MISMATCH"}
    return result


def current_mnav_receipts(pack):
    """Recheck current facts at the sealed cutoff for report and GPT consumers."""
    seen = set()
    cutoff = pack.get("generated_at_ms")
    for fact in pack.get("asset_facts", {}).get("items", []):
        if fact.get("fact_type") != "CURRENT_DILUTED_MNAV":
            continue
        asset, raw = fact["asset_id"], fact["evidence"]
        if asset in seen or asset not in ISSUERS or raw.get("as_of_ms") != cutoff:
            raise ValueError("CURRENT_MNAV_BINDING_INVALID")
        seen.add(asset)
        checked = validate_diluted_mnav_evidence(raw, as_of_ms=cutoff, asset_id=asset)
        if raw.get("state") == "AVAILABLE" and checked["state"] != "AVAILABLE":
            raise ValueError("CURRENT_MNAV_RECEIPT_INVALID")
        yield {**raw, "mnav": checked["mnav"], "state": checked["state"]}


def validate_compact_mnav_evidence(row: Any, *, asset_id: str, as_of_ms: int) -> dict:
    """Recheck the existing compact valuation projection, not its state label."""
    invalid = dict(state="BLOCKED", mnav=None, reason="FORMAL_MNAV_EVIDENCE_NOT_VALIDATED")
    if not isinstance(row, dict):
        return invalid
    semantic = row.get("source_semantic")
    identity = semantic.get("identity") if isinstance(semantic, dict) else semantic
    if (identity != "CRT_FORMAL_DILUTED_EQUITY_MNAV"
            or row.get("evidence_authority") != "FORMAL_ACTION_CRITICAL"
            or row.get("formal_action_critical_state") != "AVAILABLE"):
        return invalid
    inputs = row.get("mnav_calculation_inputs")
    if not isinstance(inputs, dict):
        return invalid
    # These fixed read-only flags describe the projection interface, not an
    # invented market fact. All economic components and clocks stay literal.
    receipt = dict(asset_id=asset_id, schema_version=row.get("mnav_schema_version"),
        formula_version=row.get("formula_version"), denominator_basis=row.get("denominator_basis"),
        semantic_ref=row.get("semantic_ref"), evidence_alignment_state=row.get("mnav_evidence_alignment_state"),
        state="AVAILABLE", action_output="NONE", external_action_authority="NONE",
        external_action_performed=False, mnav=row.get("diluted_mnav"),
        share_basis_ref=row.get("share_basis_ref"), input_evidence=row.get("mnav_input_evidence"),
        effective_time=row.get("mnav_as_of"),
        **{key: inputs.get(key) for key in (*COMPONENTS, "diluted_equity_market_cap_usd", "btc_market_value_usd")},
        asset_nav_usd=inputs.get("btc_market_value_usd"))
    checked = validate_diluted_mnav_evidence(receipt, as_of_ms=as_of_ms, asset_id=asset_id)
    return checked if checked.get("comparison_eligible") else invalid


# Isolated candidate. No production caller or formal eligibility is added.
# "Latest publicly disclosed" is not "actual holdings unchanged".
DISCLOSED_CANDIDATE_VERSION = "CRT_MNAV_DISCLOSED_POINT_IN_TIME_CANDIDATE_V0.2"
# Scope identifiers are exact, not descriptions chosen by callers. These
# identifiers express research semantics, not formal source admission.
DISCLOSED_SCOPE = {
    "MSTR": "STRATEGY_ADSO_ALL_ASSUMED_CONVERSIONS",
    "ASST": "STRIVE_AFDS_ALL_POTENTIALLY_DILUTIVE_SECURITIES",
}


def _candidate_clock_view(evidence, valuation_ms):
    """Internal shape check only; preserve the actual native-date input.

    The legacy checker expects four integer clocks. For DATE/REPORTED_DATE
    use the UTC end of the date as a conservative internal comparison bound,
    not as an asserted intraday financial fact. For an unknown publication
    time, use proven local first-seen as a comparison upper bound. Never emit
    this temporary view as source evidence or use it in the formal V0.2 lane.
    """
    if not isinstance(evidence, dict):
        return None
    checked = deepcopy(evidence)
    for key in ("diluted_shares", "btc_holdings"):
        row = checked.get(key)
        if not isinstance(row, dict):
            return None
        precision = row.get("effective_precision")
        if precision in ("DATE", "REPORTED_DATE"):
            if row.get("effective_time") is not None:
                return None
            native = row.get("effective_date")
            if not isinstance(native, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", native):
                return None
            try:
                end = int(datetime.combine(date.fromisoformat(native), datetime.max.time(),
                                           tzinfo=timezone.utc).timestamp() * 1000)
            except (ValueError, OverflowError, OSError):
                return None
            first = row.get("first_seen_time")
            if type(first) is not int or end > first or end > valuation_ms:
                return None
            row["effective_time"] = end
            if row.get("disclosure_time") is None:
                if row.get("publication_time_state") != "UNKNOWN_FIRST_SEEN_UPPER_BOUND":
                    return None
                row["disclosure_time"] = first
        elif precision not in (None, "TIMESTAMP"):
            return None
    return checked


def _candidate_market_interval(evidence, valuation_ms):
    rows = [evidence[key] for key in ("equity_price_usd", "btc_price_usd")]
    starts = [r.get("interval_start_ms") for r in rows]
    if (any(type(t) is not int or not 0 < t < valuation_ms for t in starts)
            or starts[0] != starts[1]
            or any(r.get("interval_end_ms") != valuation_ms for r in rows)):
        return "CANDIDATE_MARKET_INTERVAL_MISMATCH"
    # Both prices must describe unadjusted contemporaneous trades in USD.
    if any(r.get("adjustment_basis") != "UNADJUSTED_TRADE_PRICE"
           or r.get("price_kind") != "COMPLETED_INTERVAL_LAST_TRADE"
           or not isinstance(r.get("instrument_ref"), str) or not r["instrument_ref"].strip()
           for r in rows):
        return "CANDIDATE_MARKET_BASIS_UNPROVEN"
    return None


def build_disclosed_mnav_candidate(
    *, asset_id: str, diluted_shares: float, equity_price_usd: float,
    btc_holdings: float, btc_price_usd: float, share_basis_ref: str,
    input_evidence: dict, as_of_ms: int, valuation_ms: int,
    issuer_selection: dict | None = None,
) -> dict[str, Any]:
    """Research-only proposal; consume already qualified archive facts.

    An upstream verified issuer scan must bind the selected facts and prove
    coverage of the public disclosure set through valuation_ms. This is not
    proof that unpublished issuer holdings were unchanged. No self-signed
    receipt, timestamp rewrite, implicit expiry, or trade authorization.
    Raw archive/authority validation remains upstream, as in the formal builder.
    """
    asset = str(asset_id).strip().upper()
    if asset not in ISSUERS:
        raise ValueError("candidate is only enabled for MSTR or ASST")
    values = dict(diluted_shares=diluted_shares, equity_price_usd=equity_price_usd,
                  btc_holdings=btc_holdings, btc_price_usd=btc_price_usd)
    result = dict(candidate_version=DISCLOSED_CANDIDATE_VERSION,
        formula_version=FORMULA_VERSION, denominator_basis=DENOMINATOR_BASIS,
        asset_id=asset, state="BLOCKED", research_mnav=None,
        formal_action_critical_state="BLOCKED", evidence_authority="RESEARCH_ONLY",
        valuation_ms=valuation_ms, as_of_ms=as_of_ms, **values,
        share_basis_ref=share_basis_ref, input_evidence=deepcopy(input_evidence),
        issuer_selection=deepcopy(issuer_selection),
        action_output="NONE", external_action_authority="NONE",
        external_action_performed=False)

    def finish(reason):
        return _finite_copy({**result, "reason": reason})

    if (type(valuation_ms) is not int or type(as_of_ms) is not int
            or not 0 < valuation_ms <= as_of_ms):
        return finish("CANDIDATE_VALUATION_TIME_INVALID")
    if any(not _is_positive_number(v) for v in values.values()):
        return finish("MNAV_COMPONENT_INPUT_INVALID")
    checked = _candidate_clock_view(input_evidence, valuation_ms)
    if checked is None:
        return finish("CANDIDATE_NATIVE_CLOCK_INVALID")
    reason = _component_reason(asset, values, checked, share_basis_ref,
                               as_of_ms, current=False)
    if reason:
        return finish(reason)
    for field in ("equity_price_usd", "btc_price_usd"):
        row = input_evidence[field]
        if row["effective_time"] != valuation_ms:
            return finish("CANDIDATE_MARKET_TIME_MISMATCH")
        if row.get("price_basis") != "ALIGNED_COMPLETED_INTERVAL":
            return finish("CANDIDATE_MARKET_BASIS_UNPROVEN")
    reason = _candidate_market_interval(input_evidence, valuation_ms)
    if reason:
        return finish(reason)
    shares = input_evidence["diluted_shares"]
    if shares.get("dilution_scope") != DISCLOSED_SCOPE[asset]:
        return finish("CANDIDATE_DILUTION_SCOPE_NOT_ADSO")
    for field in ("diluted_shares", "btc_holdings"):
        row = input_evidence[field]
        if row["first_seen_time"] > valuation_ms:
            return finish("CANDIDATE_ISSUER_FACT_NOT_VISIBLE_AT_VALUATION")
    scan = issuer_selection
    if (not isinstance(scan, dict) or scan.get("verification_state") != "VALIDATED"
            or scan.get("coverage_state") != "COMPLETE"
            or scan.get("issuer_id") != ISSUERS[asset]
            or scan.get("coverage_through_ms") != valuation_ms
            or type(scan.get("retrieval_time")) is not int
            or not valuation_ms <= scan["retrieval_time"] <= as_of_ms
            or not isinstance(scan.get("source_ref"), str) or not scan["source_ref"].strip()
            or not isinstance(scan.get("raw_sha256"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", scan["raw_sha256"])):
        return finish("CANDIDATE_ISSUER_SELECTION_UNPROVEN")
    if scan.get("unresolved_conflicts") or scan.get("unresolved_relevant_pre_t_events"):
        return finish("CANDIDATE_ISSUER_SCAN_UNRESOLVED")
    # The old candidate has no trusted producer. A caller-provided list/hash
    # is never sufficient for source qualification. Retain the shape-only
    # research calculation explicitly as unverified, not as qualified data.
    selected = scan.get("selected_facts")
    if not isinstance(selected, dict):
        return finish("CANDIDATE_ISSUER_SELECTION_UNPROVEN")
    for field in ("diluted_shares", "btc_holdings"):
        row = input_evidence[field]
        proof = row.get("source_evidence")
        raw_hash = row.get("raw_sha256", proof.get("raw_sha256") if isinstance(proof, dict) else None)
        expected = dict(source_ref=row["source_ref"], raw_sha256=raw_hash,
                        effective_time=row.get("effective_time"), value=row["value"],
                        disclosure_time=row.get("disclosure_time"), first_seen_time=row["first_seen_time"],
                        retrieval_time=row["retrieval_time"], effective_precision=row.get("effective_precision"),
                        effective_date=row.get("effective_date"))
        if selected.get(field) != expected:
            return finish("CANDIDATE_ISSUER_SELECTION_MISMATCH")
    result.update(source_qualification="UNVERIFIED_NORMALIZED_INPUTS",
                  trusted_selection_state="BLOCKED_TRUSTED_PRODUCER_NOT_IMPLEMENTED",
                  market_source_qualification="UNVERIFIED_NORMALIZED_INPUTS")
    return _research_result(result, values, "UNVERIFIED_DISCLOSED_POINT_IN_TIME_RESEARCH_ARITHMETIC_ONLY")


def _research_result(result, values, reason):
    def finish(code):
        return _finite_copy({**result, "reason": code})

    if any(not _is_positive_number(v) for v in values.values()):
        return finish("MNAV_COMPONENT_INPUT_INVALID")
    cap, btc_value = _market_values(values)
    if not _is_positive_number(cap) or not _is_positive_number(btc_value):
        return finish("MNAV_PRODUCT_NONFINITE")
    ratio = cap / btc_value
    if not _is_positive_number(ratio):
        return finish("MNAV_RESULT_NONFINITE")
    result.update(state="RESEARCH_AVAILABLE", research_mnav=ratio,
                  diluted_equity_market_cap_usd=cap, btc_market_value_usd=btc_value)
    return finish(reason)


def _chart_quote(folder, symbol, cutoff):
    """Replay a retained USD chart snapshot, preserving the provider's trade clock."""
    import hashlib
    import json

    receipt = json.loads((folder / f"{symbol}.json").read_bytes())
    raw = (folder / f"{symbol}.raw").read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1m&range=1d"
    retrieved = receipt["retrieval_time"]
    if (receipt["source_ref"] not in (url, url + "&includePrePost=true")
            or digest != receipt["raw_sha256"] or type(retrieved) is not int
            or not 0 < retrieved <= cutoff):
        raise ValueError("MARKET_CAPTURE_INVALID")
    chart = json.loads(raw)["chart"]
    data, = chart["result"]
    meta = data["meta"]
    if (chart.get("error") or meta["symbol"] != symbol or meta["currency"] != "USD"
            or meta["dataGranularity"] != "1m"):
        raise ValueError("MARKET_IDENTITY_INVALID")
    at, value = meta["regularMarketTime"], meta["regularMarketPrice"]
    if type(at) is not int or not 0 < at * 1000 <= retrieved or not _is_positive_number(value):
        raise ValueError("MARKET_QUOTE_INVALID")
    session, kind = "CONTINUOUS", "LAST_TRADE"
    if symbol != "BTC-USD":
        periods = meta["currentTradingPeriod"]
        regular = periods["regular"]
        session = "REGULAR" if regular["start"] <= at < regular["end"] else "LAST_REGULAR"
        if cutoff >= regular["end"] * 1000 or cutoff < regular["start"] * 1000:
            session = "CLOSED_LAST_REGULAR"
        if receipt["source_ref"].endswith("includePrePost=true"):
            closes = data["indicators"]["quote"][0]["close"]
            for start, close in zip(data["timestamp"], closes, strict=True):
                if (type(start) is int and start > at and start % 60 == 0
                        and (start + 60) * 1000 <= retrieved and _is_positive_number(close)
                        and any(periods[k]["start"] <= start < periods[k]["end"] for k in ("pre", "post"))):
                    at, value, session, kind = start, close, "EXTENDED", "MINUTE_CLOSE"
    interval = {}
    if kind == "MINUTE_CLOSE":
        interval = dict(interval_start_ms=at * 1000, interval_end_ms=(at + 60) * 1000)
    return dict(**interval, source_ref=receipt["source_ref"], retrieval_time=retrieved,
                raw_sha256=digest, symbol=symbol, value=value, effective_time=at * 1000,
                session=session, price_kind=kind, currency="USD")


def _advance_reference(store, key, row, cutoff):
    """Keep independent high-water marks even when another component is absent."""
    kind = "DISCLOSED_MNAV:" + key
    previous = store.latest_research_event(kind)
    if previous and previous["retrieval_time"] > cutoff:
        # Never let later knowledge enter historical replay or roll back a watermark.
        return None
    def order(r):
        if "effective_date" in r:
            return r["effective_date"], r["disclosure_time"] or 0
        return r["effective_time"]

    if previous:
        if order(row) < order(previous):
            return "SOURCE_REGRESSION"
        if order(row) == order(previous):
            if row["value"] != previous["value"]:
                return "UNRESOLVED_REVISION"
            return None
    stamp = row.get("effective_date") or row["effective_time"]
    event_id = f"{kind}:{row['raw_sha256']}:{stamp}:{row.get('disclosure_time')}"
    store.record_research_event(event_id, kind, row)
    return None


def archive_references(archive, store, cutoff):
    """Bind CT and retained market bytes to current formal receipts."""
    from pathlib import Path
    from .issuer_disclosed_selection import build_disclosed_archive_selection

    root = Path(archive)
    selection = build_disclosed_archive_selection(root, valuation_ms=cutoff, decision_ms=cutoff)
    quotes = {}
    folder = root / "market-raw"
    pointer = folder / "latest"
    if pointer.exists():
        try:
            batch = pointer.read_text(encoding="ascii")
        except (OSError, UnicodeError):
            batch = ""
        folder = folder / (batch if re.fullmatch(r"quotes-[a-z0-9_]+", batch) else "invalid-batch")
    for symbol in (*ISSUERS, "BTC-USD"):
        try:
            quotes[symbol] = _chart_quote(folder, symbol, cutoff)
        except (OSError, KeyError, ValueError, TypeError, AttributeError, OverflowError):
            continue
    for asset in ISSUERS:
        issuer = selection["issuers"].get(asset, {})
        evidence = deepcopy(issuer.get("selected_facts", {}))
        errors = []
        for field, symbol in (("equity_price_usd", asset), ("btc_price_usd", "BTC-USD")):
            if symbol in quotes:
                evidence[field] = deepcopy(quotes[symbol])
            else:
                errors.append(field + ":MARKET_RAW_MISSING_OR_INVALID")
        for field in COMPONENTS:
            if field not in evidence:
                if field in ("btc_holdings", "diluted_shares"):
                    errors.append(field + ":DISCLOSURE_UNAVAILABLE")
                continue
            key = "BTC-USD" if field == "btc_price_usd" else asset + ":" + field
            error = _advance_reference(store, key, evidence[field], cutoff)
            if error:
                errors.append(field + ":" + error)
        limits = ["DISCLOSURE_SCOPE_NOT_ADMITTED", "MARKET_CAPTURE_NOT_AUTHENTICATED"]
        limits.extend(issuer.get("sec_coverage", {}).get("blockers", ["SEC_COVERAGE_UNAVAILABLE"]))
        if not evidence.get("diluted_shares", {}).get("source_scope"):
            limits.append("DILUTION_SCOPE_UNKNOWN")
        equity = evidence.get("equity_price_usd", {})
        btc = evidence.get("btc_price_usd", {})
        if equity and btc and equity["effective_time"] != btc["effective_time"]:
            limits.append("DIFFERENT_PRICE_CLOCKS")
        if equity and equity["session"] in ("CLOSED_LAST_REGULAR", "LAST_REGULAR"):
            limits.append("LAST_REGULAR_QUOTE")
        if issuer.get("parser_blockers"):
            limits.append("ISSUER_PARSER_LIMITATIONS")
        interval_end = equity.get("interval_end_ms")
        compatible = bool(interval_end and btc and
                          _candidate_market_interval(evidence, interval_end) is None)
        scope = evidence.get("diluted_shares", {})
        comparable = (scope.get("source_scope") == DISCLOSED_SCOPE[asset]
                      and scope.get("scope_qualification") == "FORMALLY_ADMITTED")
        # Archive validation proves content binding, never full dilution or source authentication.
        basis = scope.get("source_scope")
        for field, row in evidence.items():
            row.update(asset_id="BTC" if field == "btc_price_usd" else asset,
                       verification_state="VALIDATED", archive_component=True)
            if field in ("diluted_shares", "btc_holdings"):
                row["issuer_id"] = ISSUERS[asset]
            else:
                row.update(first_seen_time=row["retrieval_time"], disclosure_time=None)
        if scope:
            scope.update(basis_ref=basis, dilution_scope=basis)
        values = {k: evidence.get(k, {}).get("value") for k in COMPONENTS}
        result = build_diluted_equity_mnav(asset_id=asset, as_of_ms=cutoff,
            semantic_ref=SEMANTIC_REF, evidence_alignment_state="VALIDATED",
            input_evidence=evidence, share_basis_ref=basis, **values)
        if errors:
            result.update(state="BLOCKED", reason=", ".join(errors), mnav=None,
                          diluted_equity_market_cap_usd=None, btc_market_value_usd=None, asset_nav_usd=None)
        result.update(source_qualification=selection["source_qualification"],
                      market_interval_compatible=compatible, disclosure_basis_admitted=comparable,
                      comparison_basis_compatible=compatible and comparable,
                      formal_action_critical_state="BLOCKED", evidence_authority="FORMAL_CURRENT_VALUATION",
                      issuer_selection=issuer, limitations=limits, comparison_eligible=False,
                      calculation_eligible=result["state"] == "AVAILABLE",
                      percentile_eligible=False, capital_eligible=False)
        yield result
