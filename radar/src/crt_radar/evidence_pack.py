from __future__ import annotations

import hashlib
import json
import math
import time
from copy import deepcopy
from pathlib import Path
from typing import Any

from .btc_etf_intake import add_to_pack as add_btc_etf_evidence
from .assumption_boundary_watch import evaluate_assumption_watch
from .asset_strategy_delta import build_asset_strategy_delta
from .btc_bull_validation import evaluate_btc_bull_validation
from .btc_control_transfer_validation import (
    evaluate_control_transfer_validation,
)
from .change_engine import compute_changes, distill_top_changes
from .issuer_announcement_runner import (
    validate_issuer_announcement_wake,
)
from .mstr_asst_market_health import (
    validate_mstr_asst_market_health, validate_issuer_ratio_observation,
)
from .observation_store import Observation, ObservationStore, extract_observations
from .plan_drift import evaluate_plan_drift
from .premarket_battle_map import (
    ANALYSIS_SECTION_IDS as PREMARKET_ANALYSIS_SECTION_IDS,
    ASSET_ORDER as PREMARKET_ASSET_ORDER,
    CONTRACT_VERSION as PREMARKET_CONTRACT_VERSION,
)
from .premarket_live_market_handoff import validate_premarket_live_market_handoff
from .reanalysis_wake import fuse_reanalysis_wake
from .reflexivity_overlay import build_reflexivity_overlay
from .season_transition_warning_overlay import (
    assert_season_transition_warning_overlay,
    build_season_transition_warning_overlay,
)
from .v110_candidate import evaluate_v110_candidate
from .l6_source_binding import METRICS as L6_FORMAL_METRICS
from .treasury_company_ct import add_treasury_company_ct, add_treasury_valuation_context

from .portfolio_allocation_context import (
    build_common_equity_health,
    build_portfolio_allocation_context,
)

PACK_SCHEMA_VERSION = "CRT_EVIDENCE_PACK_V0.2"
EXTERNAL_ACTION_AUTHORITY = "NONE"
FIRST_SLICE_REQUIRED_FAMILIES = {
    "DOLLAR_STRENGTH_PROXY",
    "OPEN_INTEREST",
    "FUNDING_RATE",
    "LIQUIDATION_AGGREGATES",
}
FIRST_SLICE_OPTIONAL_FAMILIES = {"ONCHAIN_VALUE"}
SIX_LAYER_REQUIRED_METRICS = {
    "L1": {
        "core_inflation_acceleration",
        "unemployment_deterioration",
        "real_policy_rate",
    },
    "L2": {
        "broad_usd_20d_log_change",
        "real_10y_yield_20d_change_bp",
        "nominal_2y_yield_20d_change_bp",
    },
    "L3": {
        "stablecoin_supply_30d_log_change",
        "spot_btc_etp_flow_20d_pct_aum",
        "high_yield_oas_20d_change_bp",
    },
    "L4": {
        "oi_to_market_cap_pct",
        "abs_funding_3d_mean_bp",
        "liquidation_intensity_24h_pct",
        "short_minus_long_liquidation_share_24h",
    },
    "L5": {"mvrv", "nupl", "realized_cap_30d_log_change"},
    "L6": {
        "close_minus_sma200_over_atr20",
        "sma50_minus_sma200_over_atr20",
        "return_20d_over_atr_vol",
        "cvd_20d_share",
    },
}
LOCKED_LAYER_WEIGHTS = {"L1": 20, "L2": 20, "L3": 17, "L4": 25, "L5": 13, "L6": 5}
LOCKED_LIGHT_THRESHOLDS = [-60, -35, 35, 60]


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


def _assert_authority(source_gate: dict[str, Any]) -> None:
    if source_gate.get("external_action_authority") != EXTERNAL_ACTION_AUTHORITY:
        raise ValueError("source gate external_action_authority must be NONE")
    if source_gate.get("external_action_performed") is not False:
        raise ValueError("source gate must not perform external actions")
    if source_gate.get("action_output") != "NONE":
        raise ValueError("source gate action_output must be NONE")


def _evidence_by_family(source_gate: dict[str, Any]) -> dict[str, dict[str, Any]]:
    rows = source_gate.get("evidence")
    if not isinstance(rows, list):
        raise ValueError("source_gate.evidence must be a list")
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        family = row.get("input_family")
        if isinstance(family, str) and family:
            result[family] = row
    return result


