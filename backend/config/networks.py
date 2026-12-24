"""Per-network configuration.

Addresses below were verified against explorers on 2026-12-22 (see the
Phase 1 report). The registries re-verify every address on-chain before an
asset, DEX or provider enters an allowlist, and nothing here is trusted
blindly at execution time. A None value means "not yet verified": the asset
stays out of the allowlist until a verified address exists.
"""

BASE = {
    "chain_id": 8453,
    "name": "Base",
    "explorer": "https://basescan.org",
    "rpc_env": "BASE_RPC_URL",
    "ws_env": "BASE_WS_URL",
    "tokens": {
        "WETH": "0x4200000000000000000000000000000000000006",
        "USDC": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",  # native USDC (Circle)
        "USDC_E": None,  # not used in v1
        "USDT": None,    # UNVERIFIED: resolve from Tether attestations before allowlisting
        # Verified live 2026-12-24: symbol()/decimals() read back on-chain AND
        # both Aerodrome and Uniswap V2 returned a real funded WETH pool for each.
        "LINK": "0x88Fb150BDc53A65fe94Dea0c9BA0a6dAf8C6e196",
        "AERO": "0x940181a94A35A4569E4529A3CDfB74E38FD98631",
        "BRETT": "0x532f27101965dd16442E59d40670FaF5eBB142E4",
        "CBBTC": "0xcbb7c0000ab88b473b1f5afd9ef808440eed33bf",
    },
    "token_decimals": {"WETH": 18, "USDC": 6, "USDT": 6, "LINK": 18, "AERO": 18, "BRETT": 18, "CBBTC": 8},
    "providers": {
        "aave_v3": {"pool": None},  # resolve from aave-address-book, then verify on-chain
        "balancer_vault": "0xBA12222222228d8Ba445958a75a0704d566BF2C8",
    },
}

ARBITRUM = {
    "chain_id": 42161,
    "name": "Arbitrum One",
    "explorer": "https://arbiscan.io",
    "rpc_env": "ARBITRUM_RPC_URL",
    "ws_env": "ARBITRUM_WS_URL",
    "tokens": {
        "WETH": "0x82aF49447D8a07e3bd95BD0d56f35241523fBab1",  # canonical Arbitrum WETH, verified live 2026-12-23 (token0 of the Sushi WETH/USDC pool reads back this address); the L1-bridged variant stays out of the route set
        "USDC": "0xaf88d065e77c8cC2239327C5EDb3A432268e5831",  # native USDC (Circle)
        "USDC_E": "0xFF970A61A04b1cA14834A43f5dE4533eBDDB5CC8",  # bridged, NOT fungible with native
        "USDT": "0xFd086bC7CD5C481DCC9C85ebE478A1C0b69FCbb9",   # USDt0
        # Verified live 2026-12-24: symbol()/decimals() read back on-chain AND
        # both Sushi V2 cpAMM and Uniswap V2 returned a real funded WETH pool for each.
        "LINK": "0xf97f4df75117a78c1A5a0DBb814Af92458539FB4",
        "DAI": "0xDA10009cBd5D07dd0CeCc66161FC93D7c9000da1",
        "UNI": "0xFa7F8980b0f1E64A2062791cc3b0871572f1F7F0",
    },
    "token_decimals": {"WETH": 18, "USDC": 6, "USDC_E": 6, "USDT": 6, "LINK": 18, "DAI": 18, "UNI": 18},
    "providers": {
        "aave_v3": {"pool": "0x794a61358D68455101950c8871D99EDCEE3a5276"},
        "balancer_vault": "0xBA12222222228d8Ba445958a75a0704d566BF2C8",
    },
}

NETWORKS = {"base": BASE, "arbitrum": ARBITRUM}

# Route validation rule from Phase 1: a path may never straddle native and
# bridged variants of the same underlying asset; that is a bridge trade.
NON_FUNGIBLE_VARIANTS = {
    "USDC": {"USDC", "USDC_E"},
}
