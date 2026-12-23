"""Tests for dual-market price sampling and series building."""
from datetime import datetime, timedelta, timezone

from backend.scanner.prices import build_series, canonical_price


def _pool(s0, s1, r0, r1, dex="uniswap_v2"):
    return {"network": "base", "dex": dex, "pair_symbols": (s0, s1),
            "reserve0": r0, "reserve1": r1,
            "decimals": {"WETH": 18, "USDC": 6, "USDT": 6, "USDC_E": 6}}


def test_canonical_price_weth_usdc():
    # 10 WETH vs 30,000 USDC -> WETH = $3,000 regardless of orientation
    p, price = canonical_price(_pool("WETH", "USDC", 10 * 10**18, 30_000 * 10**6))
    assert (p, round(price, 2)) == ("WETH/USDC", 3000.00)
    p, price = canonical_price(_pool("USDC", "WETH", 30_000 * 10**6, 10 * 10**18))
    assert (p, round(price, 2)) == ("WETH/USDC", 3000.00)


def test_build_series_spread():
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    class R:
        pass
    rows = []
    for i, (b, a) in enumerate([(3000.0, 3001.0), (3000.5, 3000.5)]):
        r = R(); r.ts = now - timedelta(minutes=1 - i); r.pair = "WETH/USDC"; r.network = "base"; r.price = b; rows.append(r)
        r = R(); r.ts = now - timedelta(minutes=1 - i); r.pair = "WETH/USDC"; r.network = "arbitrum"; r.price = a; rows.append(r)
    out = build_series(rows, 60)
    assert out["pairs"] == ["WETH/USDC"]
    s = out["series"]["WETH/USDC"]
    assert len(s) == 2
    assert round(s[0]["spread_bps"], 2) == round((3001 - 3000) / 3000.5 * 10_000, 2)
    assert s[1]["spread_bps"] == 0.0
    assert out["latest"]["WETH/USDC"]["spread_abs"] == 0.0
