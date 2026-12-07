"""Unit tests for Autonomous Capital Agent on Solana."""

from __future__ import annotations

import json
import sys
import urllib.error
from pathlib import Path

import pytest

# Ensure package root is importable when pytest runs from arbitrary working directories.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from capital_agent.allocator import PlanDecision, build_execution_plan, risk_adjusted_score
from capital_agent.cli import build_demo_scenario, run_cli
from capital_agent.policy import (
    USDC_RESERVE_KEY,
    AllocationCandidate,
    PortfolioState,
    RiskPolicy,
    enforce_allocation_limits,
)
from capital_agent.solana_rpc import SolanaRpcClient, default_offline_snapshot


def _make_candidates() -> list[AllocationCandidate]:
    return [
        AllocationCandidate(
            venue_id="kamino-usdc",
            protocol="Kamino",
            asset="USDC",
            gross_apy_bps=1100,
            risk_score=2.0,
            liquidity_depth_usdc=10_000_000.0,
            estimated_slippage_bps=10,
            audit_verified=True,
        ),
        AllocationCandidate(
            venue_id="marginfi-usdc",
            protocol="Marginfi",
            asset="USDC",
            gross_apy_bps=900,
            risk_score=2.2,
            liquidity_depth_usdc=8_000_000.0,
            estimated_slippage_bps=12,
            audit_verified=True,
        ),
        AllocationCandidate(
            venue_id="drift-usdc",
            protocol="Drift",
            asset="USDC",
            gross_apy_bps=800,
            risk_score=2.8,
            liquidity_depth_usdc=6_000_000.0,
            estimated_slippage_bps=15,
            audit_verified=True,
        ),
    ]


def test_concentration_cap_enforced_when_one_venue_dominates() -> None:
    policy = RiskPolicy(max_single_venue_share=0.40, min_usdc_reserve_share=0.20)
    weights = enforce_allocation_limits(
        {"venue-a": 1000.0, "venue-b": 10.0, "venue-c": 10.0},
        policy,
    )
    assert weights["venue-a"] <= 0.40 + 1e-9
    assert weights["venue-b"] <= 0.40 + 1e-9
    assert weights["venue-c"] <= 0.40 + 1e-9
    assert pytest.approx(sum(weights.values()), abs=1e-6) == 1.0


def test_liquid_reserve_floor_enforced_and_unallocated_parks_in_usdc() -> None:
    policy = RiskPolicy(max_single_venue_share=0.40, min_usdc_reserve_share=0.20)
    # Only one eligible venue: max 40% deployed, remaining 60% must stay in USDC_RESERVE.
    weights = enforce_allocation_limits({"venue-only": 500.0}, policy)
    assert pytest.approx(weights["venue-only"], abs=1e-6) == 0.40
    assert pytest.approx(weights[USDC_RESERVE_KEY], abs=1e-6) == 0.60
    assert weights[USDC_RESERVE_KEY] >= policy.min_usdc_reserve_share


def test_unverified_and_high_slippage_candidates_score_zero() -> None:
    policy = RiskPolicy(max_slippage_bps=50)
    unaudited = AllocationCandidate(
        venue_id="unaudited-vault",
        protocol="Unknown",
        asset="USDC",
        gross_apy_bps=2500,
        risk_score=1.0,
        liquidity_depth_usdc=5_000_000.0,
        estimated_slippage_bps=5,
        audit_verified=False,
    )
    high_slip = AllocationCandidate(
        venue_id="thin-pool",
        protocol="Thin",
        asset="USDC",
        gross_apy_bps=2000,
        risk_score=1.5,
        liquidity_depth_usdc=1_000_000.0,
        estimated_slippage_bps=75,
        audit_verified=True,
    )
    assert risk_adjusted_score(unaudited, policy) == 0.0
    assert risk_adjusted_score(high_slip, policy) == 0.0


def test_slippage_abort_guardrail_blocks_rebalance() -> None:
    policy = RiskPolicy(max_slippage_bps=40, min_net_spread_bps=50)
    portfolio = PortfolioState(
        wallet_pubkey="Wallet1111111111111111111111111111111111111",
        total_nav_usdc=20_000.0,
        peak_nav_usdc=20_000.0,
        liquid_usdc_reserve=5_000.0,
        positions={"thin-existing": 15_000.0},
    )
    # Existing held venue has exit slippage 95 bps (> 40 bps limit), while other venues are healthy.
    candidates = [
        AllocationCandidate(
            venue_id="thin-existing",
            protocol="Thin",
            asset="USDC",
            gross_apy_bps=400,
            risk_score=3.0,
            liquidity_depth_usdc=200_000.0,
            estimated_slippage_bps=95,
            audit_verified=True,
        ),
        AllocationCandidate(
            venue_id="kamino-usdc",
            protocol="Kamino",
            asset="USDC",
            gross_apy_bps=1200,
            risk_score=2.0,
            liquidity_depth_usdc=10_000_000.0,
            estimated_slippage_bps=10,
            audit_verified=True,
        ),
    ]
    snap = default_offline_snapshot(portfolio.wallet_pubkey)
    plan = build_execution_plan(portfolio, candidates, policy, snap)
    assert plan.decision == PlanDecision.HOLD
    assert "ABORT_SLIPPAGE_LIMIT_EXCEEDED" in plan.reason_codes
    assert plan.actions == []


