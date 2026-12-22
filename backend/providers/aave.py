"""Aave V3 adapter (Phase 3 implements the on-chain calls).

Design notes fixed now so Phase 3 has no surprises:
- Use flashLoanSimple() for single-asset, flashLoan() for multi-asset.
- Premium comes from FLASHLOAN_PREMIUM_TOTAL() and the callback's premium
  argument; never a hardcoded 0.05%.
- Check reserve availability and available liquidity before selection.
- executeOperation() validates the caller is the expected Pool.
"""
from backend.providers.base import IFlashLoanProvider


class AaveV3Adapter(IFlashLoanProvider):
    slug = "aave_v3"

    def is_available(self, network: str) -> bool:
        raise NotImplementedError("Phase 3")

    def check_asset(self, network: str, asset: str):
        raise NotImplementedError("Phase 3")

    def quote(self, network: str, asset: str, amount: float):
        raise NotImplementedError("Phase 3")

    def supports_multi_asset(self, network: str) -> bool:
        return True
