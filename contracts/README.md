# On-chain execution system (Phase 8)

Structure per the specification. Only interfaces ship in this phase; the
executor and adapters are implemented and fork-tested in Phase 8, with a
security review before any deployment.

Design rules fixed at Phase 2 so Phase 8 cannot drift:

1. Flash loans are atomic: borrow, swap, repay in one transaction; any
   failure reverts everything.
2. The contract independently enforces minimum profit and repayment. It
   never trusts the off-chain bot for security checks.
3. Access control on every administrative function; no unrestricted
   arbitrary execution; no unrestricted withdrawal.
4. Token, DEX and provider allowlists are enforced on-chain.
5. Flash loans never fund gas: the execution wallet pays gas from its own
   native balance.
