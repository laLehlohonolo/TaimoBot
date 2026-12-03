"""Administrator-only Strategy Intelligence Lab candidate registry.

This first vertical slice stores research candidates and review decisions.
It does not execute strategies, run backtests, or connect candidates to orders.
"""
import json
import sqlite3
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .auth_routes import current_user, require_admin
from .database import get_connection
from .market_observation_store import (
    inspect_market_observation_coverage,
    inspect_market_observation_quality,
)

router = APIRouter(
    prefix="/admin/brain/strategy-candidates",
    tags=["admin strategy intelligence"],
)


class CandidateCreateRequest(BaseModel):
    name: str = Field(min_length=3, max_length=120)
    hypothesis: str = Field(min_length=20, max_length=4000)
    instruments: list[str] = Field(min_length=1, max_length=20)
    timeframes: list[str] = Field(min_length=1, max_length=12)
    market_conditions: str = Field(min_length=10, max_length=2000)
    entry_logic: str = Field(min_length=20, max_length=4000)
    exit_logic: str = Field(min_length=20, max_length=4000)
    invalidation_logic: str = Field(min_length=10, max_length=2000)
    risk_notes: str = Field(min_length=10, max_length=2000)


class CandidateDecisionRequest(BaseModel):
    decision: str = Field(pattern=r"^(REQUEST_MORE_RESEARCH|REJECT|APPROVE_FOR_STAGING)$")
    rationale: str = Field(min_length=10, max_length=3000)


def _candidate_dict(row):
    result = dict(row)
    result["instruments"] = json.loads(result.pop("instruments_json"))
    result["timeframes"] = json.loads(result.pop("timeframes_json"))
    return result


@router.post("", status_code=201)
def create_candidate(request: CandidateCreateRequest, user=Depends(current_user)):
    require_admin(user)
    candidate_id = "brainstrat_" + uuid.uuid4().hex
    now = datetime.now(timezone.utc).isoformat()
    instruments = sorted({item.strip().upper() for item in request.instruments if item.strip()})
    timeframes = sorted({item.strip().upper() for item in request.timeframes if item.strip()})
    if not instruments or len(instruments) != len(request.instruments):
        raise HTTPException(status_code=400, detail="Instrument entries must be non-empty and unique.")
    if not timeframes or len(timeframes) != len(request.timeframes):
        raise HTTPException(status_code=400, detail="Timeframe entries must be non-empty and unique.")

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO brain_strategy_candidates (
                candidate_id, name, hypothesis, instruments_json, timeframes_json,
                market_conditions, entry_logic, exit_logic, invalidation_logic,
                risk_notes, status, created_by, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'RESEARCH', ?, ?, ?)
            """,
            (
                candidate_id, request.name.strip(), request.hypothesis.strip(),
                json.dumps(instruments), json.dumps(timeframes),
                request.market_conditions.strip(), request.entry_logic.strip(),
                request.exit_logic.strip(), request.invalidation_logic.strip(),
                request.risk_notes.strip(), user["user_id"], now, now,
            ),
        )
        connection.execute(
            """
            INSERT INTO brain_strategy_lab_audit (
                event_id, candidate_id, actor_user_id, event_type, details_json, created_at
            ) VALUES (?, ?, ?, 'CANDIDATE_CREATED', ?, ?)
            """,
            (uuid.uuid4().hex, candidate_id, user["user_id"],
             json.dumps({"status": "RESEARCH"}), now),
        )
        row = connection.execute(
            "SELECT * FROM brain_strategy_candidates WHERE candidate_id = ?",
            (candidate_id,),
        ).fetchone()
    return _candidate_dict(row)


@router.get("")
def list_candidates(user=Depends(current_user)):
    require_admin(user)
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT * FROM brain_strategy_candidates
            ORDER BY created_at DESC, candidate_id
            LIMIT 250
            """
        ).fetchall()
    return {"count": len(rows), "candidates": [_candidate_dict(row) for row in rows]}


