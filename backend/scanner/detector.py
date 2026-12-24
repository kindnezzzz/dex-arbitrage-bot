"""Opportunity detection for the paper executor.

Detects two-DEX and triangular routes from verified live pool state, sizes
each route honestly (price impact is computed, not assumed away), and prices
the full round trip exactly as a real flash-loan execution would be charged:
flash-loan premium, per-hop DEX fees, an execution haircut for competition
and latency, and gas at the live gas price. Every number downstream of a
reserve read is labeled paper; nothing here submits a transaction.
"""
import itertools
import time

from backend.scanner import market
from backend.scanner.market import amount_out, directed


def _symbol_prices(eth_price: float | None) -> dict[str, float]:
    """USD prices for the watchlist tokens.

    Stables are valued at $1; every other symbol comes from the shared
    CoinGecko-backed feed in market.load_symbol_prices (5-minute cache), with
    the live ETH/USD feed as the WETH fallback. A symbol the feed cannot price
    is left OUT, so nothing is routed on a price we do not actually hold.
    """
    prices = {"USDC": 1.0, "USDT": 1.0, "USDC_E": 1.0}
    try:
        prices.update(market.load_symbol_prices())
    except Exception:
        pass
    if eth_price:
        prices["WETH"] = eth_price
    return prices


def _hop_depth_usd(hop: dict, symbol_prices: dict) -> float | None:
    price_in = symbol_prices.get(hop["pair_symbols"][0])
    price_out = symbol_prices.get(hop["pair_symbols"][1])
    if price_in is None or price_out is None:
        return None
    side_in = hop["reserve_in"] / (10 ** hop["decimals_in"]) * price_in
    side_out = hop["reserve_out"] / (10 ** hop["decimals_out"]) * price_out
    return min(side_in, side_out)


def _quote_path(hops: list[dict], amount_in: int) -> int:
    """Run amount through consecutive verified pools."""
    amt = amount_in
    for hop in hops:
        if amt <= 0:
            return 0
        amt = amount_out(hop["reserve_in"], hop["reserve_out"], amt, hop["fee_bps"])
    return amt


def detect(network: str, pools: list[dict], eth_price: float | None,
           gas_price_wei: int | None, settings) -> list[dict]:
    """Return paper-executable candidates, best first."""
    if not eth_price or gas_price_wei is None or not pools:
        return []
    symbol_prices = _symbol_prices(eth_price)

    # Directed edges: every pool quoted in both directions.
    edges: dict[tuple[str, str], list[dict]] = {}
    for pool in pools:
        s0, s1 = pool["pair_symbols"]
        for s_in, s_out in ((s0, s1), (s1, s0)):
            edges.setdefault((s_in, s_out), []).append(directed(pool, s_in, s_out))

    routes: list[tuple[str, list[dict]]] = []
    # Two-DEX: same pair quoted on two different DEXes, both directions.
    for (s_in, s_out), hop_pools in edges.items():
        dexes = {h["dex"] for h in hop_pools}
        if len(dexes) < 2:
            continue
        pairs = sorted({(h["dex"], id(h)) for h in hop_pools})
        for d1, d2 in itertools.combinations(sorted(dexes), 2):
            a = max((h for h in hop_pools if h["dex"] == d1), key=lambda h: h["reserve_out"])
            b = max((h for h in hop_pools if h["dex"] == d2), key=lambda h: h["reserve_out"])
            routes.append(("two_dex", [a, b]))
    # Triangular: three hops inside one DEX returning to the start symbol.
    by_dex: dict[str, list[dict]] = {}
    for pool in pools:
        by_dex.setdefault(pool["dex"], []).append(pool)
    for dex, neutral in by_dex.items():
        syms = set()
        for pool in neutral:
            syms.update(pool["pair_symbols"])
        for triple in itertools.permutations(sorted(syms), 3):
            hops = []
            ok = True
            for i in range(3):
                edge = edges.get((triple[i], triple[(i + 1) % 3]), [])
                same_dex = [h for h in edge if h["dex"] == dex]
                if not same_dex:
                    ok = False
                    break
                hops.append(max(same_dex, key=lambda h: h["reserve_out"]))
            if ok:
                routes.append(("triangular", hops))

    candidates = []
    for kind, hops in routes:
        if hops[0]["pair_symbols"][0] != hops[-1]["pair_symbols"][1]:
            continue
        best = _price_route(network, kind, hops, symbol_prices, eth_price, gas_price_wei, settings)
        if best:
            candidates.append(best)
    candidates.sort(key=lambda c: c["net_profit_usd"], reverse=True)
    return candidates


def _price_route(network: str, kind: str, hops: list[dict], symbol_prices: dict,
                 eth_price: float, gas_price_wei: int, settings) -> dict | None:
    """Size the route by sweep, price it, and return the best qualifying size."""
    start_sym = hops[0]["pair_symbols"][0]
    start_price = symbol_prices.get(start_sym)
    if not start_price:
        return None
    start_decimals = hops[0]["decimals_in"]

    depths = [_hop_depth_usd(h, symbol_prices) for h in hops]
    if any(d is None for d in depths):
        return None
    cap_usd = min(depths) * settings.paper_max_depth_fraction
    sizes = [s for s in settings.paper_size_sweep_usd if s <= cap_usd]
    if not sizes:
        return None

    best = None
    for size_usd in sizes:
        amount_in = int(size_usd / start_price * (10 ** start_decimals))
        if amount_in <= 0:
            continue
        final_out = _quote_path(hops, amount_in)
        if final_out <= amount_in:
            continue
        gross_tokens = final_out - amount_in
        gross_usd = gross_tokens / (10 ** start_decimals) * start_price

        flash_fee_bps = 5.0 if settings.paper_provider_slug == "aave_v3" else 0.0
        flash_fee_usd = size_usd * flash_fee_bps / 10_000
        haircut_usd = gross_usd * settings.paper_execution_haircut_bps / 10_000

        gas_units = settings.paper_gas_units_base + settings.paper_gas_units_per_hop * len(hops)
        gas_eth = gas_units * (gas_price_wei / 1e18)
        gas_usd = gas_eth * eth_price

        net_usd = gross_usd - flash_fee_usd - haircut_usd - gas_usd
        profit_bps = (net_usd / size_usd * 10_000) if size_usd else 0

        if best is None or net_usd > best["net_profit_usd"]:
            best = {
                "network": network,
                "strategy": kind,
                "route": [
                    {
                        "network": network,
                        "dex": h["dex"],
                        "pool": h["pool"],
                        "pair": list(h["pair_symbols"]),
                        "reserve_in": h["reserve_in"],
                        "reserve_out": h["reserve_out"],
                        "fee_bps": h["fee_bps"],
                    }
                    for h in hops
                ],
                "borrow_asset": start_sym,
                "borrow_amount": size_usd / start_price,
                "borrow_amount_usd": size_usd,
                "final_output": final_out / (10 ** start_decimals),
                "gross_profit_usd": gross_usd,
                "flash_fee_usd": flash_fee_usd,
                "haircut_usd": haircut_usd,
                "estimated_gas_units": gas_units,
                "estimated_gas_usd": gas_usd,
                "net_profit_usd": net_usd,
                "profit_bps": profit_bps,
                "eth_price_usd": eth_price,
                "gas_price_wei": gas_price_wei,
                "detected_at": time.time(),
            }
    if best is None:
        return None
    if best["net_profit_usd"] < settings.min_profit_usd:
        return None
    if best["profit_bps"] < settings.min_profit_bps:
        return None
    return best
