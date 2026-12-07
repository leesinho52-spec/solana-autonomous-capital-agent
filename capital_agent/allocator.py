"""Deterministic scoring and auditable rebalance planner for Solana capital allocation."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any

from .policy import (
    USDC_RESERVE_KEY,
    AllocationCandidate,
    PortfolioState,
    RebalanceAction,
    RiskPolicy,
    check_circuit_breaker,
    enforce_allocation_limits,
    estimate_net_spread_bps,
)
from .solana_rpc import RpcSnapshot


class PlanDecision:
    HOLD = "HOLD"
    REBALANCE = "REBALANCE"
    CIRCUIT_BREAKER_HALT = "CIRCUIT_BREAKER_HALT"


@dataclass(frozen=True)
class ExecutionPlan:
    """Auditable output produced by a single deterministic allocation cycle."""

    decision: str
    reason_codes: list[str]
    summary: str
    wallet_pubkey: str
    total_nav_usdc: float
    drawdown_pct: float
    current_weighted_apy_bps: float
    target_weighted_apy_bps: float
    net_spread_bps: float
    target_weights: dict[str, float]
    venue_scores: dict[str, float]
    actions: list[RebalanceAction]
    rpc_snapshot: RpcSnapshot
    policy: RiskPolicy
    decision_hash: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "reason_codes": list(self.reason_codes),
            "summary": self.summary,
            "wallet_pubkey": self.wallet_pubkey,
            "total_nav_usdc": round(self.total_nav_usdc, 2),
            "drawdown_pct": round(self.drawdown_pct, 6),
            "current_weighted_apy_bps": round(self.current_weighted_apy_bps, 2),
            "target_weighted_apy_bps": round(self.target_weighted_apy_bps, 2),
            "net_spread_bps": round(self.net_spread_bps, 2),
            "target_weights": dict(self.target_weights),
            "venue_scores": dict(self.venue_scores),
            "actions": [a.to_dict() for a in self.actions],
            "rpc_snapshot": self.rpc_snapshot.to_dict(),
            "policy": self.policy.to_dict(),
            "decision_hash": self.decision_hash,
        }


def risk_adjusted_score(candidate: AllocationCandidate, policy: RiskPolicy) -> float:
    """Compute a deterministic risk-adjusted yield score for a candidate venue.

    Candidates that fail audit verification or exceed max slippage get score 0.0.
    """
    candidate.validate()
    if not candidate.audit_verified:
        return 0.0
    if candidate.estimated_slippage_bps > policy.max_slippage_bps:
        return 0.0
    net_yield_bps = candidate.gross_apy_bps - candidate.estimated_slippage_bps
    if net_yield_bps <= 0:
        return 0.0
    risk_divisor = 1.0 + 0.15 * candidate.risk_score
    liquidity_factor = min(1.0, candidate.liquidity_depth_usdc / 500_000.0)
    return round((net_yield_bps / risk_divisor) * liquidity_factor, 4)


def _compute_weighted_apy_bps(
    weights: dict[str, float],
    candidate_map: dict[str, AllocationCandidate],
) -> float:
    total = 0.0
    for venue_id, w in weights.items():
        if venue_id == USDC_RESERVE_KEY or w <= 0.0:
            continue
        cand = candidate_map.get(venue_id)
        if cand is not None:
            total += w * cand.gross_apy_bps
    return round(total, 2)


def _current_weights(portfolio: PortfolioState) -> dict[str, float]:
    nav = portfolio.total_nav_usdc
    if nav <= 0.0:
        return {USDC_RESERVE_KEY: 1.0}
    weights: dict[str, float] = {USDC_RESERVE_KEY: portfolio.liquid_usdc_reserve / nav}
    for venue_id, amount in portfolio.positions.items():
        if amount > 0.0:
            weights[venue_id] = amount / nav
    return weights


def _is_portfolio_compliant(
    current_weights: dict[str, float],
    policy: RiskPolicy,
) -> bool:
    reserve_share = current_weights.get(USDC_RESERVE_KEY, 0.0)
    if reserve_share + 1e-6 < policy.min_usdc_reserve_share:
        return False
    for venue_id, w in current_weights.items():
        if venue_id == USDC_RESERVE_KEY:
            continue
        if w - 1e-6 > policy.max_single_venue_share:
            return False
    return True


def _compute_decision_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _finalize_plan(
    *,
    decision: str,
    reason_codes: list[str],
    summary: str,
    portfolio: PortfolioState,
    current_apy_bps: float,
    target_apy_bps: float,
    net_spread_bps_val: float,
    target_weights: dict[str, float],
    venue_scores: dict[str, float],
    actions: list[RebalanceAction],
    rpc_snapshot: RpcSnapshot,
    policy: RiskPolicy,
) -> ExecutionPlan:
    hash_input = {
        "decision": decision,
        "reason_codes": reason_codes,
        "wallet_pubkey": portfolio.wallet_pubkey,
        "total_nav_usdc": round(portfolio.total_nav_usdc, 2),
        "drawdown_pct": round(portfolio.drawdown_pct, 6),
        "target_weights": target_weights,
        "venue_scores": venue_scores,
        "actions": [asdict(a) for a in actions],
        "policy": policy.to_dict(),
    }
    return ExecutionPlan(
        decision=decision,
        reason_codes=reason_codes,
        summary=summary,
        wallet_pubkey=portfolio.wallet_pubkey,
        total_nav_usdc=round(portfolio.total_nav_usdc, 2),
        drawdown_pct=round(portfolio.drawdown_pct, 6),
        current_weighted_apy_bps=round(current_apy_bps, 2),
        target_weighted_apy_bps=round(target_apy_bps, 2),
        net_spread_bps=round(net_spread_bps_val, 2),
        target_weights=target_weights,
        venue_scores=venue_scores,
        actions=actions,
        rpc_snapshot=rpc_snapshot,
        policy=policy,
        decision_hash=_compute_decision_hash(hash_input),
    )


def build_execution_plan(
    portfolio: PortfolioState,
    candidates: list[AllocationCandidate],
    policy: RiskPolicy,
    rpc_snapshot: RpcSnapshot,
) -> ExecutionPlan:
    """Build a deterministic, auditable capital allocation plan under RiskPolicy."""
    policy.validate()
    portfolio.validate()

    candidate_map: dict[str, AllocationCandidate] = {}
    for cand in candidates:
        cand.validate()
        if cand.venue_id in candidate_map:
            raise ValueError(f"Duplicate venue_id: {cand.venue_id}")
        candidate_map[cand.venue_id] = cand

    venue_scores: dict[str, float] = {
        vid: risk_adjusted_score(cand, policy)
        for vid, cand in sorted(candidate_map.items())
    }
    cur_weights = _current_weights(portfolio)
    cur_apy_bps = _compute_weighted_apy_bps(cur_weights, candidate_map)

    # 1. Drawdown circuit breaker takes top priority: unwind deployed funds to USDC reserve.
    breaker_hit, breaker_msg = check_circuit_breaker(portfolio, policy)
    if breaker_hit:
        halt_weights: dict[str, float] = {USDC_RESERVE_KEY: 1.0}
        for vid in sorted(candidate_map.keys()):
            halt_weights[vid] = 0.0
        unwind_actions: list[RebalanceAction] = []
        for vid in sorted(portfolio.positions.keys()):
            amount = round(portfolio.positions[vid], 2)
            if amount >= policy.min_trade_usdc:
                slippage = candidate_map[vid].estimated_slippage_bps if vid in candidate_map else 0
                unwind_actions.append(
                    RebalanceAction(
                        action_type="WITHDRAW",
                        venue_id=vid,
                        amount_usdc=amount,
                        estimated_slippage_bps=slippage,
                        estimated_fee_usdc=policy.tx_fee_usdc,
                        rationale="Circuit breaker unwind to liquid USDC reserve.",
                    )
                )
        return _finalize_plan(
            decision=PlanDecision.CIRCUIT_BREAKER_HALT,
            reason_codes=["MAX_DRAWDOWN_BREAKER"],
            summary=f"CIRCUIT_BREAKER_HALT: {breaker_msg}. Unwinding to 100% USDC reserve.",
            portfolio=portfolio,
            current_apy_bps=cur_apy_bps,
            target_apy_bps=0.0,
            net_spread_bps_val=0.0,
            target_weights=halt_weights,
            venue_scores=venue_scores,
            actions=unwind_actions,
            rpc_snapshot=rpc_snapshot,
            policy=policy,
        )

    # 2. Enforce caps & reserve floor on risk-adjusted scores.
    target_weights = enforce_allocation_limits(venue_scores, policy)
    target_apy_bps = _compute_weighted_apy_bps(target_weights, candidate_map)

    # 3. Compute candidate withdraw/deposit actions over NAV.
    all_venues = sorted(set(portfolio.positions.keys()) | set(candidate_map.keys()))
    withdraws: list[RebalanceAction] = []
    deposits: list[RebalanceAction] = []
    slippage_breach_venues: list[str] = []

    for vid in all_venues:
        current_amt = portfolio.positions.get(vid, 0.0)
        target_amt = portfolio.total_nav_usdc * target_weights.get(vid, 0.0)
        delta = round(target_amt - current_amt, 2)
        if abs(delta) < policy.min_trade_usdc:
            continue
        slippage_bps = candidate_map[vid].estimated_slippage_bps if vid in candidate_map else 0
        if slippage_bps > policy.max_slippage_bps:
            slippage_breach_venues.append(vid)
        if delta < 0.0:
            withdraws.append(
                RebalanceAction(
                    action_type="WITHDRAW",
                    venue_id=vid,
                    amount_usdc=round(-delta, 2),
                    estimated_slippage_bps=slippage_bps,
                    estimated_fee_usdc=policy.tx_fee_usdc,
                    rationale=f"Trim {vid} to target weight {target_weights.get(vid, 0.0) * 100:.1f}%.",
                )
            )
        else:
            deposits.append(
                RebalanceAction(
                    action_type="DEPOSIT",
                    venue_id=vid,
                    amount_usdc=round(delta, 2),
                    estimated_slippage_bps=slippage_bps,
                    estimated_fee_usdc=policy.tx_fee_usdc,
                    rationale=f"Allocate {vid} to target weight {target_weights.get(vid, 0.0) * 100:.1f}%.",
                )
            )

    planned_actions = withdraws + deposits

    # 4. Abort if no eligible venues pass slippage or if any planned trade leg exceeds slippage limit.
    any_candidate_over_slippage_only = (
        bool(candidate_map)
        and all(c.estimated_slippage_bps > policy.max_slippage_bps for c in candidate_map.values())
    )
    if slippage_breach_venues or (any_candidate_over_slippage_only and not planned_actions):
        return _finalize_plan(
            decision=PlanDecision.HOLD,
            reason_codes=["ABORT_SLIPPAGE_LIMIT_EXCEEDED"],
            summary=(
                "HOLD: Rebalance aborted because estimated slippage exceeds "
                f"{policy.max_slippage_bps} bps guardrail."
            ),
            portfolio=portfolio,
            current_apy_bps=cur_apy_bps,
            target_apy_bps=cur_apy_bps,
            net_spread_bps_val=0.0,
            target_weights=cur_weights,
            venue_scores=venue_scores,
            actions=[],
            rpc_snapshot=rpc_snapshot,
            policy=policy,
        )

    if not planned_actions:
        return _finalize_plan(
            decision=PlanDecision.HOLD,
            reason_codes=["ALREADY_ALIGNED"],
            summary="HOLD: Current positions already match target weights within dust threshold.",
            portfolio=portfolio,
            current_apy_bps=cur_apy_bps,
            target_apy_bps=cur_apy_bps,
            net_spread_bps_val=0.0,
            target_weights=cur_weights,
            venue_scores=venue_scores,
            actions=[],
            rpc_snapshot=rpc_snapshot,
            policy=policy,
        )

    # 5. Evaluate net APY spread vs churn threshold (bypassed when fixing risk non-compliance).
    turnover_usdc = sum(a.amount_usdc for a in planned_actions) / 2.0
    if turnover_usdc <= 0.0:
        turnover_usdc = sum(a.amount_usdc for a in planned_actions)
    weighted_slippage = sum(
        a.amount_usdc * a.estimated_slippage_bps for a in planned_actions
    ) / max(1.0, sum(a.amount_usdc for a in planned_actions))

    net_spread = estimate_net_spread_bps(
        current_weighted_apy_bps=cur_apy_bps,
        target_weighted_apy_bps=target_apy_bps,
        turnover_usdc=turnover_usdc,
        total_nav_usdc=portfolio.total_nav_usdc,
        weighted_slippage_bps=weighted_slippage,
        action_count=len(planned_actions),
        policy=policy,
    )

    compliant = _is_portfolio_compliant(cur_weights, policy)
    if compliant and net_spread < policy.min_net_spread_bps:
        return _finalize_plan(
            decision=PlanDecision.HOLD,
            reason_codes=["BELOW_MIN_NET_SPREAD"],
            summary=(
                f"HOLD: Net spread {net_spread:.1f} bps is below minimum "
                f"{policy.min_net_spread_bps} bps anti-churn threshold."
            ),
            portfolio=portfolio,
            current_apy_bps=cur_apy_bps,
            target_apy_bps=cur_apy_bps,
            net_spread_bps_val=net_spread,
            target_weights=cur_weights,
            venue_scores=venue_scores,
            actions=[],
            rpc_snapshot=rpc_snapshot,
            policy=policy,
        )

    reasons = ["POSITIVE_NET_SPREAD"] if compliant else ["RISK_COMPLIANCE_REBALANCE"]
    return _finalize_plan(
        decision=PlanDecision.REBALANCE,
        reason_codes=reasons,
        summary=(
            f"REBALANCE: Executing {len(planned_actions)} actions "
            f"(net spread {net_spread:.1f} bps, reserve {target_weights[USDC_RESERVE_KEY] * 100:.1f}%)."
        ),
        portfolio=portfolio,
        current_apy_bps=cur_apy_bps,
        target_apy_bps=target_apy_bps,
        net_spread_bps_val=net_spread,
        target_weights=target_weights,
        venue_scores=venue_scores,
        actions=planned_actions,
        rpc_snapshot=rpc_snapshot,
        policy=policy,
    )
