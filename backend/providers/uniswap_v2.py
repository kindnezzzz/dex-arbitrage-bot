"""Uniswap V2 flash-swap adapter (Phase 3).

Distinct from a lending-pool provider: borrowing is a swap against a specific
pair, repayment happens in the callback (uniswapV2Call), and the pair
invariant plus the pair's own fee govern the economics. Only activates on
pairs with verified real reserves.
"""
from backend.providers.base import IFlashLoanProvider


class UniswapV2FlashSwapAdapter(IFlashLoanProvider):
    slug = "uniswap_v2_flash"

    def is_available(self, network: str) -> bool:
        raise NotImplementedError("Phase 3")

    def check_asset(self, network: str, asset: str):
        raise NotImplementedError("Phase 3")

    def quote(self, network: str, asset: str, amount: float):
        raise NotImplementedError("Phase 3")

    def supports_multi_asset(self, network: str) -> bool:
        return False