@router.get("/data-readiness")
def strategy_data_readiness(
    symbol: str,
    timeframe: str,
    user=Depends(current_user),
):
    """Admin-only, read-only inventory of market data available for research."""
    require_admin(user)
    from .instruments import get_instrument
    from .market_observations import SUPPORTED_TIMEFRAMES

    try:
        instrument = get_instrument(symbol)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    if timeframe not in SUPPORTED_TIMEFRAMES:
        raise HTTPException(status_code=400, detail="Unsupported observation timeframe.")

    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT COUNT(*) AS observation_count,
                   MIN(observed_at) AS earliest_timestamp,
                   MAX(observed_at) AS latest_timestamp,
                   COUNT(DISTINCT source) AS source_count,
                   COUNT(DISTINCT provenance_status) AS provenance_status_count
            FROM market_observations
            WHERE symbol = ? AND timeframe = ?
            """,
            (instrument["symbol"], timeframe),
        ).fetchone()
        provenance = connection.execute(
            """
            SELECT source, provenance_status, COUNT(*) AS count
            FROM market_observations
            WHERE symbol = ? AND timeframe = ?
            GROUP BY source, provenance_status
            ORDER BY source, provenance_status
            """,
            (instrument["symbol"], timeframe),
        ).fetchall()

    count = row["observation_count"]
    return {
        "symbol": instrument["symbol"],
        "timeframe": timeframe,
        "observation_count": count,
        "earliest_timestamp": row["earliest_timestamp"],
        "latest_timestamp": row["latest_timestamp"],
        "source_count": row["source_count"],
        "provenance_status_count": row["provenance_status_count"],
        "provenance_breakdown": [dict(item) for item in provenance],
        "data_available": count > 0,
        "provenance_verified": bool(count) and all(
            item["provenance_status"] == "VERIFIED"
            for item in provenance
        ),
        "eligible_for_backtest": False,
        "eligibility_note": (
            "Backtesting remains disabled until feed provenance, candle continuity, "
            "cost assumptions and deterministic replay are independently validated."
        ),
        "read_only": True,
        "signals_generated": False,
        "execution_triggered": False,
    }


@router.get("/data-coverage")
def strategy_data_coverage(
    symbol: str,
    timeframe: str,
    source: str | None = None,
    user=Depends(current_user),
):
    """Admin-only, read-only historical candle coverage by source."""
    require_admin(user)
    from .market_observation_store import inspect_market_observation_coverage

    try:
        with get_connection() as connection:
            return inspect_market_observation_coverage(
                connection, symbol=symbol, timeframe=timeframe, source=source
            )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@router.get("/market-data-quality")
def strategy_market_data_quality(
    symbol: str,
    timeframe: str,
    user=Depends(current_user),
):
    """Admin-only, read-only freshness, cadence and gap diagnostics for synthetic feeds."""
    require_admin(user)
    from .market_observation_store import inspect_market_observation_quality

    try:
        with get_connection() as connection:
            report = inspect_market_observation_quality(
                connection, symbol=symbol, timeframe=timeframe
            )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    return {
        **report,
        "read_only": True,
        "provenance_verified": False,
        "eligible_for_backtest": False,
        "signals_generated": False,
        "execution_triggered": False,
    }




@router.get("/provider-readiness")
def market_provider_readiness(user=Depends(current_user)):
    """Report provider trust configuration without mistaking configuration for verified evidence."""
    require_admin(user)
    from .market_provider_registry import load_market_provider_configuration

    configuration = load_market_provider_configuration()
    from .market_provider_auth_policy import assess_market_data_authentication

    authentication_assessment = assess_market_data_authentication(
        configuration.get("provider_id")
    )
    trusted = configuration.get("trusted_configuration") or {}
    verification_flags = (
        "source_verified",
        "symbol_mapping_verified",
        "provenance_verified",
        "broker_specification_verified",
    )
    configured_flags = {
        field: trusted.get(field) is True
        for field in verification_flags
    }
    adapter_implemented = configuration.get("evidence_adapter_status") == "IMPLEMENTED"
    return {
        "provider_id": configuration.get("provider_id"),
        "authentication_assessment": authentication_assessment,
        "configuration_status": configuration.get("configuration_status"),
        "configured_verification_flags": configured_flags,
        "evidence_adapter_status": configuration.get("evidence_adapter_status"),
        "provider_status": "NOT_IMPLEMENTED" if not adapter_implemented else "AWAITING_LIVE_EVIDENCE",
        "configuration_claims_fully_set": bool(configured_flags)
            and all(configured_flags.values()),
        "trust_verified": False,
        "reason": (
            "Server configuration flags are declarations only; an authenticated "
            "evidence adapter and independently checked live evidence are required."
        ),
        "gates": {
            "market_data_trusted": False,
            "backtests_enabled": False,
            "signals_generated": False,
            "orders_submitted": False,
            "live_execution_enabled": False,
        },
        "read_only": True,
    }


@router.get("/research-readiness")
def research_readiness_snapshot(user=Depends(current_user)):
    """Admin-only evidence inventory; this is not a strategy-performance verdict."""
    require_admin(user)
    with get_connection() as connection:
        candidate_rows = connection.execute(
            """
            SELECT status, COUNT(*) AS count
            FROM brain_strategy_candidates
            GROUP BY status
            """
        ).fetchall()
        observation = connection.execute(
            """
            SELECT COUNT(*) AS observation_count,
                   COUNT(DISTINCT symbol) AS symbol_count,
                   COUNT(DISTINCT timeframe) AS timeframe_count,
                   SUM(CASE WHEN provenance_status = 'VERIFIED' THEN 1 ELSE 0 END)
                       AS verified_count,
                   SUM(CASE WHEN provenance_status <> 'VERIFIED' THEN 1 ELSE 0 END)
                       AS unverified_count
            FROM market_observations
            """
        ).fetchone()
        trade_rows = connection.execute(
            """
            SELECT COALESCE(pa.settlement_currency, 'UNKNOWN') AS currency,
                   COUNT(*) AS closed_trade_count,
                   COALESCE(SUM(t.realized_pnl), 0) AS realized_pnl
            FROM trades AS t
            JOIN paper_accounts AS pa ON pa.account_id = t.account_id
            WHERE t.status = 'CLOSED'
            GROUP BY COALESCE(pa.settlement_currency, 'UNKNOWN')
            ORDER BY currency
            """
        ).fetchall()
        trade_counts = connection.execute(
            """
            SELECT COUNT(*) AS total_trade_count,
                   SUM(CASE WHEN status = 'OPEN' THEN 1 ELSE 0 END) AS open_trade_count,
                   SUM(CASE WHEN status = 'CLOSED' THEN 1 ELSE 0 END) AS closed_trade_count
            FROM trades
            """
        ).fetchone()

    candidate_statuses = {
        "RESEARCH": 0,
        "REJECTED": 0,
        "APPROVED_FOR_STAGING": 0,
    }
    candidate_statuses.update({
        row["status"]: row["count"] for row in candidate_rows
    })
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "candidate_inventory": {
            "total": sum(candidate_statuses.values()),
            "by_status": candidate_statuses,
        },
        "market_data_inventory": {
            "observation_count": observation["observation_count"] or 0,
            "symbol_count": observation["symbol_count"] or 0,
            "timeframe_count": observation["timeframe_count"] or 0,
            "verified_observation_count": observation["verified_count"] or 0,
            "unverified_observation_count": observation["unverified_count"] or 0,
            "provenance_verified": bool(observation["observation_count"])
                and observation["unverified_count"] == 0
                and observation["verified_count"] == observation["observation_count"],
        },
        "paper_trading_inventory": {
            "total_trade_count": trade_counts["total_trade_count"] or 0,
            "open_trade_count": trade_counts["open_trade_count"] or 0,
            "closed_trade_count": trade_counts["closed_trade_count"] or 0,
            "closed_pnl_by_currency": [dict(row) for row in trade_rows],
            "strategy_performance_attribution_available": False,
            "attribution_note": (
                "Paper trades are not yet linked to strategy candidate IDs. "
                "These totals must not be interpreted as performance of any candidate."
            ),
        },
        "gates": {
            "backtesting_enabled": False,
            "strategy_execution_enabled": False,
            "live_execution_enabled": False,
            "production_deployment_enabled": False,
        },
        "read_only": True,
        "signals_generated": False,
        "orders_created": False,
    }



def _performance_metrics(trades):
    """Calculate descriptive metrics from closed, attributed paper trades only."""
    values = [float(row["realized_pnl"] or 0) for row in trades]
    count = len(values)
    wins = [value for value in values if value > 0]
    losses = [value for value in values if value < 0]
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    equity = 0.0
    peak = 0.0
    max_drawdown = 0.0
    for value in values:
        equity += value
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, peak - equity)
    actual_cost_count = sum(
        1 for row in trades if row["cost_provenance_status"] == "ACTUAL"
    )
    return {
        "closed_trade_count": count,
        "winning_trade_count": len(wins),
        "losing_trade_count": len(losses),
        "breakeven_trade_count": count - len(wins) - len(losses),
        "win_rate": round(len(wins) / count, 6) if count else None,
        "net_expectancy_per_trade": round(sum(values) / count, 6) if count else None,
        "profit_factor": round(gross_profit / gross_loss, 6) if gross_loss else (
            None if not gross_profit else "UNDEFINED_NO_LOSSES"
        ),
        "max_closed_trade_drawdown": round(max_drawdown, 6),
        "net_realized_pnl": round(sum(values), 6),
        "actual_cost_trade_count": actual_cost_count,
        "actual_cost_coverage": round(actual_cost_count / count, 6) if count else 0,
        "metrics_note": (
            "Descriptive closed-paper-trade metrics only; drawdown is trade-close "
            "sequence drawdown, not intratrade or mark-to-market drawdown."
        ),
    }


@router.get("/{candidate_id}/market-data-readiness")
def candidate_market_data_readiness(candidate_id: str, user=Depends(current_user)):
    """Inspect candidate market-data coverage without asserting source trust or backtest readiness."""
    require_admin(user)
    with get_connection() as connection:
        candidate_row = connection.execute(
            "SELECT candidate_id, name, instruments_json, timeframes_json "
            "FROM brain_strategy_candidates WHERE candidate_id = ?",
            (candidate_id,),
        ).fetchone()
        if candidate_row is None:
            raise HTTPException(status_code=404, detail="Strategy candidate not found.")
        candidate = _candidate_dict(candidate_row)
        segments = []
        for symbol in candidate["instruments"]:
            for timeframe in candidate["timeframes"]:
                try:
                    coverage = inspect_market_observation_coverage(
                        connection, symbol, timeframe
                    )
                except ValueError as exc:
                    segments.append({
                        "symbol": symbol,
                        "timeframe": timeframe,
                        "status": "UNSUPPORTED_OR_INVALID",
                        "reason": str(exc),
                        "backtest_input_ready": False,
                        "walk_forward_ready": False,
                    })
                    continue

                try:
                    freshness = inspect_market_observation_quality(
                        connection, coverage["symbol"], timeframe
                    )
                    freshness_supported = True
                except ValueError as exc:
                    freshness = {
                        "status": "NOT_ASSESSED",
                        "stale": True,
                        "future_data": False,
                        "reason": str(exc),
                        "checked_at": datetime.now(timezone.utc).isoformat(),
                    }
                    freshness_supported = False

                checkpoint_row = connection.execute(
                    """
                    SELECT status, earliest_observed_at, latest_observed_at,
                           batches_completed, last_error
                    FROM market_backfill_checkpoints
                    WHERE symbol = ? AND timeframe = ?
                    """,
                    (coverage["symbol"], timeframe),
                ).fetchone()
                provenance_rows = connection.execute(
                    """
                    SELECT provenance_status, COUNT(*) AS count
                    FROM market_observations
                    WHERE symbol = ? AND timeframe = ?
                    GROUP BY provenance_status
                    """,
                    (coverage["symbol"], timeframe),
                ).fetchall()
                provenance_counts = {
                    row["provenance_status"]: row["count"]
                    for row in provenance_rows
                }
                source_reports = coverage["sources"]
                has_observations = bool(source_reports)
                all_sources_measurable = bool(source_reports) and all(
                    item["coverage_status"] == "MEASURABLE"
                    for item in source_reports
                )
                no_missing_candles = all(
                    item["missing_candle_count"] == 0
                    for item in source_reports
                    if item["coverage_status"] == "MEASURABLE"
                ) and all_sources_measurable
                provenance_verified = bool(source_reports) and all(
                    item["provenance_verified"] is True
                    for item in source_reports
                )
                session_calendar_applied = coverage["session_calendar_applied"] is True
                reasons = []
                if not has_observations:
                    reasons.append("NO_MARKET_OBSERVATIONS")
                if not all_sources_measurable:
                    reasons.append("INSUFFICIENT_OR_UNMEASURABLE_COVERAGE")
                if has_observations and not no_missing_candles:
                    reasons.append("MISSING_CANDLES_OR_COVERAGE_GAPS")
                if not provenance_verified:
                    reasons.append("SOURCE_PROVENANCE_UNVERIFIED")
                if not session_calendar_applied:
                    reasons.append("INSTRUMENT_SESSION_CALENDAR_NOT_APPLIED")
                if not freshness_supported:
                    reasons.append("FRESHNESS_NOT_ASSESSED_FOR_PROVIDER")
                elif freshness.get("future_data") is True:
                    reasons.append("FUTURE_DATED_OBSERVATIONS")
                elif freshness.get("stale") is True:
                    reasons.append("STALE_MARKET_OBSERVATIONS")
                checkpoint = dict(checkpoint_row) if checkpoint_row else None
                if checkpoint and checkpoint["status"] in ("GAP_REVIEW", "FAILED"):
                    reasons.append("BACKFILL_REQUIRES_REVIEW")
                segments.append({
                    "symbol": coverage["symbol"],
                    "timeframe": timeframe,
                    "status": "BLOCKED" if reasons else "REVIEW_REQUIRED",
                    "source_coverage": source_reports,
                    "provenance_counts": provenance_counts,
                    "provenance_verified": provenance_verified,
                    "session_calendar_applied": session_calendar_applied,
                    "freshness": freshness,
                    "freshness_assessed": freshness_supported,
                    "backfill_checkpoint": checkpoint,
                    "reasons": reasons,
                    "backtest_input_ready": False,
                    "walk_forward_ready": False,
                })

    return {
        "candidate": {
            "candidate_id": candidate["candidate_id"],
            "name": candidate["name"],
            "instruments": candidate["instruments"],
            "timeframes": candidate["timeframes"],
        },
        "market_data_segments": segments,
        "readiness_summary": {
            "segment_count": len(segments),
            "backtest_ready_segment_count": 0,
            "walk_forward_ready_segment_count": 0,
            "source_provenance_verified": False,
            "session_adjusted_coverage_verified": False,
        },
        "policy": {
            "provider_source_identity_must_be_independently_verified": True,
            "symbol_mapping_and_contract_specifications_must_be_verified": True,
            "instrument_session_calendars_required": True,
            "freshness_and_future_timestamp_checks_required": True,
            "stale_or_future_dated_observations_block_research_readiness": True,
            "continuous_time_coverage_is_not_session_adjusted_coverage": True,
            "walk_forward_and_out_of_sample_splits_must_be_time_ordered": True,
            "future_observations_and_lookahead_must_be_excluded": True,
            "corporate_actions_and_roll_adjustments_required_where_applicable": True,
            "readiness_endpoint_never_authorizes_backtests_or_execution": True,
        },
        "read_only": True,
        "backtests_run": False,
        "signals_generated": False,
        "orders_created": False,
        "strategy_promoted": False,
    }


@router.get("/{candidate_id}/validation-plan")
def candidate_out_of_sample_validation_plan(candidate_id: str, user=Depends(current_user)):
    """Return a fail-closed chronological validation design; never run a backtest."""
    require_admin(user)
    readiness = candidate_market_data_readiness(candidate_id, user)
    segments = readiness["market_data_segments"]
    blockers = sorted({
        reason
        for segment in segments
        for reason in segment.get("reasons", [])
    })
    if not segments or any(
        not segment.get("backtest_input_ready", False)
        for segment in segments
    ):
        blockers.append("MARKET_DATA_NOT_READY")
    blockers = sorted(set(blockers))
    return {
        "candidate": readiness["candidate"],
        "validation_status": "BLOCKED" if blockers else "PLAN_ONLY",
        "blockers": blockers,
        "temporal_design": {
            "split_order": ["TRAIN", "VALIDATION", "FINAL_HOLDOUT"],
            "split_method": "STRICT_CHRONOLOGICAL",
            "shuffle_allowed": False,
            "exact_boundaries": None,
            "boundary_status": "NOT_COMPUTED",
            "boundary_note": (
                "Exact time boundaries require independently verified, "
                "session-adjusted observations and a reviewed coverage window."
            ),
            "purge_embargo": {
                "required": True,
                "duration": None,
                "duration_basis": "MAXIMUM_STRATEGY_HOLDING_PERIOD_AND_FEATURE_LOOKBACK",
                "status": "NOT_CONFIGURED",
            },
        },
        "leakage_controls": {
            "future_observations_excluded": True,
            "features_fit_on_training_partition_only": True,
            "validation_partition_used_for_model_or_parameter_selection_only": True,
            "final_holdout_used_once_after_freezing_the_candidate": True,
            "overlapping_trade_labels_purged_or_embargoed": True,
            "random_shuffling_or_random_cross_validation_allowed": False,
        },
        "evidence_requirements": {
            "verified_provider_and_symbol_contract": True,
            "session_adjusted_candle_continuity": True,
            "deterministic_time_ordered_replay": True,
            "transaction_costs_included_and_provenanced": True,
            "minimum_closed_trades_per_currency_and_symbol": 30,
            "minimum_actual_cost_coverage": 0.95,
            "independent_review_before_any_promotion": True,
        },
        "gates": {
            "backtest_execution_authorized": False,
            "walk_forward_execution_authorized": False,
            "strategy_promotion_authorized": False,
            "signals_generated": False,
            "orders_created": False,
            "live_execution_enabled": False,
        },
        "read_only": True,
        "backtests_run": False,
    }


@router.get("/{candidate_id}/performance")
def candidate_paper_performance(candidate_id: str, user=Depends(current_user)):
    """Read-only paper-trade attribution and evidence gates; never promotes a candidate."""
    require_admin(user)
    with get_connection() as connection:
        candidate = connection.execute(
            "SELECT candidate_id, name, status FROM brain_strategy_candidates WHERE candidate_id = ?",
            (candidate_id,),
        ).fetchone()
        if candidate is None:
            raise HTTPException(status_code=404, detail="Strategy candidate not found.")
        rows = connection.execute(
            """
            SELECT
                COALESCE(pa.settlement_currency, 'UNKNOWN') AS currency,
                t.symbol,
                t.trade_id,
                t.status,
                t.closed_at,
                t.realized_pnl,
                t.gross_realized_pnl,
                t.spread_cost,
                t.commission_cost,
                t.swap_cost,
                t.other_costs,
                t.cost_provenance_status,
                t.copied_from_trade_id
            FROM trades AS t
            JOIN paper_accounts AS pa ON pa.account_id = t.account_id
            WHERE t.strategy_candidate_id = ?
            ORDER BY t.closed_at, t.trade_id
            """,
            (candidate_id,),
        ).fetchall()
        unlinked = connection.execute(
            """
            SELECT COUNT(*) AS count
            FROM trades
            WHERE strategy_candidate_id IS NULL
              AND status = 'CLOSED'
            """
        ).fetchone()

    closed_by_segment = {}
    open_trade_count = 0
    for row in rows:
        if row["status"] != "CLOSED":
            open_trade_count += 1
            continue
        key = (row["currency"], row["symbol"])
        closed_by_segment.setdefault(key, []).append(row)

    reports = []
    minimum_closed_trades = 30
    minimum_actual_cost_coverage = 0.95
    for (currency, symbol), trades in sorted(closed_by_segment.items()):
        metrics = _performance_metrics(trades)
        sample_gate = metrics["closed_trade_count"] >= minimum_closed_trades
        cost_gate = metrics["actual_cost_coverage"] >= minimum_actual_cost_coverage
        reports.append({
            "currency": currency,
            "symbol": symbol,
            **metrics,
            "evidence_gates": {
                "minimum_closed_trades": minimum_closed_trades,
                "minimum_sample_met": sample_gate,
                "minimum_actual_cost_coverage": minimum_actual_cost_coverage,
                "actual_cost_coverage_met": cost_gate,
                "descriptive_evidence_ready": sample_gate and cost_gate,
                "promotion_or_execution_authorized": False,
            },
        })

    return {
        "candidate": dict(candidate),
        "paper_performance_by_currency_and_symbol": reports,
        "open_attributed_trade_count": open_trade_count,
        "closed_unattributed_trade_count": unlinked["count"],
        "performance_is_complete": False,
        "evaluation_policy": {
            "minimum_closed_trades_per_currency_and_symbol": minimum_closed_trades,
            "minimum_actual_cost_coverage": minimum_actual_cost_coverage,
            "sample_gates_are_not_proof_of_edge": True,
            "out_of_sample_validation_required_before_any_staging_decision": True,
            "market_data_provenance_and_candle_continuity_require_separate_validation": True,
            "walk_forward_or_replay_validation_required": True,
            "risk_adjusted_metrics_withheld_until_valid_equity_series_exists": True,
        },
        "limitations": [
            "Only paper trades explicitly linked to this candidate are included.",
            "Historical trades without a candidate ID remain unattributed.",
            "Results are segmented by settlement currency and instrument; segments must not be combined.",
            "Only recorded net realized P&L is used; unknown or estimated cost provenance fails the cost-coverage gate.",
            "Drawdown uses closed-trade sequence only and excludes intratrade exposure and mark-to-market movement.",
            "Sample and cost gates do not establish statistical significance or future/live performance.",
            "No out-of-sample, walk-forward, replay, or market-data provenance validation is performed by this endpoint.",
        ],
        "read_only": True,
        "signals_generated": False,
        "orders_created": False,
        "strategy_promoted": False,
    }


@router.get("/{candidate_id}")
def get_candidate(candidate_id: str, user=Depends(current_user)):
    require_admin(user)
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM brain_strategy_candidates WHERE candidate_id = ?",
            (candidate_id,),
        ).fetchone()
        decisions = connection.execute(
            """
            SELECT decision_id, decision, rationale, decided_by, created_at
            FROM brain_strategy_candidate_decisions
            WHERE candidate_id = ?
            ORDER BY created_at, decision_id
            """,
            (candidate_id,),
        ).fetchall()
    if row is None:
        raise HTTPException(status_code=404, detail="Strategy candidate not found.")
    return {**_candidate_dict(row), "decisions": [dict(item) for item in decisions]}


@router.post("/{candidate_id}/decisions", status_code=201)
def decide_candidate(candidate_id: str, request: CandidateDecisionRequest, user=Depends(current_user)):
    require_admin(user)
    now = datetime.now(timezone.utc).isoformat()
    status_by_decision = {
        "REQUEST_MORE_RESEARCH": "RESEARCH",
        "REJECT": "REJECTED",
        "APPROVE_FOR_STAGING": "APPROVED_FOR_STAGING",
    }
    new_status = status_by_decision[request.decision]

    with get_connection() as connection:
        # Serialize competing administrator decisions before reading status.
        # Without this, two requests can both observe RESEARCH and append
        # conflicting decisions before either status update commits.
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT status FROM brain_strategy_candidates WHERE candidate_id = ?",
            (candidate_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Strategy candidate not found.")
        if row["status"] in ("REJECTED", "APPROVED_FOR_STAGING"):
            raise HTTPException(status_code=409, detail="This candidate has a final research decision.")
        if request.decision == "APPROVE_FOR_STAGING" and row["status"] != "RESEARCH":
            raise HTTPException(status_code=409, detail="Candidate is not eligible for staging review.")

        decision_id = "decision_" + uuid.uuid4().hex
        connection.execute(
            """
            INSERT INTO brain_strategy_candidate_decisions (
                decision_id, candidate_id, decision, rationale, decided_by, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (decision_id, candidate_id, request.decision, request.rationale.strip(),
             user["user_id"], now),
        )
        connection.execute(
            "UPDATE brain_strategy_candidates SET status = ?, updated_at = ? WHERE candidate_id = ?",
            (new_status, now, candidate_id),
        )
        connection.execute(
            """
            INSERT INTO brain_strategy_lab_audit (
                event_id, candidate_id, actor_user_id, event_type, details_json, created_at
            ) VALUES (?, ?, ?, 'CANDIDATE_DECISION', ?, ?)
            """,
            (uuid.uuid4().hex, candidate_id, user["user_id"],
             json.dumps({"decision": request.decision, "status": new_status}), now),
        )
    return {
        "candidate_id": candidate_id,
        "decision_id": decision_id,
        "decision": request.decision,
        "status": new_status,
        "production_deployed": False,
        "paper_execution_triggered": False,
    }
