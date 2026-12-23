"""Paper executor: records what the bot WOULD have done, no real transactions.

For every opportunity that passes the bot's live filters, this writes one
paper execution: the exact borrow, route, outputs, flash-loan fee, execution
haircut and gas cost it would have carried on-chain. Rows are clearly
labeled status "paper" with a paper- reference hash (never a real tx hash),
so paper results can never be mistaken for executed trades or inflated into
real profit.
"""
import hashlib
import time
import uuid

from sqlalchemy import select

from backend.config.settings import get_settings
from backend.database import repository
from backend.database.models import Opportunity, Simulation, Transaction
from backend.database.session import get_session_factory

# In-process dedup: the same route cannot be paper-executed twice inside the
# cooldown, mirroring the fact that a real arb consumes the gap it trades.
_last_paper: dict[str, float] = {}


def _route_key(candidate: dict) -> str:
    legs = "|".join(f"{l['network']}:{l['dex']}:{l['pool']}:{l['pair'][0]}->{l['pair'][1]}"
                    for l in candidate["route"])
    return hashlib.sha256(f"{legs}".encode()).hexdigest()[:16]


def record_paper_execution(candidate: dict, network_slug: str) -> Transaction | None:
    """Record one paper execution for a candidate that passed the filters."""
    settings = get_settings()
    key = _route_key(candidate)
    now = time.time()
    last = _last_paper.get(key)
    if last and now - last < settings.paper_cooldown_minutes * 60:
        return None
    _last_paper[key] = now
    if len(_last_paper) > 500:
        cutoff = now - settings.paper_cooldown_minutes * 60
        for k in [k for k, v in _last_paper.items() if v < cutoff]:
            _last_paper.pop(k)

    db = get_session_factory()()
    try:
        opp = Opportunity(
            network_id=_network_id(db, network_slug),
            strategy=candidate["strategy"][:16],
            route=candidate["route"],
            borrow_asset_id=_borrow_asset_id(db, network_slug, candidate["borrow_asset"]),
            provider_id=None,
            borrow_amount=candidate["borrow_amount"],
            gross_profit_usd=candidate["gross_profit_usd"],
            net_profit_usd=candidate["net_profit_usd"],
            estimated_gas_usd=candidate["estimated_gas_usd"],
            status="simulated",
        )
        db.add(opp)
        db.flush()

        sim = Simulation(
            opportunity_id=opp.id,
            network_id=opp.network_id,
            borrow_amount=candidate["borrow_amount"],
            route=candidate["route"],
            expected_output=candidate["final_output"],
            estimated_gas=candidate["estimated_gas_units"],
            flash_loan_fee=candidate["flash_fee_usd"],
            expected_net_profit=candidate["net_profit_usd"],
            status="passed",
            failure_reason="",
        )
        db.add(sim)

        tx = Transaction(
            tx_hash=f"paper-{uuid.uuid4().hex[:12]}",
            network_id=opp.network_id,
            opportunity_id=opp.id,
            borrow_amount=candidate["borrow_amount"],
            flash_loan_fee=candidate["flash_fee_usd"],
            route={
                "strategy": candidate["strategy"],
                "legs": candidate["route"],
                "paper_mode": True,
                "borrow_asset": candidate["borrow_asset"],
                "borrow_amount_usd": candidate["borrow_amount_usd"],
                "haircut_usd": candidate["haircut_usd"],
                "gas_price_wei": candidate["gas_price_wei"],
                "eth_price_usd": candidate["eth_price_usd"],
                "profit_bps": candidate["profit_bps"],
                "note": "PAPER ONLY: no transaction was sent on-chain",
            },
            input_amount=candidate["borrow_amount"],
            final_output=candidate["final_output"],
            gas_used=candidate["estimated_gas_units"],
            gas_cost_usd=candidate["estimated_gas_usd"],
            net_profit_usd=candidate["net_profit_usd"],
            status="paper",
            failure_reason="",
        )
        db.add(tx)
        db.commit()
        db.refresh(tx)
        repository.log("info", "paper", "paper-execution-recorded",
                       f"{network_slug} {candidate['strategy']} "
                       f"net=${candidate['net_profit_usd']:.2f} borrow="
                       f"${candidate['borrow_amount_usd']:.0f}")
        return tx
    except Exception as exc:
        db.rollback()
        repository.log("error", "paper", "record-failed", f"{type(exc).__name__}: {exc}")
        return None
    finally:
        db.close()


def paper_summary() -> dict:
    """Profitability snapshot over recorded paper executions."""
    db = get_session_factory()()
    try:
        rows = list(db.execute(select(Transaction).where(Transaction.status == "paper")
                               .order_by(Transaction.created_at.desc())).scalars())
    finally:
        db.close()
    trades = len(rows)
    profits = [r.net_profit_usd for r in rows if r.net_profit_usd is not None]
    wins = [p for p in profits if p > 0]
    losses = [p for p in profits if p <= 0]
    total = sum(profits)
    day_ago = time.time() - 86400
    import datetime
    recent = [r for r in rows
              if r.created_at and r.created_at.timestamp() > day_ago]
    return {
        "paper_mode": True,
        "note": "Paper executions only: no transaction was ever sent on-chain. "
                "Prices, gas price and pool depth are live on-chain reads; the "
                "execution haircut models competition and latency and is configurable.",
        "trades": trades,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(len(wins) / trades, 4) if trades else None,
        "cumulative_net_usd": round(total, 4),
        "average_net_usd": round(total / trades, 4) if trades else None,
        "best_trade_usd": round(max(profits), 4) if profits else None,
        "worst_trade_usd": round(min(profits), 4) if profits else None,
        "last_24h": {
            "trades": len(recent),
            "net_usd": round(sum(r.net_profit_usd or 0 for r in recent), 4),
        },
        "latest": [
            {
                "tx_hash": r.tx_hash,
                "network": r.network_id,
                "net_profit_usd": r.net_profit_usd,
                "borrow_amount": r.borrow_amount,
                "gas_cost_usd": r.gas_cost_usd,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows[:20]
        ],
    }


def _borrow_asset_id(db, network_slug: str, symbol: str) -> int:
    """Resolve the borrow asset's registry row; create it only from a
    verified on-chain address (networks.py), never from a guess."""
    from backend.config.networks import NETWORKS
    from backend.database.models import Network, Token
    net = db.execute(select(Network).where(Network.slug == network_slug)).scalar_one_or_none()
    if net is None:
        raise ValueError(f"network {network_slug} not seeded")
    address = NETWORKS[network_slug]["tokens"].get(symbol)
    if not address:
        raise ValueError(f"{symbol} has no verified address on {network_slug}")
    row = db.execute(select(Token).where(Token.symbol == symbol, Token.network_id == net.id)).scalar_one_or_none()
    if row is None:
        row = Token(network_id=net.id, symbol=symbol, address=address,
                    decimals=NETWORKS[network_slug]["token_decimals"].get(symbol, 18),
                    allowlisted=True, verified=True)
        db.add(row)
        db.flush()
    return row.id


def _network_id(db, network_slug: str) -> int:
    from backend.database.models import Network
    row = db.execute(select(Network).where(Network.slug == network_slug)).scalar_one_or_none()
    if row is None:
        raise ValueError(f"network {network_slug} not seeded")
    return row.id
