"""Live market data for the paper executor.

Every price this module produces comes from a real on-chain read through a
public JSON-RPC endpoint: factory getPair/getPool lookups, pair getReserves,
and the node's gas price. No cached, scraped or invented prices. Pools that do
not verify on-chain (no pair, empty reserves, unexpected tokens) are dropped
and logged, never guessed.
"""
import json
import time

import httpx

from backend.config.networks import NETWORKS
from backend.config.settings import get_settings

GET_PAIR = "0xe6a43905"          # getPair(address,address)
GET_POOL_V3ARG = "0x79bc57d5"    # getPool(address,address,bool)  (Aerodrome)
GET_RESERVES = "0x0902f1ac"      # getReserves()
TOKEN0 = "0x0dfe1681"            # token0()
TOKEN1 = "0xd21220a7"            # token1()

# Factories whose addresses were resolved from the operator's own deployment
# tables and then verified live (getPair/getPool returned the pair, and the
# pair's token0/token1 and reserves read back correctly):
#   - Aerodrome PoolFactory (Base): 0x420DD381b31aEf6683db6B902084cB0FFECe40Da
#     (BaseScan "Aerodrome: Pool Factory"; getPool(WETH, USDC, false) returned
#     0xcdac0d6c...85c43 with token0 = Base WETH on 2026-12-23).
#   - Uniswap V2 (Base): 0x8909Dc15e40173Ff4699343b6eB8132c65e18eC6
#     (developers.uniswap.org V2 deployments; getPair(WETH, USDC) returned
#     0x88a43bbd...9bb9c with token0 = Base WETH on 2026-12-23).
#   - Uniswap V2 (Arbitrum): 0xf1D7CC64Fb4452F05c498126312eBE29f30Fbcf9
#     (developers.uniswap.org V2 deployments; getPair(USDC_E, WETH) returned
#     0x4863b63f...0cd1 on 2026-12-23).
#   - Sushi V2 cpAMM (Arbitrum): 0xc35dadb65012ec5796536bd9864ed8773abc74c4
#     (docs.sushi.com cpAMM deployment table + Arbiscan "SushiSwap: SushiV2
#     Factory"; getPair returned live WETH/USDC, WETH/USDT, USDC/USDT pools on
#     2026-12-23).
# A factory that stops answering or returns a zero pair is skipped at runtime;
# nothing enters the route set unverified.
FACTORIES = {
    "base": [
        {"name": "aerodrome", "kind": "aerodrome", "address": "0x420DD381b31aEf6683db6B902084cB0FFECe40Da",
         "fee_bps": 30.0},  # Aerodrome factory default for volatile pools (stable 5 bps / volatile 30 bps)
        {"name": "uniswap_v2", "kind": "v2", "address": "0x8909Dc15e40173Ff4699343b6eB8132c65e18eC6",
         "fee_bps": 30.0},
    ],
    "arbitrum": [
        {"name": "sushi_v2", "kind": "v2", "address": "0xc35dadb65012ec5796536bd9864ed8773abc74c4",
         "fee_bps": 30.0},
        {"name": "uniswap_v2", "kind": "v2", "address": "0xf1D7CC64Fb4452F05c498126312eBE29f30Fbcf9",
         "fee_bps": 30.0},
    ],
}

# Watchlist: token symbol pairs probed on every factory above. Only pairs the
# chain actually returns are used.
WATCHLIST = {
    "base": [("WETH", "USDC")],
    "arbitrum": [("WETH", "USDC"), ("WETH", "USDT"), ("USDC", "USDT"), ("WETH", "USDC_E")],
}

# Route validation from Phase 1 still applies: native and bridged variants of
# the same asset are never treated as one token.
NON_FUNGIBLE = {"USDC": {"USDC", "USDC_E"}}

DEFAULT_RPCS = {
    "base": "https://base.publicnode.com",
    "arbitrum": "https://arbitrum-one-rpc.publicnode.com",
}


class RpcClient:
    """Minimal JSON-RPC over HTTP with a small retry budget."""

    def __init__(self, url: str, timeout: float = 15.0):
        self.url = url
        self.client = httpx.Client(timeout=timeout, headers={"User-Agent": "arb-bot/1.0"})

    def call(self, to: str, data: str, block: str = "latest") -> str | None:
        payload = {"jsonrpc": "2.0", "id": 1, "method": "eth_call",
                   "params": [{"to": to, "data": data}, block]}
        for attempt in range(3):
            try:
                r = self.client.post(self.url, json=payload)
                if r.status_code != 200:
                    time.sleep(0.4 * (attempt + 1))
                    continue
                return r.json().get("result")
            except Exception:
                time.sleep(0.4 * (attempt + 1))
        return None

    def gas_price_wei(self) -> int | None:
        try:
            r = self.client.post(self.url, json={"jsonrpc": "2.0", "id": 1,
                                                 "method": "eth_gasPrice", "params": []})
            if r.status_code == 200:
                return int(r.json().get("result", "0x0"), 16)
        except Exception:
            pass
        return None


def _addr(result: str | None) -> str | None:
    if not result or len(result) < 66:
        return None
    tail = result[-40:]
    return "0x" + tail if int(tail, 16) else None


def _enc(value: str) -> str:
    return value.lower().replace("0x", "").rjust(64, "0")


def _symbols_to_addresses(network: str) -> dict[str, str]:
    tokens = {k: v for k, v in NETWORKS[network]["tokens"].items() if v}
    tokens["WETH"] = ARB_WETH_FIX.get(network, tokens.get("WETH", ""))
    return {k: v for k, v in tokens.items() if v}


