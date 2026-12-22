"""Provider selection (Phase 3 fills in live evaluation).

For each opportunity the manager evaluates every enabled provider/asset
combination against live liquidity, fees and gas, ranks by expected net
profit, and returns the best qualifying combination. If the chosen provider
fails, the whole evaluation and simulation repeat with the next one; a
provider change always triggers a fresh simulation.
"""
from backend.providers.aave import AaveV3Adapter
from backend.providers.balancer import BalancerAdapter
from backend.providers.uniswap_v2 import UniswapV2FlashSwapAdapter

ADAPTERS = {
    AaveV3Adapter.slug: AaveV3Adapter,
    BalancerAdapter.slug: BalancerAdapter,
    UniswapV2FlashSwapAdapter.slug: UniswapV2FlashSwapAdapter,
}


def adapters():
    return [cls() for cls in ADAPTERS.values()]
