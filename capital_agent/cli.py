"""Runnable CLI for the Autonomous Capital Agent on Solana."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .allocator import ExecutionPlan, build_execution_plan
from .policy import AllocationCandidate, PortfolioState, RiskPolicy
from .solana_rpc import SOLANA_DEVNET_RPC_URL, SolanaRpcClient, default_offline_snapshot


DEMO_WALLET_PUBKEY = "7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU"


def build_demo_scenario() -> tuple[PortfolioState, list[AllocationCandidate], RiskPolicy]:
    """Return a realistic Solana stablecoin portfolio + 4 DeFi candidate venues."""
    portfolio = PortfolioState(
        wallet_pubkey=DEMO_WALLET_PUBKEY,
        total_nav_usdc=50_000.0,
        peak_nav_usdc=51_000.0,
        liquid_usdc_reserve=22_000.0,
        positions={
            "kamino-usdc-vault": 10_000.0,
            "marginfi-lending": 10_000.0,
            "save-main-pool": 8_000.0,
        },
    )
    candidates = [
        AllocationCandidate(
            venue_id="kamino-usdc-vault",
            protocol="Kamino",
            asset="USDC",
            gross_apy_bps=940,
            risk_score=2.0,
            liquidity_depth_usdc=12_000_000.0,
            estimated_slippage_bps=8,
            audit_verified=True,
        ),
        AllocationCandidate(
            venue_id="marginfi-lending",
            protocol="Marginfi",
            asset="USDC",
            gross_apy_bps=810,
            risk_score=2.5,
            liquidity_depth_usdc=8_500_000.0,
            estimated_slippage_bps=10,
            audit_verified=True,
        ),
        AllocationCandidate(
            venue_id="drift-spot-usdc",
            protocol="Drift",
            asset="USDC",
            gross_apy_bps=1_060,
            risk_score=3.0,
            liquidity_depth_usdc=6_200_000.0,
            estimated_slippage_bps=14,
            audit_verified=True,
        ),
        AllocationCandidate(
            venue_id="save-main-pool",
            protocol="Save",
            asset="USDC",
            gross_apy_bps=520,
            risk_score=2.8,
            liquidity_depth_usdc=4_000_000.0,
            estimated_slippage_bps=12,
            audit_verified=True,
        ),
    ]
    policy = RiskPolicy(
        max_single_venue_share=0.40,
        min_usdc_reserve_share=0.20,
        max_slippage_bps=50,
        max_drawdown_pct=0.08,
        min_net_spread_bps=75,
        rebalance_horizon_days=30,
        tx_fee_usdc=0.05,
        min_trade_usdc=100.0,
    )
    return portfolio, candidates, policy


def load_scenario_from_json(path: Path) -> tuple[PortfolioState, list[AllocationCandidate], RiskPolicy]:
    raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    p_raw = raw["portfolio"]
    portfolio = PortfolioState(
        wallet_pubkey=str(p_raw["wallet_pubkey"]),
        total_nav_usdc=float(p_raw["total_nav_usdc"]),
        peak_nav_usdc=float(p_raw["peak_nav_usdc"]),
        liquid_usdc_reserve=float(p_raw["liquid_usdc_reserve"]),
        positions={str(k): float(v) for k, v in p_raw.get("positions", {}).items()},
    )
    candidates = [
        AllocationCandidate(
            venue_id=str(c["venue_id"]),
            protocol=str(c["protocol"]),
            asset=str(c.get("asset", "USDC")),
            gross_apy_bps=int(c["gross_apy_bps"]),
            risk_score=float(c["risk_score"]),
            liquidity_depth_usdc=float(c["liquidity_depth_usdc"]),
            estimated_slippage_bps=int(c["estimated_slippage_bps"]),
            audit_verified=bool(c.get("audit_verified", True)),
        )
        for c in raw["candidates"]
    ]
    pol_raw = raw.get("policy", {})
    policy = RiskPolicy(**pol_raw)
    return portfolio, candidates, policy


def render_markdown_report(plan: ExecutionPlan) -> str:
    lines = [
        "# Autonomous Capital Agent Audit Report",
        "",
        f"- **Decision:** `{plan.decision}`",
        f"- **Reason Codes:** `{', '.join(plan.reason_codes)}`",
        f"- **Decision Hash (SHA-256):** `{plan.decision_hash}`",
        f"- **Wallet:** `{plan.wallet_pubkey}`",
        f"- **Total NAV:** `${plan.total_nav_usdc:,.2f} USDC`",
        f"- **Drawdown from Peak:** `{plan.drawdown_pct * 100:.2f}%` (limit `{plan.policy.max_drawdown_pct * 100:.2f}%`)",
        f"- **Current Weighted APY:** `{plan.current_weighted_apy_bps / 100:.2f}%`",
        f"- **Target Weighted APY:** `{plan.target_weighted_apy_bps / 100:.2f}%`",
        f"- **Net Spread After Costs:** `{plan.net_spread_bps:.2f} bps`",
        "",
        "## Solana Cluster Snapshot (Read-Only)",
        "",
        f"- **Cluster:** `{plan.rpc_snapshot.cluster}`",
        f"- **Live RPC:** `{plan.rpc_snapshot.live_rpc}`",
        f"- **Health:** `{plan.rpc_snapshot.health}`",
        f"- **Slot:** `{plan.rpc_snapshot.slot}`",
        f"- **SOL Balance:** `{plan.rpc_snapshot.sol_balance} SOL`",
        f"- **Fetched At (UTC):** `{plan.rpc_snapshot.fetched_at_utc}`",
    ]
    if plan.rpc_snapshot.error:
        lines.append(f"- **Fallback Note:** `{plan.rpc_snapshot.error}`")

    lines.extend(
        [
            "",
            "## Target Allocation Weights",
            "",
            "| Venue | Target Weight | Target USDC | Risk-Adj Score |",
            "|---|---:|---:|---:|",
        ]
    )
    for venue_id, weight in plan.target_weights.items():
        target_usdc = plan.total_nav_usdc * weight
        score = plan.venue_scores.get(venue_id, 0.0)
        lines.append(
            f"| `{venue_id}` | {weight * 100:.2f}% | ${target_usdc:,.2f} | {score:.2f} |"
        )

    lines.extend(["", "## Planned Actions", ""])
    if not plan.actions:
        lines.append("No rebalance transactions required in this cycle.")
    else:
        lines.extend(
            [
                "| Action | Venue | Amount (USDC) | Est. Slippage (bps) | Est. Fee (USDC) | Rationale |",
                "|---|---|---:|---:|---:|---|",
            ]
        )
        for act in plan.actions:
            lines.append(
                f"| `{act.action_type}` | `{act.venue_id}` | ${act.amount_usdc:,.2f} | "
                f"{act.estimated_slippage_bps} | ${act.estimated_fee_usdc:.2f} | {act.rationale} |"
            )

    lines.extend(["", f"Summary: {plan.summary}", ""])
    return "\n".join(lines)


def run_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Deterministic Solana Capital Agent (read-only Devnet RPC + risk planner)."
    )
    parser.add_argument("--demo", action="store_true", help="Run built-in Solana USDC demo scenario.")
    parser.add_argument("--input", type=Path, help="Path to custom JSON scenario input.")
    parser.add_argument(
        "--live-devnet",
        action="store_true",
        help="Fetch live read-only slot/health/balance from Solana Devnet RPC.",
    )
    parser.add_argument("--rpc-url", default=SOLANA_DEVNET_RPC_URL, help="Solana JSON-RPC endpoint.")
    parser.add_argument("--json-out", type=Path, help="Write JSON audit log to this path.")
    parser.add_argument("--md-out", type=Path, help="Write Markdown audit report to this path.")
    args = parser.parse_args(argv)

    if args.input:
        portfolio, candidates, policy = load_scenario_from_json(args.input)
    elif args.demo:
        portfolio, candidates, policy = build_demo_scenario()
    else:
        parser.error("Provide --demo or --input <path>.")
        return 2

    if args.live_devnet:
        client = SolanaRpcClient(rpc_url=args.rpc_url, timeout_sec=6.0)
        snapshot = client.fetch_snapshot(portfolio.wallet_pubkey, fallback_on_error=True)
    else:
        snapshot = default_offline_snapshot(portfolio.wallet_pubkey, rpc_url=args.rpc_url)

    plan = build_execution_plan(portfolio, candidates, policy, snapshot)

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(plan.to_dict(), indent=2) + "\n", encoding="utf-8")

    md_text = render_markdown_report(plan)
    if args.md_out:
        args.md_out.parent.mkdir(parents=True, exist_ok=True)
        args.md_out.write_text(md_text, encoding="utf-8")

    print(f"Decision: {plan.decision} | Actions: {len(plan.actions)} | Hash: {plan.decision_hash[:16]}...")
    print(f"RPC: cluster={snapshot.cluster} live={snapshot.live_rpc} slot={snapshot.slot}")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli())
