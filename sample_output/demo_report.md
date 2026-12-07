# Autonomous Capital Agent Audit Report

- **Decision:** `REBALANCE`
- **Reason Codes:** `POSITIVE_NET_SPREAD`
- **Decision Hash (SHA-256):** `2592c7a82473b3815950e914f38119b5900d6a43bb87af0b46dc24d072b6b460`
- **Wallet:** `7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU`
- **Total NAV:** `$50,000.00 USDC`
- **Drawdown from Peak:** `1.96%` (limit `8.00%`)
- **Current Weighted APY:** `4.33%`
- **Target Weighted APY:** `7.05%`
- **Net Spread After Costs:** `245.62 bps`

## Solana Cluster Snapshot (Read-Only)

- **Cluster:** `devnet-offline-fallback`
- **Live RPC:** `False`
- **Health:** `offline_fallback`
- **Slot:** `345000000`
- **SOL Balance:** `2.5 SOL`
- **Fetched At (UTC):** `2026-12-07T00:00:00Z`

## Target Allocation Weights

| Venue | Target Weight | Target USDC | Risk-Adj Score |
|---|---:|---:|---:|
| `USDC_RESERVE` | 20.00% | $10,000.00 | 0.00 |
| `drift-spot-usdc` | 24.27% | $12,134.90 | 721.38 |
| `kamino-usdc-vault` | 24.12% | $12,059.94 | 716.92 |
| `marginfi-lending` | 19.57% | $9,787.23 | 581.82 |
| `save-main-pool` | 12.04% | $6,017.94 | 357.75 |

## Planned Actions

| Action | Venue | Amount (USDC) | Est. Slippage (bps) | Est. Fee (USDC) | Rationale |
|---|---|---:|---:|---:|---|
| `WITHDRAW` | `marginfi-lending` | $212.77 | 10 | $0.05 | Trim marginfi-lending to target weight 19.6%. |
| `WITHDRAW` | `save-main-pool` | $1,982.06 | 12 | $0.05 | Trim save-main-pool to target weight 12.0%. |
| `DEPOSIT` | `drift-spot-usdc` | $12,134.90 | 14 | $0.05 | Allocate drift-spot-usdc to target weight 24.3%. |
| `DEPOSIT` | `kamino-usdc-vault` | $2,059.94 | 8 | $0.05 | Allocate kamino-usdc-vault to target weight 24.1%. |

Summary: REBALANCE: Executing 4 actions (net spread 245.6 bps, reserve 20.0%).