def test_drawdown_circuit_breaker_triggers_safe_unwind() -> None:
    policy = RiskPolicy(max_drawdown_pct=0.08)
    portfolio = PortfolioState(
        wallet_pubkey="Wallet1111111111111111111111111111111111111",
        total_nav_usdc=45_500.0,
        peak_nav_usdc=50_000.0,  # 9.0% drawdown >= 8.0% limit
        liquid_usdc_reserve=10_500.0,
        positions={"kamino-usdc": 20_000.0, "marginfi-usdc": 15_000.0},
    )
    snap = default_offline_snapshot(portfolio.wallet_pubkey)
    plan = build_execution_plan(portfolio, _make_candidates(), policy, snap)
    assert plan.decision == PlanDecision.CIRCUIT_BREAKER_HALT
    assert "MAX_DRAWDOWN_BREAKER" in plan.reason_codes
    assert plan.target_weights[USDC_RESERVE_KEY] == 1.0
    assert len(plan.actions) == 2
    assert all(a.action_type == "WITHDRAW" for a in plan.actions)
    assert sum(a.amount_usdc for a in plan.actions) == pytest.approx(35_000.0)


def test_minimum_spread_no_churn_hold_rule() -> None:
    # Current portfolio is already risk-compliant and close in APY to target.
    policy = RiskPolicy(
        max_single_venue_share=0.40,
        min_usdc_reserve_share=0.20,
        min_net_spread_bps=150,
    )
    portfolio = PortfolioState(
        wallet_pubkey="Wallet1111111111111111111111111111111111111",
        total_nav_usdc=50_000.0,
        peak_nav_usdc=50_000.0,
        liquid_usdc_reserve=12_500.0,  # 25% reserve (>= 20%)
        positions={
            "kamino-usdc": 15_000.0,   # 30%
            "marginfi-usdc": 12_500.0, # 25%
            "drift-usdc": 10_000.0,    # 20%
        },
    )
    snap = default_offline_snapshot(portfolio.wallet_pubkey)
    plan = build_execution_plan(portfolio, _make_candidates(), policy, snap)
    assert plan.decision == PlanDecision.HOLD
    assert "BELOW_MIN_NET_SPREAD" in plan.reason_codes
    assert plan.actions == []


def test_rebalance_executes_when_net_spread_clears_threshold() -> None:
    portfolio, candidates, policy = build_demo_scenario()
    snap = default_offline_snapshot(portfolio.wallet_pubkey)
    plan = build_execution_plan(portfolio, candidates, policy, snap)
    assert plan.decision == PlanDecision.REBALANCE
    assert "POSITIVE_NET_SPREAD" in plan.reason_codes
    assert len(plan.actions) > 0
    assert plan.target_weights[USDC_RESERVE_KEY] >= policy.min_usdc_reserve_share - 1e-6
    for vid, w in plan.target_weights.items():
        if vid != USDC_RESERVE_KEY:
            assert w <= policy.max_single_venue_share + 1e-6


def test_risk_compliance_rebalance_fixes_concentrated_portfolio() -> None:
    # Even with huge min_net_spread_bps, an over-concentrated wallet must rebalance down to cap.
    policy = RiskPolicy(
        max_single_venue_share=0.40,
        min_usdc_reserve_share=0.20,
        min_net_spread_bps=5_000,
    )
    portfolio = PortfolioState(
        wallet_pubkey="Wallet1111111111111111111111111111111111111",
        total_nav_usdc=50_000.0,
        peak_nav_usdc=50_000.0,
        liquid_usdc_reserve=5_000.0,  # 10% < 20% floor
        positions={"kamino-usdc": 45_000.0},  # 90% > 40% cap
    )
    snap = default_offline_snapshot(portfolio.wallet_pubkey)
    plan = build_execution_plan(portfolio, _make_candidates(), policy, snap)
    assert plan.decision == PlanDecision.REBALANCE
    assert "RISK_COMPLIANCE_REBALANCE" in plan.reason_codes
    assert plan.target_weights["kamino-usdc"] <= 0.40 + 1e-6
    assert plan.target_weights[USDC_RESERVE_KEY] >= 0.20 - 1e-6


def test_deterministic_scoring_and_reproducible_decision_hash() -> None:
    portfolio, candidates, policy = build_demo_scenario()
    snap_a = default_offline_snapshot(portfolio.wallet_pubkey)
    # Different snapshot metadata should not alter deterministic decision hash for identical state.
    snap_b = default_offline_snapshot(portfolio.wallet_pubkey, error="ignored")
    plan_a = build_execution_plan(portfolio, candidates, policy, snap_a)
    plan_b = build_execution_plan(portfolio, list(reversed(candidates)), policy, snap_b)
    assert len(plan_a.decision_hash) == 64
    assert plan_a.decision_hash == plan_b.decision_hash
    assert plan_a.target_weights == plan_b.target_weights


