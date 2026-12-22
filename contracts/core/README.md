# ArbitrageExecutor

Owner-withdrawable flash-loan arbitrage executor.

- Funding: no working capital is ever deposited. Principal is borrowed per trade
  from Aave V3 / Balancer Vault / Uniswap V2-style flash swaps inside one atomic
  transaction and repaid with fees before the transaction completes.
- Profit retention: whatever remains after repayment stays in the contract in
  the borrow asset; the backend records it as realized profit only after the
  transaction confirms on-chain.
- Withdrawals: owner or an explicitly approved withdrawal admin, allowlisted
  ERC-20 tokens only, recipient validated (defaults to owner), zero-value and
  over-balance withdrawals rejected, reentrancy-guarded, pausable, event-logged.
- Administration: two-step ownership transfer; withdrawal admins are set by the
  owner. There is no public withdrawal function.

Compile with solc 0.8.20 (or 0.8.x) before deployment; deployment and any live
use remain gated behind full backend + contract testing and explicit admin
activation per project policy.
