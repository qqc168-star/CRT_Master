from __future__ import annotations

import json
import math
import time
import urllib.parse
import urllib.request
from statistics import fmean
from typing import Any, Callable

USER_AGENT = "CRT-Radar/P3-03 diagnostic-only read-only"
SPOT_KLINES = "https://data-api.binance.vision/api/v3/klines"
OI_HISTORY = "https://fapi.binance.com/futures/data/openInterestHist"
PREMIUM_KLINES = "https://fapi.binance.com/fapi/v1/premiumIndexKlines"
FUNDING_HISTORY = "https://fapi.binance.com/fapi/v1/fundingRate"


class TransitionDiagnosticError(ValueError):
    pass


def _finite(value: Any, field: str) -> float:
    if value is None or isinstance(value, bool):
        raise TransitionDiagnosticError(f"{field} missing")
    number = float(value)
    if not math.isfinite(number):
        raise TransitionDiagnosticError(f"{field} not finite")
    return number


def _http_json(url: str, *, timeout: float = 15.0) -> Any:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _get(
    base_url: str,
    params: dict[str, Any],
    *,
    http_json: Callable[[str], Any],
) -> Any:
    return http_json(f"{base_url}?{urllib.parse.urlencode(params)}")


def fetch_live_transition_bundle(
    *,
    now_ms: int | None = None,
    lookback_minutes: int = 180,
    http_json: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """Fetch diagnostic-only read-only BTC event data.

    These endpoints do not change any formal CRT metric, score, threshold,
    season, asset role, capital strategy, or external action authority.
    """

    getter = _http_json if http_json is None else http_json
    as_of_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    start_ms = as_of_ms - int(lookback_minutes) * 60_000
    common = {
        "symbol": "BTCUSDT",
        "startTime": start_ms,
        "endTime": as_of_ms,
        "limit": 100,
    }
    source_failures = {}
    def optional(name, url, params):
        try:
            return _get(url, params, http_json=getter)
        except Exception as exc:
            # No alternate endpoint, proxy, or retry to evade a denial.
            source_failures[name] = {"error_type": type(exc).__name__,
                                     "http_status": getattr(exc, "code", None)}
            return None

    return {
        "source_failures": source_failures,
        "schema_version": "CRT_BTC_TRANSITION_DIAGNOSTIC_INPUT_V0.1",
        "authority": {
            "formal_metric_authority": "NONE",
            "investment_threshold_authority": "NONE",
            "external_action_authority": "NONE",
            "external_action_performed": False,
            "action_output": "NONE",
        },
        "as_of_ms": as_of_ms,
        "provenance": {
            "spot_klines_5m": {
                "provider": "Binance Spot Public Market Data",
                "scope": "DIAGNOSTIC_EXTENSION",
                "formal_metric_authority": "NONE",
            },
            "oi_history_5m": {
                "provider": "Binance USD-M Futures",
                "scope": "DIAGNOSTIC_EXTENSION_OF_OPEN_INTEREST_NOTIONAL",
                "formal_metric_authority": "NONE",
            },
            "premium_klines_5m": {
                "provider": "Binance USD-M Futures",
                "scope": "DIAGNOSTIC_ONLY",
                "formal_metric_authority": "NONE",
            },
            "funding_history": {
                "provider": "Binance USD-M Futures",
                "scope": "DIAGNOSTIC_EXTENSION_OF_FUNDING_RATE",
                "formal_metric_authority": "NONE",
            },
        },
        "spot_klines_5m": _get(
            SPOT_KLINES,
            {**common, "interval": "5m"},
            http_json=getter,
        ),
        "oi_history_5m": optional("oi_history_5m", OI_HISTORY, {**common, "period": "5m"}),
        "premium_klines_5m": optional("premium_klines_5m", PREMIUM_KLINES, {**common, "interval": "5m"}),
        "funding_history": optional(
            "funding_history", FUNDING_HISTORY,
            {
                "symbol": "BTCUSDT",
                "startTime": as_of_ms - 24 * 60 * 60_000,
                "endTime": as_of_ms,
                "limit": 100,
            },
        ),
    }


BAR_MS = 300_000


def _normalize_rows(bundle: dict[str, Any]) -> list[dict[str, Any]]:
    """Spot owns its time grid; missing derivatives do not erase spot evidence."""
    cutoff = int(_finite(bundle.get("as_of_ms"), "as_of_ms"))
    spot = bundle.get("spot_klines_5m")
    if not isinstance(spot, list):
        raise TransitionDiagnosticError("5m spot rows missing")

    def optional_index(raw, time_key, value_key):
        if not isinstance(raw, list):
            return {}
        result = {}
        try:
            for item in raw:
                timestamp = int(_finite(item[time_key], "derivative.timestamp"))
                if timestamp > cutoff:
                    continue
                if timestamp in result or timestamp % BAR_MS:
                    return {}
                result[timestamp] = _finite(item[value_key], "derivative.value")
            return result
        except (ValueError, KeyError, TypeError, IndexError, OverflowError):
            return {}

    oi = optional_index(bundle.get("oi_history_5m"), "timestamp", "sumOpenInterest")
    premium = optional_index(bundle.get("premium_klines_5m"), 0, 4)
    rows = {}
    for row in spot:
        if not isinstance(row, list) or len(row) <= 10:
            raise TransitionDiagnosticError("malformed spot bar")
        timestamp = int(_finite(row[0], "spot.open_time"))
        if timestamp + BAR_MS > cutoff:
            continue
        if timestamp in rows or timestamp % BAR_MS or int(_finite(row[6], "spot.close_time")) != timestamp + BAR_MS - 1:
            raise TransitionDiagnosticError("duplicate or misaligned closed spot bar")
        volume, buy = _finite(row[7], "spot.quote_volume"), _finite(row[10], "spot.taker_buy_quote")
        opened, closed = _finite(row[1], "spot.open"), _finite(row[4], "spot.close")
        if not 0 <= buy <= volume or min(opened, closed) <= 0:
            raise TransitionDiagnosticError("invalid spot price or quote volume")
        oi_value = oi.get(timestamp)
        rows[timestamp] = {"timestamp_ms": timestamp, "open": opened, "close": closed,
                           "quote_volume": volume, "taker_buy_quote": buy,
                           "oi_btc": oi_value if oi_value is not None and oi_value >= 0 else None,
                           "premium_close": premium.get(timestamp)}
    last = cutoff // BAR_MS * BAR_MS - BAR_MS
    if any(last - i * BAR_MS not in rows for i in range(12)):
        raise TransitionDiagnosticError("latest 60m closed spot grid incomplete")
    # Only the contiguous trailing run can be used in time-window comparisons.
    ordered = []
    while last in rows:
        ordered.append(rows[last])
        last -= BAR_MS
    return list(reversed(ordered))


def _summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if len(rows) < 2:
        raise TransitionDiagnosticError("summary requires at least two rows")
    quote_volume = math.fsum(row["quote_volume"] for row in rows)
    taker_buy_quote = math.fsum(row["taker_buy_quote"] for row in rows)
    first_price, last_price = rows[0]["open"], rows[-1]["close"]
    oi_complete = all(row["oi_btc"] is not None for row in rows)
    premium_complete = all(row["premium_close"] is not None for row in rows)
    first_oi, last_oi = rows[0]["oi_btc"], rows[-1]["oi_btc"]
    return {
        "bars": len(rows),
        "start_ms": rows[0]["timestamp_ms"],
        "end_ms": rows[-1]["timestamp_ms"],
        "end_exclusive_ms": rows[-1]["timestamp_ms"] + BAR_MS,
        "price_change_pct": ((last_price / first_price) - 1.0) * 100.0,
        "oi_change_pct": ((last_oi / first_oi) - 1.0) * 100.0 if oi_complete and first_oi else None,
        "premium_mean_bp": fmean(row["premium_close"] for row in rows) * 10_000.0 if premium_complete else None,
        "spot_buy_share_pct": taker_buy_quote / quote_volume * 100.0 if quote_volume else None,
        "spot_cvd_proxy_usd": 2.0 * taker_buy_quote - quote_volume,
        "spot_quote_volume": quote_volume,
        "spot_sell_quote_volume": quote_volume - taker_buy_quote,
        "oi_scope": "FIRST_TO_LAST_ALIGNED_SNAPSHOTS" if oi_complete else "UNAVAILABLE",
    }


def summarize_transition_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    rows = _normalize_rows(bundle)
    recent = rows[-12:]
    strongest_index = max(range(len(recent)), key=lambda i: recent[i]["close"] / recent[i]["open"])
    impulse = recent[max(0, strongest_index-1):min(len(recent), strongest_index+2)]
    result = {"recent_60m": _summary(recent), "impulse_window": _summary(impulse),
              "recent_30m": _summary(recent[-6:]), "prior_30m": _summary(recent[:6])}
    if len(rows) >= 24:
        result["prior_60m"] = _summary(rows[-24:-12])
    return result


def _latest_funding_bp(bundle: dict[str, Any]) -> float | None:
    rows = bundle.get("funding_history")
    if not isinstance(rows, list) or not rows:
        return None
    cutoff = int(_finite(bundle.get("as_of_ms"), "as_of_ms"))
    try:
        visible = {}
        for row in rows:
            at = int(_finite(row["fundingTime"], "fundingTime"))
            if not cutoff - 24 * 60 * 60_000 <= at <= cutoff:
                continue
            if at in visible:
                return None
            visible[at] = _finite(row["fundingRate"], "fundingRate")
        return visible[max(visible)] * 10_000.0 if visible else None
    except (ValueError, KeyError, TypeError, OverflowError):
        return None


def _liquidation_context(snapshot: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(snapshot, dict):
        return {
            "state": "UNAVAILABLE",
            "time_resolution": None,
            "short_liquidation_usd": None,
            "long_liquidation_usd": None,
            "short_share_pct": None,
        }
    windows = snapshot.get("windows")
    one_hour = windows.get("1h") if isinstance(windows, dict) else None
    if not isinstance(one_hour, dict):
        return {
            "state": "UNAVAILABLE",
            "time_resolution": None,
            "short_liquidation_usd": None,
            "long_liquidation_usd": None,
            "short_share_pct": None,
        }
    try:
        short_usd = _finite(one_hour.get("short_liquidation_usd"), "short_liquidation_usd")
        long_usd = _finite(one_hour.get("long_liquidation_usd"), "long_liquidation_usd")
        if min(short_usd, long_usd) < 0:
            raise TransitionDiagnosticError("negative liquidation")
    except (ValueError, TypeError, OverflowError):
        return {"state": "BLOCKED", "time_resolution": "ROLLING_1H",
                "short_liquidation_usd": None, "long_liquidation_usd": None, "short_share_pct": None}
    total = short_usd + long_usd
    quality = str(snapshot.get("quality_state", ""))
    return {
        "state": "VALID" if quality.startswith("VALID") else "BLOCKED",
        "time_resolution": "ROLLING_1H",
        "short_liquidation_usd": short_usd,
        "long_liquidation_usd": long_usd,
        "short_share_pct": (short_usd / total) * 100.0 if total else None,
    }


def evaluate_transition_mechanisms(
    summaries: dict[str, Any],
    *,
    funding_latest_bp: float | None,
    liquidation_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate mechanism evidence only; never confirm a bull market or trade action."""

    recent = summaries.get("recent_60m") or {}
    impulse = summaries.get("impulse_window") or {}
    recent_30 = summaries.get("recent_30m") or {}
    prior_30 = summaries.get("prior_30m") or {}
    liq = liquidation_context or {}

    impulse_oi = impulse.get("oi_change_pct")
    short_usd = liq.get("short_liquidation_usd")
    long_usd = liq.get("long_liquidation_usd")
    liq_valid = liq.get("state") == "VALID"
    impulse_return = impulse.get("price_change_pct")
    if (
        impulse_oi is not None
        and impulse_oi < 0
        and impulse_return is not None and impulse_return > 0
        and liq_valid and liq.get("time_resolution") == "EVENT_WINDOW"
        and short_usd is not None
        and long_usd is not None
        and short_usd > long_usd
    ):
        squeeze = "SUPPORTED"
    elif impulse_oi is not None and impulse_oi < 0 and (impulse_return is None or impulse_return > 0):
        # Rolling one-hour liquidations cannot identify the shorter impulse.
        squeeze = "PLAUSIBLE"
    elif impulse_oi is None:
        squeeze = "INCONCLUSIVE"
    else:
        squeeze = "NOT_SUPPORTED"

    oi_change = recent.get("oi_change_pct")
    premium_mean = recent.get("premium_mean_bp")
    if (
        oi_change is not None
        and premium_mean is not None
        and funding_latest_bp is not None
        and oi_change > 0
        and premium_mean > 0
        and funding_latest_bp > 0
    ):
        long_fomo = "SUPPORTED"
    elif (
        oi_change is not None
        and premium_mean is not None
        and funding_latest_bp is not None
        and oi_change > 0
        and premium_mean <= 0
        and funding_latest_bp <= 0
    ):
        long_fomo = "NOT_SUPPORTED"
    else:
        long_fomo = "INCONCLUSIVE"

    buy_share = recent.get("spot_buy_share_pct")
    cvd = recent.get("spot_cvd_proxy_usd")
    if (
        oi_change is not None
        and premium_mean is not None
        and buy_share is not None
        and cvd is not None
        and oi_change > 0
        and premium_mean <= 0
        and buy_share > 50.0
        and cvd > 0
    ):
        absorption = "SUPPORTED"
    else:
        # This combination supports aggressive buying only. Nonpositive CVD
        # cannot disprove passive absorption or other buyer support mechanisms.
        absorption = "INCONCLUSIVE"

    persistence = "NOT_YET_CONFIRMED"
    if prior_30 and recent_30:
        first_buy = prior_30.get("spot_buy_share_pct")
        first_cvd = prior_30.get("spot_cvd_proxy_usd")
        second_buy = recent_30.get("spot_buy_share_pct")
        second_cvd = recent_30.get("spot_cvd_proxy_usd")
        if (
            first_buy is not None
            and first_cvd is not None
            and second_buy is not None
            and second_cvd is not None
            and first_buy > 50.0
            and first_cvd > 0
            and second_buy > 50.0
            and second_cvd > 0
        ):
            persistence = "SUPPORTED"

    if long_fomo == "NOT_SUPPORTED" and absorption == "SUPPORTED":
        leverage_quality = "CONSTRUCTIVE"
    elif long_fomo == "SUPPORTED":
        leverage_quality = "CAUTION"
    else:
        leverage_quality = "MIXED"

    price_move = recent.get("price_change_pct")
    if cvd is None or price_move is None:
        sell_response = "UNAVAILABLE"
    elif cvd >= 0:
        sell_response = "NET_AGGRESSIVE_SELLING_NOT_OBSERVED"
    elif price_move >= 0:
        sell_response = "NET_SELL_FLOW_WITH_NONNEGATIVE_PRICE"
    else:
        sell_response = "NET_SELL_FLOW_WITH_PRICE_DECLINE"
    return {
        "spot_sell_flow_price_response": {
            "state": sell_response, "net_aggressive_flow_quote": cvd,
            "price_change_pct": price_move,
            "scope": "SAME_WINDOW_OBSERVATION_ONLY",
            "passive_absorption_confirmed": False,
            "requires_later_independent_test": True,
        },
        "short_squeeze": squeeze,
        "long_fomo_rebuild": long_fomo,
        "spot_demand_absorption": absorption,
        "spot_demand_absorption_semantics": {
            "version": "CRT_SPOT_DEMAND_ABSORPTION_V0.2",
            "scope": "AGGRESSIVE_BUYING_COMBINATION_ONLY",
            "passive_absorption": "NOT_EVALUATED",
        },
        "spot_demand_persistence": persistence,
        "leverage_quality": leverage_quality,
        "machine_regime_judgment": None,
        "machine_may_confirm_bull_transition": False,
        "analyst_judgment_required": True,
    }


def not_requested_transition_diagnostic(reason: str) -> dict[str, Any]:
    return {
        "schema_version": "CRT_BTC_TRANSITION_DIAGNOSTIC_V0.1",
        "state": "NOT_REQUESTED",
        "reason": reason,
        "action_output": "NONE",
        "external_action_authority": "NONE",
        "external_action_performed": False,
        "machine_regime_judgment": None,
        "machine_may_confirm_bull_transition": False,
        "analyst_judgment_required": False,
    }


def blocked_transition_diagnostic(reason: str) -> dict[str, Any]:
    return {
        "schema_version": "CRT_BTC_TRANSITION_DIAGNOSTIC_V0.1",
        "state": "BLOCKED",
        "reason": reason,
        "action_output": "NONE",
        "external_action_authority": "NONE",
        "external_action_performed": False,
        "machine_regime_judgment": None,
        "machine_may_confirm_bull_transition": False,
        "analyst_judgment_required": True,
    }


def build_transition_diagnostic_case(
    bundle: dict[str, Any],
    *,
    wake: dict[str, Any],
    liquidation_snapshot: dict[str, Any] | None,
) -> dict[str, Any]:
    summaries = summarize_transition_bundle(bundle)
    funding_latest_bp = _latest_funding_bp(bundle)
    liquidation = _liquidation_context(liquidation_snapshot)
    mechanisms = evaluate_transition_mechanisms(
        summaries,
        funding_latest_bp=funding_latest_bp,
        liquidation_context=liquidation,
    )
    partial = (summaries["recent_60m"]["oi_change_pct"] is None
               or summaries["recent_60m"]["premium_mean_bp"] is None
               or funding_latest_bp is None)
    return {
        "schema_version": "CRT_BTC_TRANSITION_DIAGNOSTIC_V0.1",
        "state": "READY_FOR_ANALYST",
        "reason": "MATERIAL_BTC_MOVE_DIAGNOSED",
        "action_output": "NONE",
        "external_action_authority": "NONE",
        "external_action_performed": False,
        "source_mode": "DIAGNOSTIC_ONLY_READ_ONLY",
        "formal_metric_authority": "NONE",
        "investment_threshold_authority": "NONE",
        "data_health": {
            "state": "PARTIAL_DIAGNOSTIC" if partial else "VALID_DIAGNOSTIC",
            "source_failures": bundle.get("source_failures", {}),
            "spot_window_qualification": "CLOSED_CONTIGUOUS_60M",
            "scope": "BINANCE_BTCUSDT_DIRECTIONAL_EVENT_DIAGNOSTICS",
            "limitations": [
                "Single-venue directional evidence; not a total-market claim.",
                "Rolling 1h liquidation context is coarser than exact event-window liquidation evidence.",
                "A declining OI with a rising price and rolling liquidations is a squeeze hypothesis, not exact-event attribution.",
                "Spot quote flow is denominated in USDT; the legacy USD proxy field is not a USD conversion.",
                "Spot demand absorption describes an aggressive-buying combination; nonpositive CVD does not rule out passive absorption.",
                "This diagnostic does not alter formal six-layer inputs or locked thresholds.",
            ],
            "provenance": bundle.get("provenance", {}),
        },
        "wake": wake,
        "windows": summaries,
        "funding_latest_bp": funding_latest_bp,
        "liquidation_context": liquidation,
        "mechanism_findings": mechanisms,
        "gpt_handoff": {
            "questions": [
                "Which causal explanation best fits the event?",
                "What alternative explanations remain?",
                "What evidence would invalidate the current mechanism judgment?",
                "Does the BTC regime hypothesis materially strengthen or weaken?",
                "What strategy assumptions change, if any?",
            ],
            "machine_may_confirm_bull_transition": False,
            "machine_may_output_trade_action": False,
        },
    }


def run_live_btc_transition_diagnostics(
    *,
    wake: dict[str, Any],
    liquidation_snapshot: dict[str, Any] | None,
    now_ms: int | None = None,
    http_json: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    if wake.get("state") != "REANALYSIS_REQUESTED":
        return not_requested_transition_diagnostic("REANALYSIS_WAKE_NOT_REQUESTED")
    try:
        bundle = fetch_live_transition_bundle(now_ms=now_ms, http_json=http_json)
        return build_transition_diagnostic_case(
            bundle,
            wake=wake,
            liquidation_snapshot=liquidation_snapshot,
        )
    except Exception as exc:
        return blocked_transition_diagnostic(
            f"DIAGNOSTIC_INPUT_OR_RECONSTRUCTION_FAILED:{type(exc).__name__}:{exc}"
        )
