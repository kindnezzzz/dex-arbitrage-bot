"""Dual-market price sampling for the Base vs Arbitrum spread chart.

Every sample is a reserve ratio read from a verified live pool this tick.
Nothing here is cached, scraped or invented; pools that did not verify are
already dropped upstream by market.resolve_pools.
"""
from datetime import datetime, timedelta, timezone

from backend.database.session import get_session_factory
from backend.database.models import PriceSample

STABLES = {"USDC", "USDT", "USDC_E"}


def canonical_price(pool: dict) -> tuple[str, float] | None:
    """(pair_name, price) with the stable side as quote, or None.

    price = units of quote per 1 unit of base, straight from reserves.
    """
    s0, s1 = pool["pair_symbols"]
    dec = pool["decimals"]
    r0 = pool["reserve0"] / (10 ** dec.get(s0, 18))
    r1 = pool["reserve1"] / (10 ** dec.get(s1, 18))
    if r0 <= 0:
        return None
    p0_in_1 = r1 / r0  # price of sym0 expressed in sym1
    if s1 in STABLES and s0 not in STABLES:
        return f"{s0}/{s1}", p0_in_1
    if s0 in STABLES and s1 not in STABLES:
        return f"{s1}/{s0}", 1.0 / p0_in_1 if p0_in_1 > 0 else None
    if s0 in STABLES and s1 in STABLES:
        return f"{s0}/{s1}", p0_in_1
    # Non-stable pairs (WETH/LINK, WETH/CBBTC, ...): quote the alphabetically
    # later symbol, so the same pool maps to the same canonical pair on every
    # tick and on both networks (deterministic, no stable anchor needed).
    if s1 > s0:
        return f"{s0}/{s1}", p0_in_1 if p0_in_1 > 0 else None
    return f"{s1}/{s0}", (r0 / r1) if r1 > 0 else None


def record_samples(network: str, pools: list[dict]) -> int:
    """Persist one row per (pool) mid-price for this tick."""
    rows = []
    now = datetime.now(timezone.utc)
    for pool in pools:
        got = canonical_price(pool)
        if not got:
            continue
        pair, price = got
        rows.append(PriceSample(ts=now, network=network, pair=pair,
                                dex=pool["dex"], price=price))
    if not rows:
        return 0
    db = get_session_factory()()
    try:
        db.add_all(rows)
        db.commit()
    finally:
        db.close()
    return len(rows)


def prune(older_than_hours: float = 24.0) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=older_than_hours)
    db = get_session_factory()()
    try:
        n = db.query(PriceSample).filter(PriceSample.ts < cutoff).delete()
        db.commit()
        return n
    finally:
        db.close()


def _median(vals: list[float]) -> float:
    vs = sorted(vals)
    n = len(vs)
    return vs[n // 2] if n % 2 else (vs[n // 2 - 1] + vs[n // 2]) / 2


def build_series(rows: list, minutes: int) -> dict:
    """rows: PriceSample-like (ts, network, pair, price).

    Buckets to one minute (both chains are scanned inside the same tick),
    median across each network's pools, then joins Base and Arbitrum into a
    spread series: spread = arbitrum - base, also in bps of the mid.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    buckets: dict[tuple, dict[str, list[float]]] = {}
    pairs: set[str] = set()
    for r in rows:
        if r.ts < cutoff:
            continue
        key = (r.pair, r.ts.replace(second=0, microsecond=0))
        slots = buckets.setdefault(key, {})
        slots.setdefault(r.network, []).append(r.price)
        pairs.add(r.pair)

    series: dict[str, list] = {}
    for (pair, minute), slots in buckets.items():
        base_v = _median(slots["base"]) if slots.get("base") else None
        arb_v = _median(slots["arbitrum"]) if slots.get("arbitrum") else None
        if base_v is None and arb_v is None:
            continue
        if base_v and arb_v:
            mid = (base_v + arb_v) / 2
            spread_abs = arb_v - base_v
            spread_bps = spread_abs / mid * 10_000 if mid else 0.0
        else:
            spread_abs = spread_bps = None
        series.setdefault(pair, []).append({
            "t": minute.strftime("%H:%M"),
            "ts": minute.isoformat(),
            "base": base_v, "arbitrum": arb_v,
            "spread_abs": spread_abs, "spread_bps": spread_bps,
        })
    for p in series:
        series[p].sort(key=lambda x: x["ts"])
    latest: dict[str, dict] = {}
    for p, rows_p in series.items():
        last = rows_p[-1]
        latest[p] = {"base": last["base"], "arbitrum": last["arbitrum"],
                     "spread_abs": last["spread_abs"], "spread_bps": last["spread_bps"],
                     "t": last["t"]}
    return {"series": series, "latest": latest, "pairs": sorted(pairs)}