def test_rpc_client_parses_mock_devnet_responses() -> None:
    def mock_transport(url: str, payload: dict, timeout: float) -> dict:
        del url, timeout
        method = payload["method"]
        if method == "getHealth":
            return {"jsonrpc": "2.0", "id": payload["id"], "result": "ok"}
        if method == "getSlot":
            return {"jsonrpc": "2.0", "id": payload["id"], "result": 351234567}
        if method == "getLatestBlockhash":
            return {
                "jsonrpc": "2.0",
                "id": payload["id"],
                "result": {"context": {"slot": 351234567}, "value": {"blockhash": "MockHashXYZ"}},
            }
        if method == "getBalance":
            return {
                "jsonrpc": "2.0",
                "id": payload["id"],
                "result": {"context": {"slot": 351234567}, "value": 1_500_000_000},
            }
        raise AssertionError(f"Unexpected RPC method {method}")

    client = SolanaRpcClient(transport=mock_transport)
    snap = client.fetch_snapshot("Wallet1111111111111111111111111111111111111")
    assert snap.live_rpc is True
    assert snap.cluster == "devnet"
    assert snap.health == "ok"
    assert snap.slot == 351234567
    assert snap.blockhash == "MockHashXYZ"
    assert snap.sol_balance == 1.5
    assert snap.error is None


def test_rpc_client_falls_back_cleanly_on_network_error() -> None:
    def failing_transport(url: str, payload: dict, timeout: float) -> dict:
        del url, payload, timeout
        raise urllib.error.URLError("offline test environment")

    client = SolanaRpcClient(transport=failing_transport)
    snap = client.fetch_snapshot("Wallet1111111111111111111111111111111111111", fallback_on_error=True)
    assert snap.live_rpc is False
    assert snap.cluster == "devnet-offline-fallback"
    assert snap.health == "offline_fallback"
    assert snap.error is not None

    with pytest.raises(urllib.error.URLError):
        client.fetch_snapshot("Wallet1111111111111111111111111111111111111", fallback_on_error=False)


def test_cli_demo_writes_json_and_markdown_outputs(tmp_path: Path) -> None:
    json_out = tmp_path / "audit.json"
    md_out = tmp_path / "report.md"
    exit_code = run_cli(["--demo", "--json-out", str(json_out), "--md-out", str(md_out)])
    assert exit_code == 0
    assert json_out.exists()
    assert md_out.exists()

    parsed = json.loads(json_out.read_text(encoding="utf-8"))
    assert parsed["decision"] == PlanDecision.REBALANCE
    assert len(parsed["decision_hash"]) == 64
    assert parsed["target_weights"][USDC_RESERVE_KEY] >= 0.20

    md_text = md_out.read_text(encoding="utf-8")
    assert "Autonomous Capital Agent Audit Report" in md_text
    assert parsed["decision_hash"] in md_text


def test_cli_custom_json_input_runs_end_to_end(tmp_path: Path) -> None:
    scenario_file = tmp_path / "scenario.json"
    json_out = tmp_path / "custom_audit.json"
    scenario_file.write_text(
        json.dumps(
            {
                "portfolio": {
                    "wallet_pubkey": "CustomWallet1111111111111111111111111111111",
                    "total_nav_usdc": 10000.0,
                    "peak_nav_usdc": 12000.0,
                    "liquid_usdc_reserve": 4000.0,
                    "positions": {"kamino-usdc": 6000.0},
                },
                "candidates": [
                    {
                        "venue_id": "kamino-usdc",
                        "protocol": "Kamino",
                        "asset": "USDC",
                        "gross_apy_bps": 900,
                        "risk_score": 2.0,
                        "liquidity_depth_usdc": 5000000.0,
                        "estimated_slippage_bps": 10,
                        "audit_verified": True,
                    }
                ],
                "policy": {"max_drawdown_pct": 0.10},
            }
        ),
        encoding="utf-8",
    )
    exit_code = run_cli(["--input", str(scenario_file), "--json-out", str(json_out)])
    assert exit_code == 0
    parsed = json.loads(json_out.read_text(encoding="utf-8"))
    assert parsed["decision"] == PlanDecision.CIRCUIT_BREAKER_HALT
    assert parsed["actions"][0]["action_type"] == "WITHDRAW"


def test_portfolio_validation_rejects_nav_mismatch() -> None:
    bad = PortfolioState(
        wallet_pubkey="Wallet1111111111111111111111111111111111111",
        total_nav_usdc=10_000.0,
        peak_nav_usdc=10_000.0,
        liquid_usdc_reserve=2_000.0,
        positions={"kamino-usdc": 5_000.0},  # sums to 7000 != 10000
    )
    with pytest.raises(ValueError, match="NAV mismatch"):
        bad.validate()
