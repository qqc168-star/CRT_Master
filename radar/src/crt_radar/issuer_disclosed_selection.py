"""Read-only issuer selection from retained originals.

This is a dated fact selector, not a capture authentication or admission
authority. It reuses the existing SEC/shares archive parser. Missing coverage
and missing authentication must not be filled by a caller's COMPLETE label.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import date, datetime, timezone
from pathlib import Path

from .issuer_ratio_market_health_source import (
    ASSETS, _accepted_ms, _archived_strategy_shares, _document_url, build_archived_issuer_ct_inputs,
)

VERSION = "CRT_DISCLOSED_ARCHIVE_SELECTION_V0.2"
FIELDS = ("btc_holdings", "diluted_shares")


def _valid_positive(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def _hash(raw):
    return hashlib.sha256(raw).hexdigest()


def _native_date(value):
    if not isinstance(value, str):
        raise ValueError("NATIVE_DATE_MISSING")
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError("NATIVE_DATE_INVALID")
    return value


def _date_end_ms(value):
    # Conservative UTC bound for DATE only; not a source effective timestamp.
    return int(datetime.combine(date.fromisoformat(value), datetime.max.time(),
                                tzinfo=timezone.utc).timestamp() * 1000)


def _facts(asset, parsed, decision_ms):
    """Do not select by report row order; retain each independent dated fact."""
    result = []
    binding = parsed.get("source_binding", {})
    observations = list(binding.get("observations", []))
    if asset == "ASST":
        observations.extend(dict(r, claim="REPORTED_AFDS_PAIR_RESEARCH_ONLY",
                                 dilution_scope=r["basis_ref"])
                            for r in parsed.get("asset_history", [])
                            if r.get("basis_ref", "").startswith("ASST_AFDS_EXCLUDES_TRADITIONAL_WARRANTS:"))
    for row in observations:
        claim = row.get("claim")
        if (asset == "ASST" and claim in (
                "REPORTED_AFDS_PAIR_RESEARCH_ONLY",
                "REPORTED_SETTLED_BTC_NOT_SYNCHRONIZED_ADSO")) or (
                asset == "MSTR" and claim == "REPORTED_MSTR_BTC_HOLDINGS_ONLY"):
            proof = row.get("source_evidence", {})
            native = _native_date(proof.get("effective_date"))
            # An independent SEC BTC fact cannot supply a share count or
            # silently upgrade its source scope, even if a caller adds one.
            fields = ("btc_holdings",) if asset == "MSTR" else FIELDS
            for field in fields:
                value = row.get(field)
                if not _valid_positive(value):
                    continue
                clocks = [row.get(k) for k in (
                    "disclosure_time", "first_seen_time", "retrieval_time")]
                if (any(type(v) is not int for v in clocks)
                        or not 0 < clocks[0] <= clocks[1] <= clocks[2] <= decision_ms):
                    continue
                result.append(dict(field=field, value=value, effective_date=native,
                    effective_precision="DATE", effective_time=None,
                    disclosure_time=clocks[0], first_seen_time=clocks[1],
                    retrieval_time=clocks[2], source_ref=row["source_ref"],
                    raw_sha256=proof["raw_sha256"], source_evidence=proof, claim=claim,
                    source_scope=row.get("dilution_scope"),
                    scope_qualification="REPORTED_SCOPE_NOT_FORMALLY_ADMITTED"))
        elif asset == "MSTR" and claim == "DATED_ADSO_RESEARCH_OBSERVATION":
            proofs = row["source_evidence"]
            # Both raw sources are needed for the interpretation; the later
            # retrieval is the conservative proven local availability bound.
            retrieved = max(proofs[k]["retrieved_at_ms"] for k in ("shares", "notes"))
            if not 0 < retrieved <= decision_ms:
                continue
            for obs in row["observations"]:
                native = _native_date(obs["as_of_date"])
                for field in FIELDS:
                    if _valid_positive(obs.get(field)):
                        result.append(dict(field=field, value=obs[field],
                            effective_date=native, effective_precision="DATE", effective_time=None,
                            disclosure_time=None, first_seen_time=retrieved, retrieval_time=retrieved,
                            publication_time_state="UNKNOWN_FIRST_SEEN_UPPER_BOUND",
                            source_ref=proofs["shares"]["source_url"],
                            raw_sha256=proofs["shares"]["sha256"],
                            semantic_raw_sha256=proofs["notes"]["sha256"],
                            source_evidence=proofs,
                            claim=claim, source_scope=obs["share_basis"],
                            share_precision=obs.get("share_precision"),
                            scope_qualification="REPORTED_SCOPE_NOT_FORMALLY_ADMITTED"))
    return result


def _select(facts, valuation_ms):
    selected, blockers = {}, []
    for field in FIELDS:
        rows = [r for r in facts if r["field"] == field
                and _date_end_ms(r["effective_date"]) <= valuation_ms
                and (r["disclosure_time"] is None or r["disclosure_time"] <= valuation_ms)]
        visible = [r for r in rows if r["first_seen_time"] <= valuation_ms]
        if not visible:
            blockers.append(dict(field=field, code="NO_LOCALLY_VISIBLE_DATED_FACT"))
            continue
        latest = max(r["effective_date"] for r in visible)
        at = [r for r in visible if r["effective_date"] == latest]
        # A later public restatement can correct an earlier same-date value.
        # Capture order alone cannot establish precedence.
        if all(r["disclosure_time"] is not None for r in at):
            newest = max(r["disclosure_time"] for r in at)
            at = [r for r in at if r["disclosure_time"] == newest]
        if len({r["value"] for r in at}) != 1:
            blockers.append(dict(field=field, code="SAME_DATE_CONFLICT_UNRESOLVED"))
            continue
        # A known pre-t publication captured later may supersede a selected
        # fact, even if the reported effective date is the same. Never backfill.
        # Unknown publication captured after t cannot prove it was public at t.
        late = [r for r in rows if r["first_seen_time"] > valuation_ms
                and r["effective_date"] >= latest
                and (r["effective_date"] > latest or (r["value"] != at[0]["value"]
                     and (not r["disclosure_time"] or not at[0]["disclosure_time"]
                          or r["disclosure_time"] >= at[0]["disclosure_time"])))]
        if late:
            blockers.append(dict(field=field, code="POSSIBLE_SUPERSEDING_FACT_NOT_LOCALLY_VISIBLE",
                                 sources=sorted({r["source_ref"] for r in late})))
            continue
        selected[field] = max(at, key=lambda r: (
            r["disclosure_time"] or 0, r["first_seen_time"], r["raw_sha256"]))
    return selected, blockers


def _sec_coverage(root, manifest, asset, selected, valuation_ms, decision_ms):
    """Enumerate the retained recent index; not an event relevance adjudicator.

    A captured primary is not evidence its attachments or capital effects have
    been reviewed. Every event stays unadjudicated; no caller review flags.
    """
    folder = root / "sec-disclosures"
    index_path = folder / (asset + "-submissions.json")
    raw = index_path.read_bytes()
    digest = _hash(raw)
    anchors = [r for r in manifest if r.get("asset") == asset
               and r.get("issuer_index_raw_sha256") == digest]
    times = {r.get("issuer_index_retrieved_at_ms") for r in anchors}
    if len(times) != 1:
        raise ValueError("SEC_INDEX_CAPTURE_CLOCK_UNBOUND")
    retrieved = next(iter(times))
    if type(retrieved) is not int or not 0 < retrieved <= decision_ms:
        raise ValueError("SEC_INDEX_CAPTURE_CLOCK_INVALID")
    payload = json.loads(raw)
    if int(payload["cik"]) != int(ASSETS[asset]["cik"]):
        raise ValueError("SEC_INDEX_ISSUER_MISMATCH")
    recent = payload["filings"]["recent"]
    names = ("accessionNumber", "acceptanceDateTime", "primaryDocument", "form")
    if any(not isinstance(recent.get(k), list) for k in names):
        raise ValueError("SEC_INDEX_ARRAY_INVALID")
    if len({len(recent[k]) for k in names}) != 1 or len(set(recent["accessionNumber"])) != len(recent["accessionNumber"]):
        raise ValueError("SEC_INDEX_ARRAY_INVALID")
    if not selected:
        return dict(index_sha256=digest,index_retrieved_at_ms=retrieved,
                    coverage_state="BLOCKED", blockers=["NO_SELECTED_FACT_WINDOW"], events=[])
    start_date = min(r["effective_date"] for r in selected.values())
    start_ms = int(datetime.combine(date.fromisoformat(start_date), datetime.min.time(),
                                   tzinfo=timezone.utc).timestamp()*1000)
    primary = {r["accession"]:r for r in manifest
               if r.get("asset")==asset and r.get("parent_document") is None}
    events, accepted_times = [], []
    for acc, accepted, name, form in zip(*(recent[k] for k in names)):
        at = _accepted_ms(accepted)
        accepted_times.append(at)
        if not start_ms <= at <= valuation_ms:
            continue
        r = primary.get(acc)
        verified = False
        if r is not None:
            try:
                data = (folder / f"{asset}-{acc}.html").read_bytes()
                verified = (_hash(data)==r.get("raw_sha256")
                    and r.get("primary")==name
                    and r.get("accepted")==accepted
                    and r.get("source_url")==_document_url(ASSETS[asset]["cik"],acc,name)
                    and type(r.get("retrieved_at_ms")) is int
                    and at <= r["retrieved_at_ms"] <= decision_ms)
            except OSError:
                pass
        events.append(dict(accession=acc, form=form, accepted_ms=at,
            primary_state="RAW_REPARSED_HASH_MATCH" if verified else "MISSING_OR_UNVERIFIED",
            relevance_state="UNADJUDICATED", exhibits_state="NOT_REVIEWED"))
    blockers = ["EVENT_RELEVANCE_AND_EXHIBIT_REVIEW_REQUIRED",
                "OFFICIAL_IR_COVERAGE_UNPROVEN", "CAPTURE_TRUST_BOUNDARY_UNPROVEN"]
    if retrieved < valuation_ms:
        blockers.append("SEC_INDEX_DOES_NOT_COVER_VALUATION_CUTOFF")
    if not accepted_times or min(accepted_times)>start_ms:
        blockers.append("SEC_RECENT_INDEX_START_NOT_COVERED")
    if any(e["primary_state"]!="RAW_REPARSED_HASH_MATCH" for e in events):
        blockers.append("SEC_PRIMARY_DOCUMENTS_MISSING_OR_UNVERIFIED")
    return dict(index_sha256=digest,index_retrieved_at_ms=retrieved,
                window_start_date=start_date,coverage_through_ms=min(retrieved,valuation_ms),
                coverage_state="BLOCKED",blockers=blockers,
                events=sorted(events,key=lambda e:(e["accepted_ms"],e["accession"])))


def build_disclosed_archive_selection(archive, *, valuation_ms, decision_ms):
    """Reparse actual bytes; emit only observed, non-admitted research facts.

    No user-provided values, coverage flags, selection receipts or approval
    switches are accepted. This does not authenticate how bytes entered disk.
    Current input availability is independent of SEC scan completeness.
    """
    if (type(valuation_ms) is not int or type(decision_ms) is not int
            or not 0 < valuation_ms <= decision_ms):
        raise ValueError("SELECTION_CUTOFF_INVALID")
    root = Path(archive)
    result = dict(schema=VERSION, state="BLOCKED", formal_mnav_state="BLOCKED",
                  source_qualification="REPARSED_LOCAL_ARCHIVE_LIMITED_SCOPE",
                  valuation_ms=valuation_ms,decision_ms=decision_ms,issuers={},
                  action_output="NONE",external_action_authority="NONE")
    try:
        manifest = json.loads((root/"sec-disclosures"/"manifest.json").read_text(encoding="utf-8-sig"))
        parsed = build_archived_issuer_ct_inputs(root, as_of_ms=decision_ms)
    except (OSError,ValueError,TypeError,KeyError,OverflowError):
        result["reason"] = "ARCHIVE_REPARSE_FAILED"
        # Strategy's paired originals are independently verifiable without SEC.
        observations = []
        for path in sorted((root / "shares-raw").glob("retrieval-*.json")):
            try:
                observations.extend(_archived_strategy_shares(root, decision_ms, path))
            except (OSError, ValueError, TypeError, KeyError, OverflowError):
                continue
        if not observations:
            return result
        manifest = []
        parsed = {"ASST": {}, "MSTR": {"source_binding": {"observations": observations}}}
    for asset in ASSETS:
        row = dict(state="BLOCKED",selected_facts={},blockers=[],
                   parser_blockers=parsed[asset].get("source_binding",{}).get("blockers",[]))
        result["issuers"][asset]=row
        try:
            facts = _facts(asset, parsed[asset], decision_ms)
            selected, blockers = _select(facts, valuation_ms)
            row.update(selected_facts=selected,blockers=blockers,observed_fact_count=len(facts))
            if not blockers and selected["diluted_shares"].get("source_scope"):
                row["state"] = "CURRENT_INPUT_AVAILABLE"
            row["sec_coverage"]=_sec_coverage(root,manifest,asset,selected,valuation_ms,decision_ms)
        except (OSError,ValueError,TypeError,KeyError,OverflowError):
            row["blockers"].append(dict(code="ARCHIVE_FACT_OR_INDEX_REVIEW_FAILED"))
        row["blockers"].append(dict(code="FORMAL_SCOPE_AND_TRUSTED_COVERAGE_NOT_ADMITTED"))
    if any(r["state"] == "CURRENT_INPUT_AVAILABLE" for r in result["issuers"].values()):
        result["state"] = "CURRENT_INPUT_AVAILABLE"
    return result
