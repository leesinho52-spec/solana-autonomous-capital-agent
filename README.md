# Autonomous Capital Agent on Solana

Built by Lee Sinho (`leesinho52@gmail.com`) | GitHub: `leesinho52-spec`

A deterministic, zero-dependency Python capital allocation engine and read-only Solana Devnet RPC reader for automated USDC treasury management. Every cycle evaluates candidate Solana yield venues under strict risk rules, checks live or cached cluster state, and outputs a reproducible SHA-256 `decision_hash` alongside JSON and Markdown audit trails.

## Scope & Honesty Note

This package targets deterministic portfolio risk planning and read-only Solana Devnet RPC inspection (`https://api.devnet.solana.com`). It does not hold private keys, sign mainnet transactions, or fabricate transaction hashes.

## Architecture

- `capital_agent/policy.py`: Core risk primitives (`RiskPolicy`, `PortfolioState`, `AllocationCandidate`, `RebalanceAction`) enforcing:
  - Single-venue concentration cap (`max_single_venue_share`, default `40%`)
  - Liquid USDC reserve floor (`min_usdc_reserve_share`, default `20%`)
  - Slippage abort guardrail (`max_slippage_bps`, default `50 bps`)
  - Max drawdown circuit breaker (`max_drawdown_pct`, default `8%`, unwinding deployed positions to `100% USDC_RESERVE`)
  - Anti-churn net APY spread threshold (`min_net_spread_bps`, default `75 bps` annualized over amortized slippage and tx fees)
- `capital_agent/solana_rpc.py`: Stdlib `urllib.request` JSON-RPC client querying `getHealth`, `getSlot`, `getLatestBlockhash`, and `getBalance` on Solana Devnet, with deterministic offline snapshot fallback if RPC is disabled or unreachable.
- `capital_agent/allocator.py`: Deterministic `risk_adjusted_score`, iterative water-filling weight cap enforcement, explicit `HOLD` / `REBALANCE` / `CIRCUIT_BREAKER_HALT` decisions, and canonical SHA-256 `decision_hash`.
- `capital_agent/cli.py`: CLI supporting `--demo`, `--input <scenario.json>`, `--live-devnet`, `--json-out`, and `--md-out`.

## Quickstart

Requirements: Python 3.10+ (tested on Python 3.14.6) and `pytest` for running the test suite. No third-party runtime packages are required.

Run the 14 unit tests:

```bash
pytest -v tests
```

Run the deterministic offline demo and write audit files:

```bash
python -m capital_agent.cli --demo --json-out sample_output/demo_audit.json --md-out sample_output/demo_report.md
```

Run the same scenario against live Solana Devnet (read-only RPC):

```bash
python -m capital_agent.cli --demo --live-devnet
```

## Verified Demo Output

Running `python -m capital_agent.cli --demo` on the sample `$50,000.00 USDC` portfolio (peak NAV `$51,000.00`, drawdown `1.96%`):

- **Decision:** `REBALANCE` (`POSITIVE_NET_SPREAD`)
- **Decision Hash (SHA-256):** `2592c7a82473b3815950e914f38119b5900d6a43bb87af0b46dc24d072b6b460`
- **Weighted APY Shift:** `4.33%` -> `7.05%` (`245.62 bps` net spread after slippage and fee drag)
- **Target Weights:** `USDC_RESERVE` `20.00%`, `drift-spot-usdc` `24.27%`, `kamino-usdc-vault` `24.12%`, `marginfi-lending` `19.57%`, `save-main-pool` `12.04%`
- **Live Devnet Read-Only Verification:** `cluster=devnet`, `live=True`, `slot=530428287`