def _group_layers(observations: list[Observation]) -> dict[str, Any]:
    layers: dict[str, Any] = {}
    for obs in observations:
        layer_name = obs.layer_id.removeprefix("AS-")
        layer = layers.setdefault(layer_name, {"status": "VALID", "metrics": {}})
        existing = layer["metrics"].get(obs.metric)
        if existing and existing["input_family"] in L6_FORMAL_METRICS and obs.input_family == "PRICE_STRUCTURE_CONTEXT":
            continue
        layer["metrics"][obs.metric] = {
            "value": obs.value_num,
            "as_of_ms": obs.as_of_ms,
            "input_family": obs.input_family,
            "source_id": obs.source_id,
            "quality_state": obs.quality_state,
            "evidence_hash": obs.evidence_hash,
        }
    for layer_name, layer in layers.items():
        required = SIX_LAYER_REQUIRED_METRICS.get(layer_name, set())
        missing = sorted(required - set(layer["metrics"]))
        layer["required_metrics"] = sorted(required)
        layer["missing_required_metrics"] = missing
        layer["status"] = "VALID" if not missing else "PARTIAL"
    return layers


def _model_status(layers: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    missing_by_layer: dict[str, list[str]] = {}
    for layer_name, required in SIX_LAYER_REQUIRED_METRICS.items():
        present = set(layers.get(layer_name, {}).get("metrics", {}))
        missing = sorted(required - present)
        if missing:
            missing_by_layer[layer_name] = missing

    evidence_blockers = [
        f"{layer_name}_{metric}_MISSING"
        for layer_name, metrics in missing_by_layer.items()
        for metric in metrics
    ]
    evidence_blockers.extend(candidate["input_blocked_reasons"])
    evidence_complete = not missing_by_layer and candidate["input_state"] == "COMPLETE"
    candidate_valid = candidate["model_state"] == "VALID_CANDIDATE_OUTPUT"
    router = candidate["season_router"]
    return {
        "six_layer_evidence": {
            "state": "COMPLETE_DIRECTIONAL" if evidence_complete else "BLOCKED",
            "missing_by_layer": missing_by_layer,
            "blocked_reasons": sorted(set(evidence_blockers)),
        },
        "locked_formal_scoring": {
            "state": "VALID_CANDIDATE_EXECUTABLE" if candidate_valid else "CANDIDATE_BLOCKED",
            "reason": (
                "FORMAL_CANDIDATE_AWAITING_EXACT_HASH_APPROVAL"
                if candidate_valid
                else "FORMAL_CANDIDATE_INPUT_OR_HISTORY_BLOCKED"
            ),
            "layer_weights_percent": LOCKED_LAYER_WEIGHTS,
            "light_thresholds": LOCKED_LIGHT_THRESHOLDS,
            "modification_authority": "NONE",
            "score": None,
            "candidate_score": candidate["candidate_score"],
            "candidate_threshold_bucket": candidate["threshold_bucket"],
            "candidate_contract_hash": candidate["candidate_contract_hash"],
            "candidate_output_hash": candidate["candidate_output_hash"],
            "formal_model": "NOT_APPROVED",
            "production": "NOT_APPROVED",
        },
        "btc_season_router": {
            "state": "CANDIDATE_BLOCKED",
            "reason": router["reason"],
            "season": None,
            "candidate_weather_bucket": router["candidate_weather_bucket"],
            "analyst_judgment_required": True,
            "score_may_determine_btc_season": False,
            "formal_model": "NOT_APPROVED",
            "production": "NOT_APPROVED",
        },
    }


def _data_health(source_gate: dict[str, Any]) -> dict[str, Any]:
    rows = source_gate.get("evidence") or []
    invalid: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        state = row.get("quality_state")
        if not (isinstance(state, str) and (state.startswith("VALID") or state == "DIAGNOSTIC_ONLY")):
            invalid.append(
                {
                    "input_family": row.get("input_family"),
                    "quality_state": state,
                    "quality_error": row.get("quality_error"),
                }
            )
    return {
        "source_gate_state": source_gate.get("formal_state"),
        "critical_blockers": deepcopy(source_gate.get("blocked_reasons", [])),
        "unusable_or_missing_evidence": invalid,
        "runtime_checks": deepcopy(source_gate.get("runtime_checks", [])),
        "source_registry_hash": source_gate.get("source_registry_hash"),
    }


def _pack_state(source_gate: dict[str, Any], evidence_by_family: dict[str, dict[str, Any]], changes: dict[str, Any]) -> str:
    if source_gate.get("formal_state") == "BLOCKED":
        return "BLOCKED"
    for family in FIRST_SLICE_REQUIRED_FAMILIES:
        row = evidence_by_family.get(family)
        if row is None or not str(row.get("quality_state", "")).startswith("VALID"):
            return "BLOCKED"
    optional_missing = any(
        family not in evidence_by_family or not str(evidence_by_family[family].get("quality_state", "")).startswith("VALID")
        for family in FIRST_SLICE_OPTIONAL_FAMILIES
    )
    history_available = any(
        horizon.get("history_state") == "AVAILABLE"
        for metric in changes.values()
        for horizon in metric.get("horizons", {}).values()
    )
    history_blocked = any(
        str(horizon.get("history_state", "")).endswith("_BLOCKED")
        for metric in changes.values()
        for horizon in metric.get("horizons", {}).values()
    )
    if history_blocked:
        return "BLOCKED"
    if optional_missing or not history_available:
        return "PARTIAL_FOR_ANALYST"
    return "READY_FOR_ANALYST"


def _contract_surface(
    source_gate: dict[str, Any],
    reflexivity_input: dict[str, Any] | None,
) -> dict[str, Any]:
    blocked_reasons = source_gate.get("blocked_reasons")
    if not isinstance(blocked_reasons, list):
        blocked_reasons = []
    return build_reflexivity_overlay(
        reflexivity_input,
        source_gate_blocked_reasons=blocked_reasons,
    )


def _assert_analyst_fields_unfilled(battle_map: dict[str, Any]) -> None:
    rows = battle_map.get("first_screen")
    if not isinstance(rows, list):
        raise ValueError("premarket battle map first screen missing")
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("premarket battle map first-screen row invalid")
        if row.get("light") is not None:
            raise ValueError("premarket battle map machine-filled analyst light")
        if row.get("entry_shares_delta") is not None:
            raise ValueError("premarket battle map machine-filled entry shares")
        entry = row.get("entry_condition")
        if not isinstance(entry, dict) or any(value is not None for value in entry.values()):
            raise ValueError("premarket battle map machine-filled entry condition")
        exits = row.get("exit_condition")
        if not isinstance(exits, dict):
            raise ValueError("premarket battle map exit condition invalid")
        for channel in ("stop_loss", "take_profit"):
            condition = exits.get(channel)
            if not isinstance(condition, dict) or any(
                value is not None for value in condition.values()
            ):
                raise ValueError("premarket battle map machine-filled exit condition")
        deltas = row.get("exit_shares_delta")
        if deltas != {"stop_loss": None, "take_profit": None}:
            raise ValueError("premarket battle map machine-filled exit shares")


def _premarket_market_data_surface(
    *,
    live_market_handoff: dict[str, Any],
    battle_map: dict[str, Any],
) -> dict[str, Any]:
    handoff = validate_premarket_live_market_handoff(live_market_handoff)
    if not isinstance(battle_map, dict):
        raise ValueError("premarket battle map must be an object")
    if battle_map.get("contract_version") != PREMARKET_CONTRACT_VERSION:
        raise ValueError("premarket battle map contract version mismatch")
    expected = {
        "action_output": "NONE",
        "external_action_authority": "NONE",
        "external_action_performed": False,
        "machine_may_execute_trade": False,
        "capital_decision_authority": "USER_ONLY",
        "analyst_judgment_required": True,
    }
    for key, value in expected.items():
        if battle_map.get(key) != value:
            raise ValueError(f"premarket battle map authority mismatch: {key}")
    if battle_map.get("source_mode") != handoff["source_mode"]:
        raise ValueError("premarket battle map source mode mismatch")
    if battle_map.get("live_market_handoff") != handoff:
        raise ValueError("premarket battle map handoff mismatch")
    rows = battle_map.get("first_screen")
    if not isinstance(rows, list) or [row.get("asset") for row in rows] != PREMARKET_ASSET_ORDER:
        raise ValueError("premarket battle map asset order mismatch")
    sections = battle_map.get("analysis_sections")
    if not isinstance(sections, list) or [row.get("id") for row in sections] != PREMARKET_ANALYSIS_SECTION_IDS:
        raise ValueError("premarket battle map analysis section order mismatch")
    _assert_analyst_fields_unfilled(battle_map)
    return {
        "state": battle_map.get("state"),
        "live_market_handoff": deepcopy(handoff),
        "battle_map": deepcopy(battle_map),
        "action_output": "NONE",
        "external_action_authority": "NONE",
        "external_action_performed": False,
        "machine_may_execute_trade": False,
        "capital_decision_authority": "USER_ONLY",
        "analyst_judgment_required": True,
    }


def attach_premarket_market_data(
    evidence_pack: dict[str, Any],
    *,
    live_market_handoff: dict[str, Any],
    battle_map: dict[str, Any],
) -> dict[str, Any]:
    if not isinstance(evidence_pack, dict):
        raise ValueError("evidence pack must be an object")
    if evidence_pack.get("action_output") != "NONE":
        raise ValueError("evidence pack action_output must remain NONE")
    authority = evidence_pack.get("authority")
    if not isinstance(authority, dict):
        raise ValueError("evidence pack authority missing")
    if authority.get("external_action_authority") != "NONE":
        raise ValueError("evidence pack external action authority must remain NONE")
    if authority.get("external_action_performed") is not False:
        raise ValueError("evidence pack external action performed must remain false")
    capital_authority = authority.get("capital_decision_authority")
    if capital_authority not in {None, "USER_ONLY"}:
        raise ValueError("evidence pack capital decision authority must remain USER_ONLY")

    supplied_hash = evidence_pack.get("evidence_pack_hash")
    material = deepcopy(evidence_pack)
    material.pop("evidence_pack_hash", None)
    if supplied_hash is not None and supplied_hash != _sha256(material):
        raise ValueError("evidence pack hash mismatch before premarket attachment")

    result = deepcopy(material)
    result["authority"]["capital_decision_authority"] = "USER_ONLY"
    result["premarket_market_data"] = _premarket_market_data_surface(
        live_market_handoff=live_market_handoff,
        battle_map=battle_map,
    )
    result["evidence_pack_hash"] = _sha256(result)
    return result


def build_evidence_pack(
    source_gate: dict[str, Any],
    *,
    observation_db: str | Path,
    generated_at_ms: int | None = None,
    reflexivity_input: dict[str, Any] | None = None,
    dvol_regime_watch: dict[str, Any] | None = None,
    reanalysis_wake: dict[str, Any] | None = None,
    transition_diagnostic: dict[str, Any] | None = None,
    btc_entry_gate: dict[str, Any] | None = None,
    assumption_watch_context: dict[str, Any] | None = None,
    private_context: dict[str, Any] | None = None,
    broker_capital_observation: dict[str, Any] | None = None,
    user_capital_intent: dict[str, Any] | None = None,
    mstr_asst_market_health: dict[str, Any] | None = None,
    qualified_equity_daily_source: dict[str, Any] | None = None,
    issuer_ratio_observation: dict[str, Any] | None = None,
    issuer_announcement_wake: dict[str, Any] | None = None,
    issuer_event_ledger: str | Path | None = None,
    premarket_live_market_handoff: dict[str, Any] | None = None,
    premarket_battle_map: dict[str, Any] | None = None,
    institutional_flow_context: dict[str, Any] | None = None,
    previous_season_transition_overlay: dict[str, Any] | None = None,
    season_transition_replay_context: dict[str, Any] | None = None,
    btc_control_transfer_validation_evidence: dict[str, Any] | None = None,
    treasury_company_ct_input: dict[str, Any] | None = None,
    treasury_company_ct_inputs: dict[str, Any] | None = None,
    issuer_ct_archive: str | Path | None = None,
    issuer_source_verification_required: bool = False,
    treasury_valuation_inputs: dict[str, Any] | None = None,
    btc_long_horizon_context: dict[str, Any] | None = None,
    portfolio_allocation_inputs: dict[str, Any] | None = None,
    fixed_income_inputs: dict[str, Any] | None = None,
    previous_income_policy_anchor: Any = None,
    btc_etf_archive: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not isinstance(source_gate, dict):
        raise ValueError("source_gate must be an object")
    _assert_authority(source_gate)
    generated_at = int(time.time() * 1000) if generated_at_ms is None else int(generated_at_ms)
    retained_capital = ((private_context or {}).get("profile", {}).get("capital_reconciliation") or {})
    if broker_capital_observation is not None or user_capital_intent is not None or retained_capital:
        from .broker_capital_observation import BLOCKED_BROKER_REASONS, reconcile_capital
        from .private_profile import apply_broker_capital_state
        reconciled_capital = reconcile_capital(
            broker_capital_observation if broker_capital_observation is not None else retained_capital.get("broker_observed"),
            user_capital_intent if user_capital_intent is not None else retained_capital.get("user_confirmed"),
            at_ms=generated_at)
        if (broker_capital_observation is None and retained_capital.get("broker_observed") is None
                and retained_capital.get("reason") in BLOCKED_BROKER_REASONS):
            reconciled_capital["reason"] = retained_capital["reason"]
        private_context = apply_broker_capital_state(private_context, reconciled_capital)
    observations = extract_observations(source_gate, recorded_at_ms=generated_at)
    evidence_by_family = _evidence_by_family(source_gate)

    layers = _group_layers(observations)
    with ObservationStore(observation_db) as store:
        store.record(observations)
        changes = compute_changes(store, observations)
        top_changes = distill_top_changes(changes, limit=8)
        formal_candidate = evaluate_v110_candidate(
            layers,
            store,
            evaluation_at_ms=generated_at,
        )

    pack: dict[str, Any] = {
        "schema_version": PACK_SCHEMA_VERSION,
        "action_output": "NONE",
        "generated_at_ms": generated_at,
        "source_gate_run_id": source_gate.get("run_id"),
        "source_gate_idempotency_key": source_gate.get("idempotency_key"),
        "scope": {
            "slice": "SIX_LAYER_EVIDENCE_TRANSITION_V0.3",
            "available_layers": sorted(layers),
            "not_yet_in_slice": sorted(set(SIX_LAYER_REQUIRED_METRICS) - set(layers)),
            "note": "The V1.10 locked-constant candidate is executable and fail-closed. Formal scoring and BTC season remain unapproved.",
        },
        "authority": {
            "production": "NOT_APPROVED",
            "external_action_authority": EXTERNAL_ACTION_AUTHORITY,
            "external_action_performed": False,
            "analyst_judgment_required": True,
            "capital_decision_authority": "USER_ONLY",
        },
        "data_health": _data_health(source_gate),
        "layers": layers,
        "model_status": _model_status(layers, formal_candidate),
        "formal_candidate": formal_candidate,
        "changes": changes,
        "distillation": {
            "top_changes": top_changes,
            "formal_extremes": [],
            "divergences": [],
            "data_quality_conflicts": deepcopy(source_gate.get("blocked_reasons", [])),
            "note": "No investment-semantic extreme or divergence rule is invented in this first slice.",
        },
        **_contract_surface(source_gate, reflexivity_input),
        "analyst_output": {
            "season": None,
            "weather": None,
            "dominant_forces": None,
            "asset_roles": None,
            "capital_strategy": None,
        },
    }
    # Preserve existing FRED level observations for read-only reports. These
    # are facts, not additional scoring inputs or a substitute for DXY/10Y nominal.
    for family, fields in (("MACRO_CONTEXT", ("effective_fed_funds_rate_pct", "effective_fed_funds_change_bp")),
            ("RATES_CONTEXT", ("broad_usd_index", "real_10y_yield_pct", "nominal_2y_yield_pct"))):
        parsed = source_gate.get("parsed", {}).get(family, {})
        evidence = evidence_by_family.get(family, {})
        if not str(evidence.get("quality_state", "")).startswith("VALID"):
            continue
        for field in fields:
            value = parsed.get(field)
            if type(value) not in (int, float) or not math.isfinite(value):
                continue
            observed = (parsed.get("fed_funds_observed_at_ms") if family == "MACRO_CONTEXT"
                else parsed.get("level_observed_at_ms", {}).get(field))
            pack["asset_facts"]["items"].append({"fact_type": "MACRO_REPORTED_LEVEL", "metric_id": field,
                "asset_fact_id": evidence["source_id"]+":"+field, "value": value,
                "as_of_ms": observed, "source_id": evidence["source_id"], "evidence_hash": evidence["evidence_hash"],
                "quality_state": evidence["quality_state"], "formal_model_input": False,
                "comparison_observed_at_ms": parsed.get("fed_funds_previous_at_ms") if field.endswith("change_bp") else None})
            facts = pack["asset_facts"]
            if "overlay_hash" in facts:
                facts["upstream_overlay_hash"] = facts.pop("overlay_hash")
            facts.pop("empty_reason", None)
            facts.update(section_state="PARTIAL", coverage_state="PARTIAL")
    if dvol_regime_watch is not None:
        pack["dvol_regime_watch"] = deepcopy(dvol_regime_watch)
    if reanalysis_wake is not None:
        pack["reanalysis_wake"] = deepcopy(reanalysis_wake)
    if transition_diagnostic is not None:
        pack["transition_diagnostic"] = deepcopy(transition_diagnostic)
    if btc_entry_gate is not None:
        pack["btc_entry_gate"] = deepcopy(btc_entry_gate)
    if private_context is not None:
        pack["private_context"] = deepcopy(private_context)

    if btc_long_horizon_context is not None:
        if not isinstance(
            btc_long_horizon_context,
            dict,
        ):
            raise ValueError(
                "btc_long_horizon_context must be an object"
            )
        if (
            btc_long_horizon_context.get(
                "action_output"
            )
            != "NONE"
            or btc_long_horizon_context.get(
                "external_action_authority"
            )
            != "NONE"
        ):
            raise ValueError(
                "BTC long-horizon authority must remain NONE"
            )
        pack["btc_long_horizon_context"] = deepcopy(
            btc_long_horizon_context
        )
    if issuer_announcement_wake is not None:
        pack["issuer_announcement_wake"] = (
            validate_issuer_announcement_wake(
                issuer_announcement_wake,
                generated_at_ms=generated_at,
            )
        )
    if issuer_ratio_observation is not None:
        pack["issuer_ratio_observation"] = validate_issuer_ratio_observation(
            issuer_ratio_observation, generated_at_ms=generated_at,
        )
    if mstr_asst_market_health is not None:
        pack["mstr_asst_market_health"] = (
            validate_mstr_asst_market_health(
                mstr_asst_market_health
            )
        )
    if qualified_equity_daily_source is not None:
        from .ibkr_market_health_sources import (FOUR_DAILY_SCHEMA, FIVE_DAILY_SCHEMA,
            validate_four_asset_daily_proof, validate_five_asset_daily_proof)
        pack["qualified_equity_daily_source"] = deepcopy(qualified_equity_daily_source)
        if (isinstance(qualified_equity_daily_source, dict)
                and qualified_equity_daily_source.get("schema_version") in {FOUR_DAILY_SCHEMA, FIVE_DAILY_SCHEMA}):
            validate_prices = (validate_five_asset_daily_proof
                if qualified_equity_daily_source["schema_version"] == FIVE_DAILY_SCHEMA
                else validate_four_asset_daily_proof)
            pack["qualified_equity_prices"] = validate_prices(
                qualified_equity_daily_source, at_ms=generated_at)
    if (premarket_live_market_handoff is None) != (premarket_battle_map is None):
        raise ValueError("premarket handoff and battle map must be supplied together")
    if premarket_live_market_handoff is not None and premarket_battle_map is not None:
        pack["premarket_market_data"] = _premarket_market_data_surface(
            live_market_handoff=premarket_live_market_handoff,
            battle_map=premarket_battle_map,
        )

    pack["plan_drift"] = evaluate_plan_drift(
        private_context=private_context,
        layers=layers,
    )

    fused_reanalysis_wake = fuse_reanalysis_wake(
        pack.get("reanalysis_wake"),
        plan_drift=pack["plan_drift"],
        issuer_ratio_observation=pack.get("issuer_ratio_observation"),
        issuer_announcement_wake=pack.get(
            "issuer_announcement_wake"
        ),
        mstr_asst_market_health=pack.get(
            "mstr_asst_market_health"
        ),
    )

    if fused_reanalysis_wake is not None:
        pack["reanalysis_wake"] = fused_reanalysis_wake

    assumption_watch = None
    if assumption_watch_context is not None:
        assumption_watch = evaluate_assumption_watch(
            btc_entry_gate=btc_entry_gate,
            research_context=assumption_watch_context,
        )
        pack["assumption_watch"] = assumption_watch
    pack["pack_state"] = _pack_state(source_gate, evidence_by_family, changes)
    pack["btc_bull_validation"] = evaluate_btc_bull_validation(
        pack_state=pack["pack_state"],
        btc_entry_gate=btc_entry_gate,
        transition_diagnostic=transition_diagnostic,
        layers=layers,
        generated_at_ms=generated_at,
    )
    with ObservationStore(observation_db) as research_store:
        pack["btc_control_transfer_validation"] = evaluate_control_transfer_validation(
            btc_control_transfer_validation_evidence, observation_store=research_store,
            evaluated_at_ms=generated_at, require_observed_evidence=True)
        if previous_season_transition_overlay is None:
            previous_season_transition_overlay = research_store.latest_research_event("warning_snapshot")
    pack["season_transition_warning_overlay"] = (
        build_season_transition_warning_overlay(
            formal_candidate=formal_candidate,
            layers=layers,
            changes=changes,
            btc_bull_validation=pack["btc_bull_validation"],
            btc_entry_gate=btc_entry_gate,
            transition_diagnostic=transition_diagnostic,
            generated_at_ms=generated_at,
            institutional_flow_context=institutional_flow_context,
            previous_overlay=previous_season_transition_overlay,
            historical_replay_context=season_transition_replay_context,
            btc_control_transfer_validation=pack[
                "btc_control_transfer_validation"
            ],
        )
    )
    assert_season_transition_warning_overlay(
        pack["season_transition_warning_overlay"]
    )
    warning = pack["season_transition_warning_overlay"]
    lifecycle = warning["historical_replay"].get("warning_lifecycle", [])
    if lifecycle:
        with ObservationStore(observation_db) as research_store:
            for event in lifecycle:
                research_store.record_research_event("warning:"+event["event_id"], "warning_lifecycle", event)
            previous_history = (previous_season_transition_overlay or {}).get("historical_replay", {})
            if (previous_history.get("warning_lifecycle") != lifecycle
                    or previous_history.get("ground_truth_outcome") != warning["historical_replay"].get("ground_truth_outcome")):
                research_store.record_research_event("warning_snapshot:"+warning["overlay_hash"], "warning_snapshot", warning)
    from .issuer_fact_history import guard_company_source_versions
    if treasury_company_ct_input is not None and treasury_company_ct_inputs is not None:
        raise ValueError("Supply singular or per-asset CT inputs, not both")
    if treasury_company_ct_input is not None:
        issuer_asset = {"CIK-0001050446":"MSTR","CIK-0001920406":"ASST"}.get(treasury_company_ct_input.get("issuer_id"))
        if issuer_asset is None:
            raise ValueError("CT issuer binding mismatch")
        treasury_company_ct_inputs = {issuer_asset: treasury_company_ct_input}
        treasury_company_ct_input = None
    with ObservationStore(observation_db) as issuer_store:
        treasury_company_ct_inputs, treasury_valuation_inputs, freshness = guard_company_source_versions(
            issuer_store,ct_inputs=treasury_company_ct_inputs,valuation_inputs=treasury_valuation_inputs,
            archive=issuer_ct_archive,as_of_ms=generated_at,require_archive=issuer_source_verification_required)
        if isinstance(issuer_ct_archive, (str, Path)):
            from .diluted_equity_mnav import archive_references
            for reference in archive_references(issuer_ct_archive, issuer_store, generated_at):
                pack["asset_facts"]["items"].append(dict(fact_type="CURRENT_DILUTED_MNAV",
                    asset_id=reference["asset_id"], evidence=reference))
    for asset, status in freshness.items():
        pack["asset_facts"]["items"].append(dict(fact_type="ISSUER_SOURCE_FRESHNESS",asset_id=asset,
            issuer_id=status["issuer_id"],evidence=status))
        for field,code in status["blocked_fields"].items():
            pack["blockers"]["items"].append(dict(scope="CALCULATION",issuer_id=status["issuer_id"],
                section="issuer_source_freshness",claim=field,reason=code,
                affected_ids=[status["issuer_id"]+":"+field]))
    if freshness:
        for name in ("asset_facts","blockers"):
            section=pack[name]
            if name == "blockers" and not section["items"]:
                continue
            section.pop("empty_reason",None)
            if "overlay_hash" in section:
                section["upstream_overlay_hash"]=section.pop("overlay_hash")
            if section.get("section_state")=="READY":
                section["section_state"]="PARTIAL"
    if treasury_company_ct_inputs is not None:
        issuers = {"MSTR": "CIK-0001050446", "ASST": "CIK-0001920406"}
        if not isinstance(treasury_company_ct_inputs, dict) or set(treasury_company_ct_inputs) - set(issuers):
            raise ValueError("CT inputs must be keyed by MSTR/ASST")
        for asset, data in sorted(treasury_company_ct_inputs.items()):
            if not isinstance(data, dict) or data.get("issuer_id") != issuers[asset]:
                raise ValueError("CT asset/issuer binding mismatch")
            add_treasury_company_ct(pack, data)
    if treasury_valuation_inputs is not None:
        add_treasury_valuation_context(pack, treasury_valuation_inputs)
    if (treasury_company_ct_input is not None or treasury_company_ct_inputs is not None) and portfolio_allocation_inputs is None:
        pack["common_equity_health"] = build_common_equity_health(pack)
    if portfolio_allocation_inputs is not None:
        portfolio_bundle = build_portfolio_allocation_context(
            pack=pack,
            private_context=private_context,
            inputs=portfolio_allocation_inputs,
        )
        pack.update(portfolio_bundle)
    # Income facts do not depend on BTC research. Preserve unrelated legacy
    # bridges: an entirely absent income source is not a new market section.
    income_facts_present = any(
        isinstance(fact, dict) and fact.get("security_id") in {"SEC-STRC-PERP", "SATA", "SATS"}
        for event in (pack.get("issuer_announcement_wake") or {}).get("new_events", [])
        for fact in event.get("normalized_facts", [])
    )
    archived_sats_schedules = []
    if issuer_ct_archive is not None:
        archived_sats_schedules = [
            r for r in ((treasury_company_ct_inputs or {}).get("ASST", {}).get("source_binding") or {}).get("observations", [])
            if r.get("claim") == "SATS_DECLARED_DISTRIBUTION_SCHEDULE"]
    capital_observed = ((private_context or {}).get("profile", {}).get("capital_reconciliation") or {}).get("broker_observed")
    if (assumption_watch_context is not None or fixed_income_inputs is not None
            or previous_income_policy_anchor is not None
            or capital_observed is not None or income_facts_present or archived_sats_schedules or "qualified_equity_prices" in pack):
        pack["asset_strategy_delta"] = build_asset_strategy_delta(
            btc_entry_gate=btc_entry_gate, assumption_watch=assumption_watch,
            private_context=private_context,
            portfolio_allocation_context=pack.get("portfolio_allocation_context"),
            issuer_announcement_wake=pack.get("issuer_announcement_wake"),
            fixed_income_inputs=fixed_income_inputs, at_ms=generated_at,
            previous_income_policy_anchor=previous_income_policy_anchor,
            archived_sats_schedules=archived_sats_schedules,
            qualified_equity_prices=pack.get("qualified_equity_prices"),
        )
    if btc_etf_archive is not None:
        add_btc_etf_evidence(pack, btc_etf_archive)
    if issuer_event_ledger is not None:
        from .issuer_announcement_runner import _canonical_hash, ZERO_HASH
        historical = []
        previous_hash = ZERO_HASH
        sequence = 0
        try:
            for line in Path(issuer_event_ledger).read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                record = json.loads(line)
                material = {k: v for k, v in record.items() if k != "record_hash"}
                if (record.get("previous_record_hash") != previous_hash
                        or record.get("sequence") != sequence + 1
                        or record.get("record_hash") != _canonical_hash(material)):
                    raise ValueError("ISSUER_LEDGER_CHAIN_INVALID")
                previous_hash = record["record_hash"]
                sequence += 1
                detected = record["detected_at_ms"]
                if type(detected) is not int or not 0 < detected <= generated_at:
                    raise ValueError("ISSUER_LEDGER_VISIBILITY_INVALID")
                historical.append({"event": record["event"], "record_hash": previous_hash,
                    "detected_at_ms": detected, "policy_state": "UNCONFIRMED",
                    "active_for_calculation": False})
            pack["issuer_policy_history_research"] = {
                "state": "RESEARCH_ONLY", "items": historical,
                "coverage_state": "UNVERIFIED", "action_output": "NONE"}
        except (OSError, ValueError, KeyError, TypeError) as exc:
            pack["issuer_policy_history_research"] = {
                "state": "BLOCKED", "items": [], "reason": str(exc),
                "coverage_state": "UNVERIFIED", "action_output": "NONE"}
    pack["evidence_pack_hash"] = _sha256(pack)
    return pack
