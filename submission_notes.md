# Submission Notes: Superteam Earn ($500 USDC Bounty)

Bounty: Build an Autonomous Capital Agent on Solana
Author: Lee Sinho (`leesinho52@gmail.com`) | Superteam Earn: `@kinetixcraft` | GitHub: `leesinho52-spec`

## Pre-Submit Verification (Observed Results)

- `pytest -v tests`: `14 passed in 0.33s` (exit code `0`)
- `python -m capital_agent.cli --demo --json-out sample_output/demo_audit.json --md-out sample_output/demo_report.md`: exit code `0` (`REBALANCE`, 4 actions, SHA-256 `2592c7a82473b3815950e914f38119b5900d6a43bb87af0b46dc24d072b6b460`)
- `python -m capital_agent.cli --demo --live-devnet`: exit code `0` (`cluster=devnet`, `live=True`, `slot=530428287`)

## Founder Checklist to Publish & Submit

1. **Create public GitHub repo:** Create `autonomous-capital-agent-solana` under `https://github.com/leesinho52-spec`.
2. **Push project files:** Initialize git inside the `autonomous-capital-agent-solana` submission folder, commit `capital_agent/`, `tests/`, `sample_output/`, `README.md`, `x_thread.md`, `submission_notes.md`, and `.gitignore`, then push to `main`.
3. **Optional X post:** Publish the 5-post thread in `x_thread.md` with a link to `https://github.com/leesinho52-spec/autonomous-capital-agent-solana` (no mainnet claims, no unverified hashes).
4. **Submit on Superteam Earn:**
   - Repo link: `https://github.com/leesinho52-spec/autonomous-capital-agent-solana`
   - Sample report link: `https://github.com/leesinho52-spec/autonomous-capital-agent-solana/blob/main/sample_output/demo_report.md`
   - Contact email: `leesinho52@gmail.com`
   - Summary: Deterministic Python capital allocator with concentration caps, reserve floor, slippage abort guardrail, drawdown circuit breaker, read-only Solana Devnet RPC reader, and 14 passing pytest unit tests.
