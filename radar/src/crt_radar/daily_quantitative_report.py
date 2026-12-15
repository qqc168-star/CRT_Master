"""Read-only PRE/POST numeric presentation of existing evidence, not a model.

No collection, database write, forecast generation, health score or delivery.
Upstream source qualification is retained; a local hash is not source truth.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import time

from . import btc_etf_intake
from .btc_tactical_forecast import PRE, POST, _sources, content_hash, read_pre
from .btc_transition_replay_evidence import (
    _visible_completed_weekly_bars, build_long_horizon_50wma_context,
    build_long_horizon_200wma_context,
)
from .company_health import DIMENSIONS
from .diluted_equity_mnav import (
    COMPONENTS, FORMULA, FORMULA_VERSION, SEMANTIC_REF, build_diluted_equity_mnav, current_mnav_receipts,
)
from .treasury_company_ct import (
    ISSUERS, _same_valuation_basis, validate_pit_replay, compact_treasury_valuation_context,
)
from .portfolio_allocation_context import HEALTH_SCHEMA_VERSION, build_common_equity_health

SCHEMA = "CRT_DAILY_QUANTITATIVE_REPORT_V0.1"
SECTIONS = ("BTC 市場", "週線／鏈上", "宏觀", "ETF／現貨", "槓桿",
            "Strategy 六維", "Strive ①", "Strive ②", "Strive ③", "Strive ④", "Strive ⑤", "ASST 六維", "結論")
DAY = 86_400_000
COMPARISON_WEEKS = (("quarter", 13), ("month", 4), ("week", 1))


def _number(v):
    return type(v) in (int, float) and math.isfinite(v)


def _iso(ms):
    return datetime.fromtimestamp(ms/1000, timezone.utc).isoformat()


def _provenance(record):
    return {k: deepcopy(record.get(k)) for k in (
        "asset_id", "issuer_id", "source_id", "source_ref", "source_url", "evidence_hash", "source_evidence",
        "effective_time", "disclosure_time", "first_seen_time", "retrieval_time",
        "observed_at_ms", "available_at_ms", "retrieved_at_ms", "validated_at_ms",
        "quality_state", "basis_ref", "source_semantic", "share_basis", "currency",
        "unit", "source_as_of_date", "source_as_of_precision", "availability_semantics",
        "dilution_scope", "coverage_state", "raw_sha256", "evidence_authority",
        "share_settlement_scope", "economic_qualification", "field_conflicts",
        "initial_preferred_claims_scope", "verification_state")}


def _ct_visible(record, cutoff):
    return (isinstance(record, dict) and record.get("issuer_id") == ISSUERS["ASST"]
        and validate_pit_replay(record, issuer_id=ISSUERS["ASST"], replay_at=cutoff,
            mode="AUDIT_REPLAY")["state"] == "AVAILABLE")


def _has_raw_hash(record):
    source=record.get("source_evidence")
    digest=record.get("raw_sha256") or (source.get("raw_sha256") if isinstance(source,dict) else None)
    return isinstance(digest,str) and len(digest)==64 and set(digest)<=set("0123456789abcdef")


def _fact(pack, kind, section=None):
    rows = [r for r in pack.get("asset_facts", {}).get("items", [])
        if r.get("fact_type") == kind and r.get("issuer_id", ISSUERS["ASST"]) == ISSUERS["ASST"]
        and r.get("asset_id", "ASST") == "ASST"
        and (section is None or r.get("ct_section") == section)]
    if len(rows) > 1:
        raise ValueError("REPORT_DUPLICATE_ASSET_FACT")
    return rows[0].get("evidence", {}) if rows else {}


def _report_company_health(pack, asset="ASST"):
    if asset not in ISSUERS:
        raise ValueError("REPORT_COMPANY_HEALTH_CONTEXT_INVALID")
    if "common_equity_health" not in pack:
        return build_common_equity_health(pack)["assets"][asset]["company_health"]

    # Reuse the sealed producer's comparison, including qualified residual inputs.
    try:
        common = pack["common_equity_health"]
        row = common["assets"][asset]
        health = row["company_health"]
        material = {key: value for key, value in health.items() if key != "context_hash"}
        valid = (
            common["schema_version"] == row["schema_version"] == HEALTH_SCHEMA_VERSION
            and row["asset_id"] == asset
            and health["as_of_ms"] == pack["generated_at_ms"]
            and isinstance(health["dimensions"], dict)
            and set(health["dimensions"]) == set(DIMENSIONS)
            and isinstance(health["capital_engine"]["contradictions"], list)
            and isinstance(health["provenance"], dict)
            and all(isinstance(records, list) and all(isinstance(r, dict)
                and r.get("issuer_id") in (None, ISSUERS[asset])
                and r.get("asset_id") in (None, asset, "BTC") for r in records)
                for records in health["provenance"].values())
            and content_hash(material) == health["context_hash"]
        )
    except (AttributeError, KeyError, TypeError) as exc:
        raise ValueError("REPORT_COMPANY_HEALTH_CONTEXT_INVALID") from exc
    if not valid:
        raise ValueError("REPORT_COMPANY_HEALTH_CONTEXT_INVALID")
    return health


def _reference_date(at, days=0):
    d = datetime.fromtimestamp((at-days*DAY)/1000, timezone.utc)
    return d.date().isoformat()


def _exact_reference(rows, current, weeks):
    wanted = _reference_date(current["effective_time"], days=7*weeks)
    found = [r for r in rows if _reference_date(r["effective_time"]) == wanted]
    return found[0] if len(found) == 1 else None


def _weekly_rsi(closes):
    if len(closes) < 15:
        return None
    changes = [b-a for a,b in zip(closes,closes[1:])]
    gain = math.fsum(max(x,0) for x in changes[:14])/14
    loss = math.fsum(max(-x,0) for x in changes[:14])/14
    for change in changes[14:]:
        gain, loss = (13*gain+max(change,0))/14, (13*loss+max(-change,0))/14
    return 100-100/(1+gain/loss) if loss else 100 if gain else 50


def _frozen_forecast(record, original_pre, cutoff, generated):
    if not record:
        return {"state": "NOT_RUN", "reason": "NO_FROZEN_PRE_OR_POST"}
    def check(r):
        if (not isinstance(r, dict) or r.get("kind") not in (PRE, POST)
                or content_hash(r["content"]) != r.get("content_hash")
                or hashlib.sha256(r["content"]["original_text"].encode()).hexdigest()
                    != r["content"].get("original_text_hash")
                or r["recorded_at_ms"] < r["content"]["generated_at_ms"]
                or r["recorded_at_ms"] > generated
                or r["content"]["market_cutoff_ms"] > cutoff):
            raise ValueError("REPORT_FROZEN_FORECAST_INVALID")
        _sources(r["content"]["sources"], r["content"]["market_cutoff_ms"])
    check(record)
    if record["content"]["market_cutoff_ms"] != cutoff:
        raise ValueError("REPORT_FORECAST_CUTOFF_MISMATCH")
    if record["kind"] == POST:
        check(original_pre)
        if (original_pre["kind"] != PRE or record["content"]["pre_id"] != original_pre["content"]["id"]
                or record["content"]["pre_hash"] != original_pre["content_hash"]):
            raise ValueError("REPORT_POST_PRE_LINK_INVALID")
    return {"state": "RESEARCH_ONLY", "record": deepcopy(record),
        "original_pre": deepcopy(original_pre) if record["kind"] == POST else None}


def bind_price_structure(pack, gate, registry):
    """Registry is the existing SourceRegistry; no provider/threshold change."""
    def blocked(reason):
        return {'state':'BLOCKED','reason':reason,'context':None}
    try:
        if content_hash({k:v for k,v in pack.items() if k!='evidence_pack_hash'})!=pack['evidence_pack_hash']:
            return blocked('PACK_HASH_INVALID')
        if (pack['source_gate_run_id']!=gate['run_id'] or pack['source_gate_idempotency_key']!=gate['idempotency_key']
            or pack['data_health']['source_registry_hash']!=registry.hash or gate['source_registry_hash']!=registry.hash):
            return blocked('GATE_PACK_REGISTRY_MISMATCH')
        if (gate['action_output']!='NONE' or gate['external_action_authority']!='NONE' or gate['external_action_performed'] is not False):
            return blocked('AUTHORITY_MISMATCH')
        expected_key=content_hash({'registry_hash':registry.hash,'evidence_hashes':sorted(r['evidence_hash'] for r in gate['evidence'])})
        if expected_key!=gate['idempotency_key']:return blocked('SOURCE_GATE_IDEMPOTENCY_MISMATCH')
        spec=registry.by_input_family('PRICE_STRUCTURE_CONTEXT')
        rows=[r for r in gate['evidence'] if r['input_family']=='PRICE_STRUCTURE_CONTEXT']
        if len(rows)!=1:return blocked('SOURCE_ENVELOPE_MISSING_OR_DUPLICATE')
        row=rows[0]; parsed=gate['parsed']['PRICE_STRUCTURE_CONTEXT']
        if content_hash({k:v for k,v in row.items() if k!='evidence_hash'})!=row['evidence_hash']:
            return blocked('SOURCE_ENVELOPE_HASH_INVALID')
        if (row['source_id']!=spec.source_id or row['registry_hash']!=registry.hash or row['quality_state']!='VALID_FRESH'
            or row['transport_status']!='OK' or parsed['source_scope']!='BINANCE_BTCUSDT_DIRECTIONAL_PROXY' or parsed['formal_composite_authority']!='NONE'):
            return blocked('SOURCE_QUALIFICATION_OR_SCOPE_MISMATCH')
        if row.get('parsed_hash') != content_hash(parsed):
            return blocked('PARSED_VALUE_HASH_MISMATCH')
        payload_hash=row['payload_hash']
        if not isinstance(payload_hash,str) or len(payload_hash)!=64 or not set(payload_hash)<=set('0123456789abcdef'):
            return blocked('PAYLOAD_HASH_MISSING')
        observed=row['as_of_ms']; capture=row.get('captured_at_ms'); validation=row.get('validated_at_ms'); cutoff=pack['generated_at_ms']
        if not all(type(x) is int and x>0 for x in (observed,capture,validation,cutoff)):
            return blocked('ORIGINAL_CLOCK_NOT_RETAINED')
        if not observed<=capture<=validation<=cutoff or parsed['as_of_ms']!=observed:
            return blocked('CLOCK_ORDER_INVALID')
        expiry=observed+spec.max_age_seconds*1000
        if cutoff>=expiry:return blocked('SOURCE_EXPIRED_AT_PACK_CUTOFF')
        metrics=('cvd_20d_share','quote_volume_rvol20','taker_buy_quote_share_1d')
        matched=[]
        for metric in metrics:
            found=[v for l in pack['layers'].values() for k,v in l.get('metrics',{}).items() if k==metric]
            if len(found)>1:return blocked('PACK_METRIC_AMBIGUOUS:'+metric)
            if not found:continue
            v=found[0]
            # An independently bound formal CVD may take precedence over the proxy.
            # Do not replace it, and do not suppress an independent RVOL observation.
            if v.get('source_id')!=row['source_id']:continue
            val=parsed[metric]
            if (type(val) not in (int,float) or not math.isfinite(val) or v['value']!=val or v['input_family']!='PRICE_STRUCTURE_CONTEXT'
                or v['source_id']!=row['source_id'] or v['evidence_hash']!=row['evidence_hash'] or v['as_of_ms']!=observed or v['quality_state']!='VALID_FRESH'):
                return blocked('PACK_METRIC_LINEAGE_MISMATCH:'+metric)
            matched.append(metric)
        if not matched:return blocked('NO_MATCHING_PROXY_METRIC')
        # Availability is the first observed accessible copy, NOT exact release.
        source={'source_id':row['source_id'],'source_ref':spec.endpoint+'#'+row['evidence_hash'],
                'validation_ref':gate['run_id']+':'+row['evidence_hash'],'evidence_hash':row['evidence_hash'],
                'observed_at_ms':observed,'available_at_ms':capture,'retrieved_at_ms':capture,'validated_at_ms':validation,
                'valid_until_ms':expiry,'quality_state':'RESEARCH_ONLY','currency':'USDT',
                'availability_semantics':'FIRST_OBSERVED_ACCESS_NOT_EXACT_PUBLICATION',
                'source_evidence':{'payload_hash':payload_hash,'parsed_hash':row['parsed_hash'],'registry_hash':registry.hash,'source_scope':parsed['source_scope']}}
        return {'state':'RESEARCH_ONLY','reason':None,'matched_metrics':matched,'context':{'evidence_pack_hash':pack['evidence_pack_hash'],'sources':[source]}}
    except (KeyError,TypeError,ValueError,AttributeError,OverflowError):
        return blocked('MALFORMED_INPUT')


def bind_report_context(pack, gate, registry, context=None):
    """Bind only the original proxy receipt, never caller-supplied proxy clocks."""
    bound = deepcopy(context or {})
    if bound and bound.get("evidence_pack_hash") != pack.get("evidence_pack_hash"):
        raise ValueError("REPORT_CONTEXT_PACK_MISMATCH")
    bound["evidence_pack_hash"] = pack.get("evidence_pack_hash")
    registry = registry.with_l6_candidate_sources()
    proxy_id = registry.by_input_family("PRICE_STRUCTURE_CONTEXT").source_id
    refs = bound.get("sources", [])
    if not isinstance(refs, list) or any(not isinstance(r, dict) for r in refs):
        raise ValueError("REPORT_SOURCE_REFERENCES_INVALID")
    bound["sources"] = [r for r in refs if r.get("source_id") != proxy_id]
    binding = bind_price_structure(pack, gate, registry)
    if binding["state"] == "RESEARCH_ONLY":
        bound["sources"].extend(binding["context"]["sources"])
    return bound, {k: deepcopy(v) for k, v in binding.items() if k != "context"}


def build_same_event_report(pack, gate, registry, *, btc_etf_archive=None, generated_at_ms):
    """Use the existing same-event source binding and the original ETF archive.
    build_report independently checks the archive hash against the sealed pack.
    """
    context, binding = bind_report_context(pack, gate, registry)
    if btc_etf_archive is not None:
        context["btc_etf_archive"] = deepcopy(btc_etf_archive)
    return build_report(pack, context=context, generated_at_ms=generated_at_ms), binding


def build_report(pack, *, context=None, forecast=None, original_pre=None, generated_at_ms):
    """Project a sealed pack plus explicitly hash-linked local research inputs.

    context.sources uses the existing PRE source-reference contract. Supplemental
    archives are local inputs, never fetched here and never written into a pack.
    Missing publication clocks remain null with a scope limitation.
    """
    material = deepcopy(pack)
    digest = material.pop("evidence_pack_hash", None)
    if digest != content_hash(material):
        raise ValueError("REPORT_EVIDENCE_PACK_HASH_INVALID")
    cutoff = pack["generated_at_ms"]
    if type(generated_at_ms) is not int or generated_at_ms < cutoff:
        raise ValueError("REPORT_GENERATION_BEFORE_CUTOFF")
    context = deepcopy(context or {})
    if context and context.get("evidence_pack_hash") != digest:
        raise ValueError("REPORT_CONTEXT_PACK_MISMATCH")
    rows = []
    def add(section, metric, value=None, unit="", *, evidence=(), basis="",
            state=None, reason=None, inputs=None):
        if type(value) is float and not math.isfinite(value):
            value, reason = None, "NONFINITE_RESULT"
        if state is None:
            state = "RESEARCH_ONLY" if value is not None else "BLOCKED"
        if state == "STALE" and reason is None:
            reason = "ARCHIVE_STALE_AT_REPORT_CUTOFF"
        rows.append(dict(section=section, metric=metric, value=deepcopy(value), unit=unit,
            qualification=state, reason=reason if reason else None if value is not None else "REQUIRED_EVIDENCE_MISSING",
            basis=basis, evidence=[_provenance(r) for r in evidence], inputs=deepcopy(inputs)))

    # Display only values from the sealed pack, qualified by its existing source
    # identity AND the full PRE source clocks. A supplied source label alone is
    # never permission to introduce a new numeric observation.
    sources = context.get("sources") or []
    if sources:
        _sources(sources, cutoff)
    def metric_value(metric):
        candidates = [v for layer in pack.get("layers", {}).values()
            for k,v in layer.get("metrics", {}).items() if k == metric]
        if not candidates:
            candidates = [r for r in pack.get("asset_facts",{}).get("items",[])
                if r.get("fact_type")=="MACRO_REPORTED_LEVEL" and r.get("metric_id")==metric]
        if len(candidates) != 1:
            return None, [], "MISSING_OR_AMBIGUOUS_PACK_METRIC"
        v = candidates[0]
        refs = [s for s in sources if s.get("source_id") == v.get("source_id")
            and s.get("evidence_hash") == v.get("evidence_hash")
            and s.get("observed_at_ms") == v.get("as_of_ms")]
        if (len(refs) != 1 or not str(v.get("quality_state", "")).startswith("VALID")
                or refs[0]["quality_state"] not in {"VALID", "RESEARCH_ONLY"}):
            return None, refs, "PACK_METRIC_SOURCE_CLOCKS_OR_QUALIFICATION_UNPROVEN"
        ref = refs[0]
        if type(ref.get("valid_until_ms")) is not int or cutoff >= ref["valid_until_ms"]:
            return None, refs, "SOURCE_FRESHNESS_UNPROVEN_OR_EXPIRED"
        return v.get("value"), refs, None
    for section, metric, unit, meaning in (
        ("BTC 市場", "btc_spot_price_usd", "USD", "當期來源報價；不是可下單 Bid/Ask"),
        ("週線／鏈上", "mvrv", "", "市值／已實現市值；不等於 MVRV-Z"),
        ("宏觀", "effective_fed_funds_rate_pct", "%", "Fed有效基金利率；不是目標區間"),
        ("宏觀", "effective_fed_funds_change_bp", "bp", "相對上一筆已公布觀測，不假稱每日政策改變"),
        ("宏觀", "nominal_2y_yield_pct", "%", "美國2年期名目殖利率"),
        ("宏觀", "real_10y_yield_pct", "%", "美國10年期實質殖利率；不是名目10Y"),
        ("宏觀", "broad_usd_index", "index", "Nominal Broad US Dollar Index proxy；不是DXY"),
        ("ETF／現貨", "cvd_20d_share", "ratio", "主動成交差占成交額；負值不證明被動承接不存在"),
        ("ETF／現貨", "quote_volume_rvol20", "ratio", "當日成交額／前20個完整日平均成交額"),
        ("ETF／現貨", "taker_buy_quote_share_1d", "ratio", "同一現貨來源主動買入成交額比例；與CVD/RVOL不作獨立投票"),
        ("槓桿", "open_interest_notional_usd", "USD", "未平倉名目本金；不是新增現金流"),
        ("槓桿", "funding_rate", "rate/period", "每期多空支付率；不擅自年化"),
        ("槓桿", "liquidation_intensity_24h_pct", "%", "來源抽樣強平名目額／OI；非全市場完整成交"),
        ("槓桿", "liquidation_24h_total_usd", "USDT", "BTCUSDT來源觀測名目額；舊欄位名含USD不證明USDT/USD等價"),
    ):
        value, refs, reason = metric_value(metric)
        if metric in {"btc_spot_price_usd","open_interest_notional_usd"} and value is not None:
            currency = refs[0].get("currency")
            if currency not in {"USD","USDT"}:
                value, reason = None, "QUOTE_CURRENCY_UNPROVEN"
            else:
                unit = currency
        add(section, metric, value, unit, evidence=refs, reason=reason, basis=meaning)
    for section, metric, unit, reason in (
        ("週線／鏈上", "MVRV-Z", "", "NO_EXISTING_QUALIFIED_MVRV_Z_INPUT"),
        ("週線／鏈上", "SOPR", "", "NO_EXISTING_QUALIFIED_SOPR_INPUT"),
        ("宏觀", "10Y nominal yield", "%", "NO_EXISTING_QUALIFIED_NOMINAL_10Y_LEVEL"),
        ("宏觀", "DXY", "index", "BROAD_USD_PROXY_IS_NOT_DXY"),
        ("槓桿", "long / short account ratio", "ratio", "NO_EXISTING_QUALIFIED_ACCOUNT_RATIO_INPUT"),
    ):
        add(section, metric, unit=unit, reason=reason)
    # Weekly raw bytes use their acquisition clock, never today's replay clock.
    weekly = context.get("weekly_archive")
    if weekly:
        try:
            ref = weekly["source"]
            _sources([ref], cutoff)
            raw = weekly["raw_json"]
            if not isinstance(raw,str):
                raise ValueError("WEEKLY_RAW_JSON_REQUIRED")
            if hashlib.sha256(raw.encode()).hexdigest() != ref["evidence_hash"]:
                raise ValueError("WEEKLY_RAW_HASH_MISMATCH")
            if ref["quality_state"] not in {"VALID", "RESEARCH_ONLY"}:
                raise ValueError("WEEKLY_SOURCE_NOT_USABLE")
            currency=ref.get("currency")
            if currency not in {"USD","USDT"}:
                raise ValueError("WEEKLY_QUOTE_CURRENCY_REQUIRED")
            bars = json.loads(raw)
            if not isinstance(bars,list) or any(not isinstance(b,dict) for b in bars):
                raise ValueError("WEEKLY_NORMALIZED_BARS_REQUIRED")
            # Reuse the existing normalized weekly-bar contract and loader.
            captured = ref["retrieved_at_ms"]
            for b in bars:
                if b.get("is_complete") and (datetime.fromisoformat(b["week_closed_at"].replace("Z","+00:00")).timestamp()*1000 > captured
                        or datetime.fromisoformat(b["available_at"].replace("Z","+00:00")).timestamp()*1000 > captured):
                    raise ValueError("WEEKLY_COMPLETION_NOT_VISIBLE_AT_ACQUISITION")
            completed = _visible_completed_weekly_bars(bars, as_of=datetime.fromtimestamp(captured/1000,timezone.utc))
            if any((b["week_closed_at_dt"]-a["week_closed_at_dt"]).total_seconds()!=7*DAY/1000
                    for a,b in zip(completed,completed[1:])):
                raise ValueError("COMPLETED_WEEKLY_ARCHIVE_GAP")
            closes = [b["close"] for b in completed]
            latest_ms = int(datetime.fromisoformat(completed[-1]["week_closed_at"].replace("Z","+00:00")).timestamp()*1000)
            stale = cutoff-latest_ms > 7*DAY
            state = "STALE" if stale else "RESEARCH_ONLY"
            def weekly_comparison(name, latest, previous, unit, basis, inputs=None):
                details = dict(inputs or {}, latest_week_closed_at=completed[-1]["week_closed_at"],
                    previous_week_closed_at=completed[-2]["week_closed_at"] if len(completed)>1 else None,
                    previous_value=previous,
                    difference=latest-previous if latest is not None and previous is not None else None)
                for label, value in ((name,latest),(name+" previous completed week",previous),
                        (name+" weekly difference",details["difference"])):
                    add("週線／鏈上", label, value, unit, evidence=[ref], basis=basis,
                        state=state if value is not None else "BLOCKED", inputs=details)
            for n, fn in ((50,build_long_horizon_50wma_context),(200,build_long_horizon_200wma_context)):
                result = fn(bars, as_of=_iso(captured), provenance=ref["source_ref"])
                average = result.get(f"latest_completed_{n}wma")
                prior_bars = [{**{k:b[k] for k in ("week_closed_at","available_at","close")},
                    "is_complete":True} for b in completed[:-1]]
                prior = fn(prior_bars, as_of=_iso(captured), provenance=ref["source_ref"]).get(f"latest_completed_{n}wma")
                weekly_comparison(f"{n}WMA",average,prior,currency,
                    "同一封存完整週收盤算術平均；差額=本週−前週；非完整 KEY_WEEKLY_STRUCTURE",result)
                add("週線／鏈上", f"weekly close / {n}WMA deviation", (closes[-1]/average-1)*100 if average else None,
                    "%", evidence=[ref], basis="相同完整週線截止", state=state if average else "BLOCKED")
            add("週線／鏈上", "weekly close", closes[-1], currency, evidence=[ref], state=state)
            add("週線／鏈上", "weekly change", (closes[-1]/closes[-2]-1)*100 if len(closes)>1 else None,
                "%", evidence=[ref], state=state)
            weekly_comparison("RSI(14)",_weekly_rsi(closes),_weekly_rsi(closes[:-1]),"index points",
                "Wilder週線RSI；最初14筆變化均值初始化；差額為點數，非轉季分類器")
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            add("週線／鏈上", "weekly archive", reason=str(exc))
    else:
        for name in ("RSI(14)", "50WMA", "200WMA", "weekly change", "price deviation",
                "RSI(14) previous completed week", "RSI(14) weekly difference",
                "50WMA previous completed week", "50WMA weekly difference",
                "200WMA previous completed week", "200WMA weekly difference"):
            add("週線／鏈上", name, reason="COMPLETED_WEEKLY_ARCHIVE_NOT_SUPPLIED")

    # Reuse canonical calendar-window research intake; the historical
    # 5/20/60-session calculator remains available for explicit replay only.
    etf = context.get("btc_etf_archive")
    if etf:
        try:
            if not any(f.get("source_id") == btc_etf_intake.SOURCE and f.get("evidence_hash") == etf.get("evidence_hash")
                    for f in pack.get("asset_facts",{}).get("items",[])):
                raise ValueError("ETF_ARCHIVE_NOT_BOUND_TO_PACK")
            normalized = btc_etf_intake.normalize(etf, as_of_ms=cutoff, include_comparison=True)
            ref = normalized["metadata"]
            daily = next(r["perEtfUsd"] or {} for r in json.loads(etf["raw_json"])["days"]
                         if r["date"] == ref["source_as_of_date"])
            for label, window in normalized["horizons"].items():
                details = dict(window)
                if label == "1D" and window["value"] is not None:
                    details["latest_fund_usd"] = {t: daily[t] for t in window["scope_ids"]}
                add("ETF／現貨", f"ETF {label} calendar flow", window["value"], "USD", evidence=[ref],
                    basis=window["window_semantics"], state="RESEARCH_ONLY" if window["value"] is not None else "BLOCKED",
                    reason=window["reason"], inputs=details)
        except (ValueError, KeyError, TypeError, OverflowError, StopIteration) as exc:
            add("ETF／現貨", "ETF calendar flows", reason=str(exc))
    else:
        for label in ("1D", "7D", "30D"):
            add("ETF／現貨", f"ETF {label} calendar flow", unit="USD", reason="TFTC_ARCHIVE_NOT_SUPPLIED")

    # CT normalized facts remain separate from reported snapshots and the
    # current-price valuation trial. No debt/cash deduction enters mNAV.
    organs = {s:_fact(pack, "TREASURY_COMPANY_CT", s) for s in (
        "per_share_asset_engine", "capital_burden_resilience", "funding_engine", "capital_conversion")}
    binding = _fact(pack, "ISSUER_CT_SOURCE_BINDING")
    observations = [r for r in binding.get("observations",[]) if _ct_visible(r, cutoff)]
    snapshots = [r for r in observations if r.get("claim") == "REPORTED_CAPITAL_STRUCTURE_SNAPSHOT" and not r.get("field_conflicts")]
    snapshots.sort(key=lambda r:r["effective_time"])
    assets = [r for r in organs["per_share_asset_engine"].get("observations",[]) if _ct_visible(r, cutoff)]
    if not assets:
        assets = [{**r, **r.get("reported_fields",{}), "basis_ref":r.get("share_basis"),
            "btc_per_diluted_share": r["reported_fields"]["btc_holdings"]/r["reported_fields"]["diluted_shares"]}
            for r in snapshots if _number(r.get("reported_fields",{}).get("btc_holdings"))
            and _number(r.get("reported_fields",{}).get("diluted_shares")) and r["reported_fields"]["diluted_shares"]>0]
    current = assets[-1] if assets else {}
    add("Strive ③", "BTC / diluted share", current.get("btc_per_diluted_share"), "BTC/share",
        evidence=[current] if current else [], basis="公司截面；不與當日價格時鐘混合")
    for name, weeks in COMPARISON_WEEKS:
        prev = _exact_reference(assets,current,weeks) if current else None
        comparable = bool(prev and prev.get("basis_ref") == current.get("basis_ref") and current.get("basis_ref")
            and "UNRESOLVED" not in current["basis_ref"]
            and prev.get("share_settlement_scope") == current.get("share_settlement_scope")
            and _number(prev.get("btc_per_diluted_share")) and prev["btc_per_diluted_share"]>0)
        add("Strive ③", f"BTC/share {name} growth", (current["btc_per_diluted_share"]/prev["btc_per_diluted_share"]-1)*100 if comparable else None,
            "%", evidence=[r for r in (prev,current) if r], basis=f"{weeks}週={weeks*7}日；同稀釋／交割口徑；無插值",
            inputs={"weeks":weeks,"reference_date":_reference_date(current["effective_time"],days=weeks*7) if current else None},
            reason=None if comparable else "EXACT_COMPARABLE_COMPANY_SNAPSHOT_REQUIRED")

    valuation = _fact(pack,"TREASURY_VALUATION_CONTEXT")
    if valuation:
        copied = deepcopy(valuation); vh=copied.pop("context_hash",None)
        if content_hash(copied) != vh:
            raise ValueError("REPORT_VALUATION_CONTEXT_HASH_INVALID")
    history = [r for r in valuation.get("mnav_observations",[]) if r and _ct_visible(r,cutoff)]
    current_mnav = valuation.get("current_observation") or {}
    for name, weeks in COMPARISON_WEEKS:
        prior = _exact_reference(history,current_mnav,weeks) if current_mnav else None
        comparable = bool(prior and _same_valuation_basis(prior,current_mnav))
        add("Strive ③", f"historical mNAV {name}", prior["mnav"] if comparable else None, "",
            evidence=[prior] if prior else [], basis=f"{weeks}週={weeks*7}日公司歷史截面原值；不加X、不加%；不以當日價格重估",
            inputs={"weeks":weeks,"reference_date":_reference_date(current_mnav["effective_time"],days=weeks*7) if current_mnav else None},
            reason=None if comparable else "EXACT_COMPARABLE_MNAV_SNAPSHOT_REQUIRED")
    trial = context.get("mnav_trial") or {k:current_mnav.get(k) for k in (
        "input_evidence","share_basis_ref","evidence_alignment_state")}
    trial["input_evidence"] = trial.get("input_evidence") or {}
    values = {k:trial.get("input_evidence",{}).get(k,{}).get("value") for k in COMPONENTS}
    checked = build_diluted_equity_mnav(asset_id="ASST", **values, input_evidence=trial.get("input_evidence"),
        share_basis_ref=trial.get("share_basis_ref"), semantic_ref=SEMANTIC_REF,
        evidence_alignment_state=trial.get("evidence_alignment_state"), as_of_ms=cutoff)
    trial_sources = list(trial.get("input_evidence",{}).values())
    research = bool(len(trial_sources)==4 and all(_number(v) and v>0 for v in values.values())
        and all(_ct_visible(r,cutoff) for r in trial_sources)
        and all(r.get("asset_id")==("BTC" if k=="btc_price_usd" else "ASST")
            and (not k.endswith("price_usd") or r.get("currency")=="USD")
            and r.get("quality_state") not in {"BLOCKED","INVALID","PARTIAL"}
            and _has_raw_hash(r)
            for k,r in trial.get("input_evidence",{}).items()))
    fresh = all(type(trial.get("input_evidence",{}).get(k,{}).get("valid_until_ms")) is int
        and cutoff < trial["input_evidence"][k]["valid_until_ms"]
        and trial["input_evidence"][k].get("quality_state")!="STALE" for k in ("equity_price_usd","btc_price_usd"))
    if not fresh:
        checked={**checked,"state":"BLOCKED","reason":"REPORT_CURRENT_PRICE_FRESHNESS_UNPROVEN_OR_EXPIRED"}
    formal = compact_treasury_valuation_context(pack).get("ASST",{}) if valuation else {}
    formal_bound = bool(checked["state"]=="AVAILABLE" and formal.get("formal_action_critical_state")=="AVAILABLE"
        and current_mnav.get("input_evidence")==trial["input_evidence"]
        and all(current_mnav.get(k)==values[k] for k in COMPONENTS)
        and all(r.get("quality_state")!="RESEARCH_ONLY" and r.get("source_class")!="RESEARCH_SECONDARY" for r in trial_sources))
    number = checked["mnav"]
    if number is None and research:
        # Display-only substitution of the SAME formal formula; never emit a
        # receipt or feed the trial back into CT, historical CDF or BUY gates.
        number = values["diluted_shares"]*values["equity_price_usd"]/(values["btc_holdings"]*values["btc_price_usd"])
    substitution = (f"({values['diluted_shares']} * {values['equity_price_usd']}) / ({values['btc_holdings']} * {values['btc_price_usd']})"
        if all(_number(v) for v in values.values()) else "NOT_RUN_MISSING_COMPONENTS")
    add("Strive ③", "current diluted mNAV", number, "", evidence=trial_sources,
        state="QUALIFIED" if formal_bound else "RESEARCH_ONLY" if research and fresh else "STALE" if research else "BLOCKED",
        reason=None if formal_bound else "FORMAL_CT_RECEIPT_NOT_BOUND_TO_THIS_TRIAL" if checked["state"]=="AVAILABLE" else checked.get("reason"),
        basis=FORMULA+" = "+substitution, inputs={"formula_version":FORMULA_VERSION, "substitution":substitution,
            "values":values, "formal_validation":checked, "buy_eligible":False})

    for ref in current_mnav_receipts(pack):
        asset = ref["asset_id"]
        if asset == "ASST":
            rows[:] = [r for r in rows if r["metric"] != "current diluted mNAV"]
        add("Strategy 六維" if asset == "MSTR" else "Strive ③",
            "current diluted mNAV" if asset == "ASST" else "MSTR current diluted mNAV", ref["mnav"],
            state="FORMAL_CURRENT_VALUATION" if ref["state"] == "AVAILABLE" else "BLOCKED",
            basis=FORMULA + " · " + ", ".join(f"{key}={r['value']}" for key, r in ref["input_evidence"].items()),
            evidence=[dict(r, source_as_of_date=r.get("effective_date"),
                           dilution_scope=r.get("source_scope"),
                           availability_semantics=r.get("session") or r.get("source_scope"))
                      for r in ref["input_evidence"].values()],
            inputs=ref, reason=", ".join([ref["reason"], *ref["limitations"]]))

    burden = organs["capital_burden_resilience"].get("current") or {}
    if not _ct_visible(burden,cutoff): burden={}
    reported = snapshots[-1] if snapshots else {}
    add("Strive ②", "reported cash and cash equivalents", reported.get("reported_fields",{}).get("cash_and_cash_equivalents_usd"),
        "USD", evidence=[reported] if reported else [], basis="來源截面歷史事實；不是目前可部署資本")
    for field, unit in (("usd_cash_usd","USD"),("usd_reserve_usd","USD"),
                        ("annual_preferred_distributions_usd","USD/year"),("usable_liquidity_usd","USD"),
                        ("carry_coverage_years","years")):
        add("Strive ②", field, burden.get(field), unit, evidence=[burden] if burden else [],
            basis="原CT現金／Reserve用途與非重疊資格；靜態覆蓋不是生存年限")
    fixed = organs["capital_burden_resilience"].get("fixed_obligation_windows",{})
    confirmed = fixed.get("confirmed") if fixed else None
    add("Strive ②", "declared / confirmed payments", [{k:r.get(k) for k in ("payment_reference","due_at_ms","amount_usd","recognition")} for r in confirmed] if confirmed is not None else None,
        "USD by due date", evidence=confirmed or [], basis="已確認付款與未宣告年化條款分開；未知不填零")
    btc_price, btc_refs, _ = metric_value("btc_spot_price_usd")
    # Research asset coverage is NOT formal mNAV or dynamic solvency. Read each
    # component from independently source-bound CT facts; never substitute a
    # dynamic claim balance or silently degrade this metric to BTC-only.
    coverage_components = {}
    coverage_refs = list(btc_refs)
    coverage_sources = {"btc_price_usd":list(btc_refs),"btc_holdings":[current] if current else []}
    coverage_components["btc_price_usd"] = btc_price if btc_refs and btc_refs[0].get("currency")=="USD" else None
    coverage_components["btc_holdings"] = current.get("btc_holdings") if (_has_raw_hash(current)
        and current.get("quality_state") not in {"BLOCKED","STALE","INVALID","PARTIAL"}) else None
    if current: coverage_refs.append(current)
    for component, field in (("cash_usd","cash_and_cash_equivalents_usd"),
            ("strc_market_value_usd","strc_fair_value_usd"),
            ("initial_preferred_claims_usd","initial_preferred_claims_usd")):
        candidates = [r for r in observations if r.get("effective_time")==current.get("effective_time")
            and field in r.get("reported_fields",{}) and not r.get("field_conflicts")
            and _has_raw_hash(r) and r.get("quality_state") not in {"BLOCKED","STALE","INVALID","PARTIAL"}
            and (r.get("initial_preferred_claims_scope")=="COMPLETE_INITIAL_PREFERENCE"
                if component=="initial_preferred_claims_usd"
                else r.get("claim")=="REPORTED_CAPITAL_STRUCTURE_SNAPSHOT")]
        value = candidates[0]["reported_fields"][field] if len(candidates)==1 else None
        coverage_components[component] = value if _number(value) and value>=0 else None
        coverage_sources[component] = candidates
        coverage_refs.extend(candidates)
    btc = coverage_components["btc_holdings"]
    claims = coverage_components["initial_preferred_claims_usd"]
    cash_value = coverage_components["cash_usd"]
    strc_value = coverage_components["strc_market_value_usd"]
    complete = all(_number(v) and v>=0 for v in coverage_components.values()) and claims>0 and btc_price>0
    coverage = (btc_price*btc+cash_value+strc_value)/claims if complete else None
    coverage_basis = "(BTC持有量 × BTC價格 + 合格來源現金總額 + STRC市值) / 初始優先股索取額；Reserve不另加；非動態索取權、正式償付能力或mNAV"
    coverage_inputs = {"components":coverage_components,"reserve_added_usd":0,
        "component_evidence":{k:[_provenance(r) for r in refs] for k,refs in coverage_sources.items()},
        "cash_basis":"REPORTED_CASH_TOTAL_RESERVE_NOT_ADDED",
        "denominator_basis":"INITIAL_PREFERENCE_NOT_DYNAMIC_LIQUIDATION_CLAIMS",
        "missing_components":[k for k,v in coverage_components.items() if v is None],
        "substitution":f"({btc} * {btc_price} + {cash_value} + {strc_value}) / {claims}" if complete else None}
    add("Strive ①", "research asset coverage / initial preferred claims", coverage, "ratio", evidence=coverage_refs,
        basis=coverage_basis+(" = "+coverage_inputs["substitution"] if complete else "；缺項不得改為BTC-only"), inputs=coverage_inputs,
        reason=None if complete else "COMPLETE_SOURCE_BOUND_ASSET_AND_INITIAL_PREFERENCE_INPUTS_REQUIRED")
    add("Strive ①", "dynamic preferred liquidation claims", burden.get("preferred_liquidation_claims_usd"), "USD",
        evidence=[burden] if burden else [], basis="原CT當期動態索取權；不代替研究覆蓋的初始優先額")
    scenarios = context.get("btc_price_scenarios", [])
    if not isinstance(scenarios,list) or any(not isinstance(r,dict) or not _number(r.get("price_usd"))
            or r["price_usd"]<=0 or not isinstance(r.get("assumption_ref"),str) or not r["assumption_ref"].strip() for r in scenarios):
        raise ValueError("EXPLICIT_RESEARCH_PRICE_SCENARIO_REQUIRED")
    add("Strive ①", "BTC pressure comparison", [{**r,"coverage":(r["price_usd"]*btc+cash_value+strc_value)/claims} for r in scenarios]
        if scenarios and coverage is not None else None,
        "scenario", evidence=coverage_refs, inputs=coverage_inputs,
        state="RESEARCH_ONLY" if scenarios and coverage is not None else "BLOCKED" if scenarios else "NOT_RUN",
        reason=None if scenarios and coverage is not None else "QUALIFIED_COVERAGE_INPUTS_REQUIRED" if scenarios else "NO_EXPLICIT_RESEARCH_SCENARIO",
        basis=coverage_basis+"；僅代入明示價格假設，其他資產不變；不自創交易門檻")
    funding = organs["funding_engine"]
    for r in funding.get("reported_financing_facts",[]):
        if not _ct_visible(r,cutoff): continue
        for field in ("commission_cap_pct", "authorized_capacity_usd"):
            if field in r:
                add("Strive ④", field, r[field], "%" if field.endswith("pct") else "USD capacity",
                    evidence=[r], basis="授權／費用上限條款；不是已募集款或實際費用")
        for field,value in r.get("reported_fields",{}).items():
            add("Strive ④", field, value, r.get("unit","USD"), evidence=[r],
                basis=f"{r.get('period_start_date')}~{r.get('period_end_date')}; 累計，不與其內含週期事件相加")
    events=funding.get("preferred_funding_attribution",{}).get("events",[])
    if not events:
        add("Strive ④", "financing net / cost / deployment", reason="QUALIFIED_FINANCING_EVENT_NOT_AVAILABLE")
    for event in events:
        terms=event.get("conditional_terms") or {}
        add("Strive ④", "reported offering stage", {"stage":event["funding_stage"],
            **{k:terms[k] for k in ("reported_closed_shares","conditional_gross_proceeds_usd","conditional_annual_dividends_usd") if k in terms}},
            "reported / conditional", evidence=[event], basis="條款與發行階段；不是已驗證淨額或當期完整索取權")
        add("Strive ④", "verified net proceeds", event.get("calculation_inputs",{}).get("verified_net_proceeds_usd"), "USD",
            evidence=[event], reason=None if event.get("realized_accounting_state")=="AVAILABLE" else "REALIZED_NET_ACCOUNTING_BLOCKED",
            basis=event["event_id"]+"; 不是毛募集額／ATM授權")
        add("Strive ④", "effective preferred funding cost", event.get("effective_preferred_funding_cost"), "ratio/year",
            evidence=[event], basis="既有年度優先股息／已驗證淨款，不是WACC")
        components=event.get("components",{})
        add("Strive ④", "funding component observations", components if any(v is not None for v in components.values()) else None, "component units",
            evidence=[event], reason=event.get("deployment_attribution_state"),
            basis=event.get("realized_accounting_state", "BLOCKED")+"; 分項事實不等於融資→購幣歸因；legacy不是交割證明，null仍未知")
    add("Strive ④", "market absorption", [r.get("absorption_comparison") for r in funding.get("instruments",[]) if r.get("absorption_comparison")] or None,
        "USD by comparable period", basis="既有公司健康市場承接；不以ATM額度或股價代替")
    add("Strive ⑤", "BTC price / whole-company acquisition cost", reason="MATCHED_TOTAL_ACQUISITION_COST_AND_HOLDINGS_REQUIRED",
        basis="不能以單次購幣成本冒充整體取得成本")
    narrative = _frozen_forecast(forecast,original_pre,cutoff,generated_at_ms)
    text=narrative.get("record",{}).get("content",{})
    summary={k:text[k] for k in ("main_scenario","invalidation_line","strongest_counterevidence","change_conditions","reviews") if k in text}
    add("BTC 市場", "1–3 week scenario / original conditions", summary or None,
        state=narrative["state"], reason=narrative.get("reason"), basis="原文、錨、反證、改判與到期保持凍結；不產生新預測")
    add("結論", "market direction / invalidation / capital posture", summary or None,
        state=narrative["state"], reason=narrative.get("reason"), basis="分析者原判斷；無機器交易資格")
    # Reuse #170's two-issuer projection, keeping #177's sealed comparison
    # and #180's economic counterevidence. No parallel health computation.
    common = pack.get("common_equity_health")
    if "common_equity_health" not in pack:
        common = build_common_equity_health(pack)
    for asset, section in (("MSTR", "Strategy 六維"), ("ASST", "ASST 六維")):
        health = _report_company_health(pack, asset)
        row = common["assets"][asset]
        provenance = [r for records in health.get("provenance", {}).values() for r in records]
        for name, dimension in health["dimensions"].items():
            add(section, name, {k: deepcopy(dimension.get(k)) for k in
                ("claims", "direction", "state", "reason", "interpretation_state", "missing_evidence")},
                "existing claims", evidence=provenance,
                state="BLOCKED" if dimension.get("direction") == "BLOCKED" else "RESEARCH_ONLY",
                basis="原CT六維比較；來源資格與原比較窗口不變")
        add(section, "health direction / counterevidence", {"direction":row.get("health_direction"),
            "reasons":row.get("health_reasons", []), "blockers":row.get("blockers", [])},
            evidence=provenance, state="BLOCKED" if row.get("health_direction") == "BLOCKED" else "RESEARCH_ONLY",
            basis="原健康方向及反證；不等於買入資格")
        econ = row.get("economic_health", {})
        current = econ.get("current", {})
        if current.get("state") == "RESEARCH_ONLY":
            add(section, "economic health / stress", {k:deepcopy(current.get(k)) for k in
                ("current", "stress", "static_carry_months", "basis", "effective_time", "source_refs")},
                evidence=provenance, basis="原經濟健康情境；名目覆蓋及靜態息費，非實際清算或存續保證")
        else:
            add(section, "economic health / stress", reason="SOURCE_BOUND_ECONOMIC_HEALTH_UNAVAILABLE")
        windows = health["dimensions"]["liquidity_buffer"].get("fixed_obligation_windows")
        add(section, "confirmed payment cash coverage", windows,
            evidence=provenance, state="RESEARCH_ONLY" if windows else "BLOCKED",
            basis="原CT付款窗口；未宣告或條件式付款與已確認付款分列")
        add("結論", "company health contradictions" if asset == "ASST" else "MSTR company health contradictions",
            {"dimensions":{k:{f:v.get(f) for f in (
            "direction","reason","interpretation_state","missing_evidence")} for k,v in health["dimensions"].items()},
            "contradictions":health["capital_engine"]["contradictions"]},
            evidence=provenance, basis="重用既有六維公司健康；沒有新健康分數或固定配置結論")
    result=dict(schema_version=SCHEMA, evidence_pack_hash=digest, market_cutoff_ms=cutoff,
        generated_at_ms=generated_at_ms, context_hash=content_hash(context), rows=rows,
        report_state="PARTIAL_WITH_BLOCKERS" if any(r["qualification"] in {"BLOCKED","STALE","NOT_RUN"} for r in rows) else "RESEARCH_PRESENTATION_READY",
        upstream_pack_state=pack.get("pack_state"),
        forecast=narrative, execution_mode="FROZEN_RESEARCH_PRESENTATION" if forecast else "AUDIT_REPLAY_NOT_PROSPECTIVE",
        forecast_access="CALLER_RECORD_HASH_ONLY_NOT_DATABASE_READBACK" if forecast else "NOT_RUN",
        cloud_shared_access="BLOCKED", cloud_two_task_read_write="NOT_RUN", reasoning_state="NOT_YET_PROVEN",
        formal_season=None, action_output="NONE", machine_execution="FORBIDDEN",
        production="NOT_APPROVED", external_action_authority="NONE", capital_decision_authority="USER_ONLY")
    result["report_hash"]=content_hash(result)
    return result


def build_report_from_store(pack, store, *, pre_id, pre_hash, post_id=None, context=None, generated_at_ms):
    """Read back the existing immutable research events; never freeze or write."""
    pre=read_pre(store,pre_id,pre_hash)
    record=store.research_event(post_id,kind=POST) if post_id else pre
    if record is None:
        raise ValueError("REPORT_POST_NOT_FOUND")
    report=build_report(pack,context=context,forecast=record,original_pre=pre if post_id else None,
        generated_at_ms=generated_at_ms)
    report.pop("report_hash")
    report["forecast_access"]="OBSERVATION_STORE_READBACK"
    report["report_hash"]=content_hash(report)
    return report


def render_markdown(report):
    def cell(value):
        return str(value).replace("|","\\|").replace("\n"," ")
    def display(row):
        value=row["value"]
        if row["metric"].startswith("historical mNAV") and _number(value): return f"{value:.3f}"
        if isinstance(value,(dict,list)): return json.dumps(value,ensure_ascii=False,sort_keys=True)
        return "—" if value is None else str(value)
    lines=["# CRT 每日 PRE／POST 量化決策報告", "",
        f"市場截止：{_iso(report['market_cutoff_ms'])}；產生：{_iso(report['generated_at_ms'])}",
        f"報告狀態：{report['report_state']}；本機唯讀投影，非完整投資推理驗收。",
        f"Evidence Pack：`{report['evidence_pack_hash']}`；報告：`{report['report_hash']}`", "",
        "以下為投資人主報告；各項原始來源、時鐘、計算口徑及資格見後方詳細稽核附表。", ""]
    def table(selected):
        notes=[]
        lines.extend(["| 項目 | 數值 | 單位 | 解讀與資格 |", "|---|---|---|---|"])
        for row in selected:
            qualification=row["qualification"]+(":"+row["reason"] if row["reason"] else "")
            shown=display(row)
            if row["metric"] in ("company health contradictions","MSTR company health contradictions") and row["value"]:
                shown="；".join(f"{k}: {v.get('direction')} / {v.get('reason')}" for k,v in row["value"]["dimensions"].items())
                shown+="；矛盾="+str(row["value"]["contradictions"])
            lines.append("| "+" | ".join(map(cell,(row["metric"],shown,row["unit"],qualification+"；"+row["basis"])))+" |")
            if row["metric"].startswith("ETF ") and row.get("inputs"):
                w=row["inputs"]
                if "previous_value" in w:
                    notes.append(f"{row['metric']} 前期：{w.get('previous_value')} USD；變化：{w.get('change_usd')} USD；同範圍基金：{cell(w.get('scope_ids'))}。")
                else:
                    notes.append(f"{row['metric']} 交易日：{cell(w.get('session_dates'))}；覆蓋：{cell(w.get('coverage_state'))}；基金：{cell(w.get('scope_ids'))}。")
                    c = w.get("comparison")
                    if c:
                        notes.append(f"{row['metric']} 同範圍比較（{c['coverage_state']}）：本期 {c['current_value']}／前期 {c['previous_value']}／變化 {c['change_usd']} USD；前期交易日 {cell(c['previous_session_dates'])}；比較基金 {cell(c['scope_ids'])}；限制 {cell(c['reason'])}。")
        lines.append("")
        lines.extend(note+"\n" for note in notes)
    def selected(*sections):
        return [r for r in report["rows"] if r["section"] in sections]
    lines.append("## 1. BTC 市場總覽及數值\n")
    table([r for r in selected("BTC 市場","宏觀") if r["metric"]!="1–3 week scenario / original conditions"])
    lines.append("## 2. 1～3 週戰術情境\n")
    table([r for r in report["rows"] if r["metric"]=="1–3 week scenario / original conditions"])
    original=report.get("forecast",{}).get("original_pre")
    if original:
        lines.append("原 PRE 主劇本："+cell(original["content"]["main_scenario"])+"\n")
    lines.append("## 3. 鏈上、RSI、50WMA、200WMA\n")
    table(selected("週線／鏈上"))
    lines.append("## 4. ETF 1／7／30 日曆日與現貨需求\n")
    table(selected("ETF／現貨"))
    lines.append("## 5. 槓桿、Funding、強平及逐項解讀\n")
    table(selected("槓桿"))
    lines.append("## 6. Strive 五項健康度與 Strategy／Strive 雙公司比較\n")
    lines.append("### Strategy｜既有六維健康及經濟反證\n")
    table(selected("Strategy 六維"))
    for section,title in (("Strive ①","資產覆蓋與價格壓力"),("Strive ②","現金、股息與已宣告付款"),
            ("Strive ③","每股BTC與稀釋mNAV"),("Strive ④","融資、成本、市場承接與資本轉換"),
            ("Strive ⑤","BTC市價與整體取得成本")):
        lines.append(f"### {section}｜{title}\n")
        table(selected(section))
    lines.append("### Strive｜既有六維健康及經濟反證\n")
    table(selected("ASST 六維"))
    lines.append("## 7. N.S. 市場與公司聯合裁決\n")
    lines.append("聯合裁決：NOT_RUN，須由 N.S. 根據證據形成；程式不捏造因果、方向、配置或交易建議。\n")
    table([r for r in selected("結論") if r["metric"] in ("company health contradictions","MSTR company health contradictions")])
    lines.append("## 8. PRE／POST 驗證與失效條件\n")
    forecast=report.get("forecast",{})
    if forecast.get("record"):
        record=forecast["record"];text=record["content"]
        lines.extend([f"原凍結分析者：{cell(text.get('analyst_ref'))}；存取：{report['forecast_access']}。",
            f"原文：{cell(text['original_text'])}",
            f"紀錄：{cell(text['id'])}；內容雜湊：`{record['content_hash']}`。",
            f"形成：{_iso(text['generated_at_ms'])}；提交：{_iso(record['recorded_at_ms'])}。"])
        for key in ("price_anchor","invalidation_line","strongest_counterevidence","change_conditions","claims","reviews","pre_id","pre_hash"):
            if key in text:
                lines.append(f"{key}：{cell(json.dumps(text[key],ensure_ascii=False,sort_keys=True))}")
        if original:
            lines.append("連結的原 PRE（原文、價格錨、到期與失效條件，未改寫）：")
            for key in ("original_text","price_anchor","claims","invalidation_line","strongest_counterevidence","change_conditions"):
                lines.append(f"{key}：{cell(json.dumps(original['content'][key],ensure_ascii=False,sort_keys=True))}")
    else:
        lines.append("NOT_RUN：沒有本次已凍結 PRE／POST；不產生預測、改判或核驗結論。")
    lines.extend(["", "## 詳細量化證據稽核附表", "",
        "| 區塊 | 指標 | 數值 | 單位 | 資格／限制 | 觀測／公開／取得 | 依據與來源 |",
        "|---|---|---|---|---|---|---|"])
    for section in SECTIONS:
        for row in (r for r in report["rows"] if r["section"]==section):
            value=display(row)
            if row["metric"].startswith("ETF ") and row.get("inputs",{}):
                funds=row["inputs"].get("by_fund",{})
                if funds:
                    value=str(value)+"; "+"; ".join(f"{t}: {v['current_usd']} / 前期 {v['previous_usd']}" for t,v in sorted(funds.items()))
                latest = row["inputs"].get("latest_fund_usd", {})
                if latest:
                    value=str(value)+"; "+"; ".join(f"{t}: {v}" for t,v in sorted(latest.items()))
            refs="; ".join(str(r.get("source_ref") or r.get("source_url") or r.get("source_id")) for r in row["evidence"])
            clocks=[]
            for ref in row["evidence"]:
                t=[ref.get(a) or ref.get(b) for a,b in (("effective_time","observed_at_ms"),
                    ("disclosure_time","available_at_ms"),("retrieval_time","retrieved_at_ms"))]
                if "NOT_EXACT_PUBLICATION" in (ref.get("availability_semantics") or ""):
                    t[1]=None
                clocks.append(" / ".join(_iso(v) if type(v) is int else "UNKNOWN" for v in t))
                dated=ref.get("source_evidence") or {}
                day=dated.get("effective_date") if dated.get("effective_precision")=="DATE" else ref.get("source_as_of_date")
                if day:
                    clocks[-1]=day+" (DATE) / "+" / ".join(_iso(v) if type(v) is int else "UNKNOWN" for v in t[1:])
                if ref.get("availability_semantics"):
                    clocks[-1]+=" ("+ref["availability_semantics"]+")"
            lines.append("| "+" | ".join(map(cell,(section,row["metric"],value,row["unit"],
                row["qualification"]+(":"+row["reason"] if row["reason"] else ""),"; ".join(clocks),row["basis"]+" "+refs)))+" |")
    lines += ["", "跨雲端雙任務讀寫：BLOCKED／NOT_RUN。正式季節及交易權限沒有提升。", ""]
    return "\n".join(lines)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-pack",required=True,type=Path)
    parser.add_argument("--context",type=Path)
    parser.add_argument("--source-gate",type=Path,help="Same-event retained source gate receipt")
    parser.add_argument("--registry",type=Path,help="Exact registry used by the source gate")
    parser.add_argument("--forecast-record",type=Path)
    parser.add_argument("--original-pre",type=Path)
    parser.add_argument("--output",required=True,type=Path)
    parser.add_argument("--generated-at-ms",type=int)
    args=parser.parse_args()
    if args.output.suffix.lower()!=".json":
        raise ValueError("REPORT_JSON_OUTPUT_REQUIRED")
    load=lambda p: json.loads(p.read_text(encoding="utf-8")) if p else None
    pack=load(args.evidence_pack)
    context=load(args.context)
    if args.source_gate is not None:
        if args.registry is None:
            raise ValueError("SAME_EVENT_REGISTRY_REQUIRED")
        from .source_registry import SourceRegistry
        context, binding = bind_report_context(pack, load(args.source_gate), SourceRegistry.load(args.registry), context)
        print("PRICE_STRUCTURE_REPORT_BINDING:",binding["state"],binding["reason"])
    report=build_report(pack,context=context,forecast=load(args.forecast_record),
        original_pre=load(args.original_pre),generated_at_ms=args.generated_at_ms or int(time.time()*1000))
    # Explicit new output only; never overwrite a frozen report or any input.
    if args.output.exists() or args.output.with_suffix(".md").exists():
        raise ValueError("REPORT_OUTPUT_EXISTS_NO_OVERWRITE")
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open("x",encoding="utf-8") as f: json.dump(report,f,ensure_ascii=False,indent=2,allow_nan=False)
    with args.output.with_suffix(".md").open("x",encoding="utf-8") as f: f.write(render_markdown(report))


if __name__ == "__main__":
    main()
