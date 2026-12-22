"""Balancer Vault adapter (Phase 3 implements the on-chain calls).

- Same Vault address on Base and Arbitrum, but verify the deployment on-chain
  per network; never assume.
- receiveFlashLoan() callback; fee data comes from the callback, not config.
- Supports multi-asset flash loans natively.
- Pools are untrusted until validated against known factories (the Nov 2025
  ComposableStablePool rounding exploit stays in the risk model).
"""
from backend.providers.base import IFlashLoanProvider


class BalancerAdapter(IFlashLoanProvider):
    slug = "balancer"

    def is_available(self, network: str) -> bool:
        raise NotImplementedError("Phase 3")

    def check_asset(self, network: str, asset: str):
        raise NotImplementedError("Phase 3")

    def quote(self, network: str, asset: str, amount: float):
        raise NotImplementedError("Phase 3")

    def supports_multi_asset(self, network: str) -> bool:
        return True
