"""Paper-mode acceptance tests: the executor records, never trades."""
import pytest
from fastapi.testclient import TestClient

from backend.api.main import app
from backend.config.settings import get_settings
from backend.database import repository
from backend.database.session import init_db, get_session_factory
from backend.scanner.detector import _price_route, _symbol_prices
from backend.scanner.market import amount_out


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def _clean():
    init_db()
    db = get_session_factory()()
    from backend.database.models import Opportunity, Simulation, Transaction
    db.query(Transaction).filter(Transaction.status == "paper").delete()
    db.query(Simulation).delete()
    db.query(Opportunity).delete()
    db.commit()
    db.close()


def test_amount_out_matches_uniswap_v2_math():
    # 1000 in against 100000/100000 reserves, 0.3% fee: classic V2 numbers.
    assert amount_out(100_000, 100_000, 1_000, 30) == 987
    assert amount_out(0, 1, 1, 30) == 0


def _hops(reserve_in, reserve_out, fee_bps=30.0, sym=("WETH", "USDC")):
    return [
        {
            "network": "base", "dex": "dexA", "pool": "0xA",
            "pair_symbols": sym, "reserve_in": reserve_in, "reserve_out": reserve_out,
            "fee_bps": fee_bps, "decimals_in": 18, "decimals_out": 6,
        },
        {
            "network": "base", "dex": "dexB", "pool": "0xB",
            "pair_symbols": (sym[1], sym[0]), "reserve_in": reserve_out, "reserve_out": reserve_in,
            "fee_bps": fee_bps, "decimals_in": 6, "decimals_out": 18,
        },
    ]


def _settings():
    s = get_settings()
    return s


def test_detector_finds_profitable_two_dex_route():
    s = _settings()
    # Same pair, prices off by enough to beat 2x 0.3% fees + haircut.
    hops = _hops(reserve_in=1_000_000 * 10**18, reserve_out=2_000_000 * 10**6)  # dexA WETH=2000
    hops[1] = dict(hops[1], reserve_in=1_900_000 * 10**6, reserve_out=1_000_000 * 10**18)  # dexB buys WETH at 1.90
    best = _price_route("base", "two_dex", hops, _symbol_prices(2000.0), 2000.0, 1_000_000_000, s)
    assert best is not None
    assert best["net_profit_usd"] > 0
    assert best["borrow_amount_usd"] <= min(2000.0, 2008.0) * 1_000_000 * s.paper_max_depth_fraction


def test_detector_rejects_tight_spread():
    s = _settings()
    hops = _hops(reserve_in=1_000_000 * 10**18, reserve_out=2_000_000 * 10**6)
    hops[1] = dict(hops[1], reserve_in=2_000_000 * 10**6, reserve_out=1_000_200 * 10**18)
    assert _price_route("base", "two_dex", hops, _symbol_prices(2000.0), 2000.0, 1_000_000_000, s) is None


def test_paper_execution_recorded_with_paper_label(client):
    _clean()
    from backend.execution.paper import record_paper_execution
    candidate = {
        "network": "base",
        "strategy": "two_dex",
        "route": [{"network": "base", "dex": "aerodrome", "pool": "0xcdac",
                   "pair": ["WETH", "USDC"], "reserve_in": 1, "reserve_out": 1, "fee_bps": 30}],
        "borrow_asset": "WETH",
        "borrow_amount": 0.5,
        "borrow_amount_usd": 1000.0,
        "final_output": 1000.7,
        "gross_profit_usd": 0.7,
        "flash_fee_usd": 0.5,
        "haircut_usd": 0.35,
        "estimated_gas_units": 550_000,
        "estimated_gas_usd": 0.9,
        "net_profit_usd": 0.05,
        "profit_bps": 0.5,
        "eth_price_usd": 2000.0,
        "gas_price_wei": 1_000_000_000,
    }
    tx = record_paper_execution(candidate, "base")
    assert tx is not None
    assert tx.status == "paper"
    assert tx.tx_hash.startswith("paper-")
    # Cooldown: the same route cannot paper-execute twice in a row.
    assert record_paper_execution(candidate, "base") is None

    r = client.get("/api/paper/summary")
    assert r.status_code == 200
    body = r.json()
    assert body["trades"] >= 1
    assert body["paper_mode"] is True
    assert "no transaction was ever sent" in body["note"]


def test_live_gates_untouched(client):
    # Paper mode must not open any live gate.
    s = _settings()
    assert s.execution_mode != "live" or not s.live_execution_authorized
    assert client.get("/api/health").status_code == 200
