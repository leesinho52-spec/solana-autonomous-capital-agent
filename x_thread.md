# X Thread: Autonomous Capital Agent on Solana

Author: Lee Sinho (`leesinho52@gmail.com`)
Repo target: `https://github.com/leesinho52-spec/autonomous-capital-agent-solana`

## Post 1
1/5 Most yield bots chase the highest APY on screen and ignore what happens when liquidity thins out or a vault draws down 10% overnight.

I built a small, deterministic Python capital agent for Solana USDC treasuries where hard risk caps run before any yield math.

## Post 2
2/5 Five rules govern every allocation cycle before a single rebalance action is emitted:
- 40% max cap per single venue
- 20% minimum liquid USDC reserve floor
- 50 bps slippage abort guardrail
- 8% drawdown circuit breaker (auto-unwinds to 100% USDC)
- 75 bps minimum net APY spread to stop pointless churn

## Post 3
3/5 Zero third-party Python dependencies. The allocator uses stdlib `urllib.request` to read live slot, health, blockhash, and SOL balance from `https://api.devnet.solana.com` (and falls back cleanly offline for repeatable CI runs).

Verified read-only on Solana Devnet (`slot 530428287`) with deterministic SHA-256 decision hashes.

## Post 4
4/5 On a $50,000 USDC sample treasury across Kamino, Marginfi, Drift, and Save:
- Current APY: 4.33%
- Target APY: 7.05% (245.62 bps net spread after slippage and fee drag)
- Output: 4 auditable actions, 20.00% held in liquid USDC reserve, SHA-256 hash `2592c7a8...`

## Post 5
5/5 Scope is intentionally honest: read-only Solana Devnet RPC + deterministic risk planning, zero private key handling, and 14 passing pytest unit tests covering caps, slippage aborts, drawdown halts, and CLI exports.

Code and sample JSON/Markdown audit reports are open in the repo. Feedback welcome.