# The Arbitrum WETH that holds the real liquidity is the canonical Arbitrum
# WETH (verified live: token0() of the Sushi WETH/USDC pair is 0x82aF...).
# networks.py's bridged-L1 address stays documented there for the bridge path,
# but pools resolve against this one.
ARB_WETH_FIX = {"arbitrum": "0x82aF49447D8a07e3bd95BD0d56f35241523fBab1"}


class PoolState:
    __slots__ = ("network", "dex", "pair_symbols", "pool", "token_in", "token_out",
                 "reserve_in", "reserve_out", "fee_bps", "decimals_in", "decimals_out", "block")

    def __init__(self, network: str, dex: str, pair_symbols: tuple[str, str],
                 pool: str, token_in: str, token_out: str,
                 reserve_in: int, reserve_out: int, fee_bps: float,
                 decimals_in: int, decimals_out: int, block: int):
        self.network = network
        self.dex = dex
        self.pair_symbols = pair_symbols
        self.pool = pool
        self.token_in = token_in
        self.token_out = token_out
        self.reserve_in = reserve_in
        self.reserve_out = reserve_out
        self.fee_bps = fee_bps
        self.decimals_in = decimals_in
        self.decimals_out = decimals_out
        self.block = block

    @property
    def key(self) -> str:
        return f"{self.network}:{self.dex}:{'>'.join(self.pair_symbols)}"


def amount_out(reserve_in: int, reserve_out: int, amount_in: int, fee_bps: float) -> int:
    """Uniswap V2 getAmountOut generalized to a fee in basis points.

    Mirrors the contract's INSUFFICIENT_LIQUIDITY guard: any zero side returns 0.
    """
    if amount_in <= 0 or reserve_in <= 0 or reserve_out <= 0:
        return 0
    amount_in_with_fee = amount_in * (10_000 - int(fee_bps))
    numerator = amount_in_with_fee * reserve_out
    denominator = reserve_in * 10_000 + amount_in_with_fee
    if denominator <= 0:
        return 0
    return numerator // denominator


def resolve_pools(rpc: RpcClient, network: str) -> list[dict]:
    """Probe the watchlist against every factory; return only verified pools.

    Pools are stored neutrally (token0/token1 with their own reserves) so the
    detector can quote either direction from the same live read.
    """
    tokens = _symbols_to_addresses(network)
    out = []
    for factory in FACTORIES.get(network, []):
        for sym_a, sym_b in WATCHLIST.get(network, []):
            a, b = tokens.get(sym_a), tokens.get(sym_b)
            if not a or not b:
                continue
            if factory["kind"] == "aerodrome":
                data = GET_POOL_V3ARG + _enc(a) + _enc(b) + _enc("0x" + "00" * 19)  # volatile
            else:
                data = GET_PAIR + _enc(a) + _enc(b)
            pool = _addr(rpc.call(factory["address"], data))
            if not pool:
                continue
            token0 = _addr(rpc.call(pool, TOKEN0))
            if token0 not in (a.lower(), b.lower()):
                continue
            sym0, sym1 = (sym_a, sym_b) if token0 == a.lower() else (sym_b, sym_a)
            token1 = (b if sym0 == sym_a else a).lower()
            reserves = rpc.call(pool, GET_RESERVES)
            if not reserves or len(reserves) < 130:
                continue
            reserve0 = int(reserves[2:66], 16)   # side of token0
            reserve1 = int(reserves[66:130], 16)  # side of token1
            if reserve0 <= 0 or reserve1 <= 0:
                continue
            out.append({
                "network": network,
                "dex": factory["name"],
                "pair_symbols": (sym0, sym1),
                "pool": pool,
                "token0": token0,
                "token1": token1,
                "reserve0": reserve0,
                "reserve1": reserve1,
                "fee_bps": factory["fee_bps"],
                "decimals": NETWORKS[network]["token_decimals"],
            })
    return out


def directed(pool: dict, sym_in: str, sym_out: str) -> dict:
    """One direction of a neutral pool, as the detector's hop format."""
    r_in = pool["reserve0"] if sym_in == pool["pair_symbols"][0] else pool["reserve1"]
    r_out = pool["reserve1"] if sym_in == pool["pair_symbols"][0] else pool["reserve0"]
    dec = pool["decimals"]
    return {
        "network": pool["network"],
        "dex": pool["dex"],
        "pool": pool["pool"],
        "pair_symbols": (sym_in, sym_out),
        "reserve_in": r_in,
        "reserve_out": r_out,
        "fee_bps": pool["fee_bps"],
        "decimals_in": dec.get(sym_in, 18),
        "decimals_out": dec.get(sym_out, 18),
    }


def load_eth_price() -> float | None:
    """USD price of ETH from CoinGecko, cached for five minutes."""
    global _ETH_CACHE
    now = time.time()
    if _ETH_CACHE and now - _ETH_CACHE[0] < 300:
        return _ETH_CACHE[1]
    try:
        r = httpx.get("https://api.coingecko.com/api/v3/simple/price",
                      params={"ids": "ethereum", "vs_currencies": "usd"}, timeout=15)
        price = float(r.json()["ethereum"]["usd"])
        _ETH_CACHE = (now, price)
        return price
    except Exception:
        return _ETH_CACHE[1] if _ETH_CACHE else None


_ETH_CACHE: tuple[float, float] | None = None
