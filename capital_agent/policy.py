"""Deterministic risk policy primitives for Solana capital allocation."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


USDC_RESERVE_KEY = "USDC_RESERVE"


@dataclass(frozen=True)
class RiskPolicy:
    """Hard risk guardrails enforced before any capital rebalance."""

    max_single_venue_share: float = 0.40
    min_usdc_reserve_share: float = 0.20
    max_slippage_bps: int = 50
    max_drawdown_pct: float = 0.08
    min_net_spread_bps: int = 75
    rebalance_horizon_days: int = 30
    tx_fee_usdc: float = 0.05
    min_trade_usdc: float = 100.0

    def validate(self) -> None:
        if not (0.0 < self.max_single_venue_share <= 1.0):
            raise ValueError("max_single_venue_share must be in (0.0, 1.0].")
        if not (0.0 <= self.min_usdc_reserve_share < 1.0):
            raise ValueError("min_usdc_reserve_share must be in [0.0, 1.0).")
        if self.max_slippage_bps < 0:
            raise ValueError("max_slippage_bps must be non-negative.")
        if not (0.0 < self.max_drawdown_pct <= 1.0):
            raise ValueError("max_drawdown_pct must be in (0.0, 1.0].")
        if self.min_net_spread_bps < 0:
            raise ValueError("min_net_spread_bps must be non-negative.")
        if self.rebalance_horizon_days <= 0:
            raise ValueError("rebalance_horizon_days must be positive.")
        if self.tx_fee_usdc < 0.0:
            raise ValueError("tx_fee_usdc must be non-negative.")
        if self.min_trade_usdc < 0.0:
            raise ValueError("min_trade_usdc must be non-negative.")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AllocationCandidate:
    """Candidate Solana yield venue evaluated by the allocator."""

    venue_id: str
    protocol: str
    asset: str
    gross_apy_bps: int
    risk_score: float
    liquidity_depth_usdc: float
    estimated_slippage_bps: int
    audit_verified: bool = True

    def validate(self) -> None:
        if not self.venue_id or self.venue_id == USDC_RESERVE_KEY:
            raise ValueError("venue_id must be non-empty and cannot equal USDC_RESERVE.")
        if self.gross_apy_bps < 0:
            raise ValueError(f"gross_apy_bps cannot be negative for {self.venue_id}.")
        if self.risk_score < 0.0:
            raise ValueError(f"risk_score cannot be negative for {self.venue_id}.")
        if self.liquidity_depth_usdc < 0.0:
            raise ValueError(f"liquidity_depth_usdc cannot be negative for {self.venue_id}.")
        if self.estimated_slippage_bps < 0:
            raise ValueError(f"estimated_slippage_bps cannot be negative for {self.venue_id}.")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PortfolioState:
    """Point-in-time snapshot of wallet NAV, liquid reserve, and venue positions."""

    wallet_pubkey: str
    total_nav_usdc: float
    peak_nav_usdc: float
    liquid_usdc_reserve: float
    positions: dict[str, float] = field(default_factory=dict)

    @property
    def drawdown_pct(self) -> float:
        return compute_drawdown_pct(self.total_nav_usdc, self.peak_nav_usdc)

    def validate(self) -> None:
        if not self.wallet_pubkey:
            raise ValueError("wallet_pubkey cannot be empty.")
        if self.total_nav_usdc < 0.0:
            raise ValueError("total_nav_usdc cannot be negative.")
        if self.peak_nav_usdc < 0.0:
            raise ValueError("peak_nav_usdc cannot be negative.")
        if self.liquid_usdc_reserve < 0.0:
            raise ValueError("liquid_usdc_reserve cannot be negative.")
        for venue_id, amount in self.positions.items():
            if amount < 0.0:
                raise ValueError(f"Position for {venue_id} cannot be negative.")
        summed = self.liquid_usdc_reserve + sum(self.positions.values())
        if abs(summed - self.total_nav_usdc) > 1e-2:
            raise ValueError(
                f"Portfolio NAV mismatch: reserve + positions = {summed:.4f}, "
                f"total_nav_usdc = {self.total_nav_usdc:.4f}"
            )

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["drawdown_pct"] = round(self.drawdown_pct, 6)
        return data


@dataclass(frozen=True)
class RebalanceAction:
    """Single deterministic deposit or withdraw instruction in an execution plan."""

    action_type: str
    venue_id: str
    amount_usdc: float
    estimated_slippage_bps: int
    estimated_fee_usdc: float
    rationale: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_drawdown_pct(total_nav_usdc: float, peak_nav_usdc: float) -> float:
    """Compute fractional drawdown from peak NAV in [0.0, 1.0]."""
    if peak_nav_usdc <= 0.0:
        return 0.0
    if total_nav_usdc >= peak_nav_usdc:
        return 0.0
    return (peak_nav_usdc - total_nav_usdc) / peak_nav_usdc


def check_circuit_breaker(portfolio: PortfolioState, policy: RiskPolicy) -> tuple[bool, str]:
    """Return (triggered, reason) when portfolio drawdown hits policy limit."""
    dd = portfolio.drawdown_pct
    if dd >= policy.max_drawdown_pct:
        return (
            True,
            f"Drawdown {dd * 100:.2f}% reached limit {policy.max_drawdown_pct * 100:.2f}%",
        )
    return (False, "")


def enforce_allocation_limits(
    raw_venue_weights: dict[str, float],
    policy: RiskPolicy,
) -> dict[str, float]:
    """Normalize venue weights under max single-venue cap and min USDC reserve floor.

    Any leftover capacity after capping individual venues is parked in USDC_RESERVE.
    """
    policy.validate()
    max_deployable = 1.0 - policy.min_usdc_reserve_share

    clean_raw: dict[str, float] = {
        k: max(0.0, float(v)) for k, v in raw_venue_weights.items() if k != USDC_RESERVE_KEY
    }
    total_raw = sum(clean_raw.values())

    capped: dict[str, float] = {k: 0.0 for k in clean_raw}
    if total_raw > 0.0 and max_deployable > 0.0:
        # Iterative water-filling so excess from capped venues can flow to uncapped ones
        # without ever breaching max_single_venue_share or max_deployable.
        remaining_budget = max_deployable
        active = {k: w for k, w in clean_raw.items() if w > 0.0}
        while active and remaining_budget > 1e-9:
            active_sum = sum(active.values())
            if active_sum <= 0.0:
                break
            newly_capped: list[str] = []
            for venue_id, w in active.items():
                proposed = remaining_budget * (w / active_sum)
                if capped[venue_id] + proposed >= policy.max_single_venue_share - 1e-12:
                    newly_capped.append(venue_id)
            if not newly_capped:
                for venue_id, w in active.items():
                    capped[venue_id] += remaining_budget * (w / active_sum)
                remaining_budget = 0.0
                break
            for venue_id in newly_capped:
                delta = max(0.0, policy.max_single_venue_share - capped[venue_id])
                capped[venue_id] = policy.max_single_venue_share
                remaining_budget = max(0.0, remaining_budget - delta)
                del active[venue_id]

    deployed = sum(capped.values())
    reserve_share = max(policy.min_usdc_reserve_share, 1.0 - deployed)

    result: dict[str, float] = {USDC_RESERVE_KEY: round(reserve_share, 8)}
    for venue_id in sorted(capped.keys()):
        result[venue_id] = round(capped[venue_id], 8)

    # Fix floating-point rounding drift onto USDC_RESERVE so sum == 1.0 exactly
    drift = 1.0 - sum(result.values())
    result[USDC_RESERVE_KEY] = round(result[USDC_RESERVE_KEY] + drift, 8)
    return result


def estimate_net_spread_bps(
    current_weighted_apy_bps: float,
    target_weighted_apy_bps: float,
    turnover_usdc: float,
    total_nav_usdc: float,
    weighted_slippage_bps: float,
    action_count: int,
    policy: RiskPolicy,
) -> float:
    """Estimate annualized net APY spread in bps after amortized slippage and tx fees."""
    if total_nav_usdc <= 0.0 or turnover_usdc <= 0.0:
        return 0.0
    gross_gain_bps = target_weighted_apy_bps - current_weighted_apy_bps
    annualization = 365.0 / float(policy.rebalance_horizon_days)
    turnover_ratio = turnover_usdc / total_nav_usdc
    slippage_drag_bps = weighted_slippage_bps * turnover_ratio * annualization
    fee_usdc = action_count * policy.tx_fee_usdc
    fee_drag_bps = (fee_usdc / total_nav_usdc) * 10_000.0 * annualization
    return round(gross_gain_bps - slippage_drag_bps - fee_drag_bps, 2)
