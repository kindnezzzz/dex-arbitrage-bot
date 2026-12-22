"""Wallet system tests: withdrawal recording rules and profit separation."""
import pytest
from fastapi.testclient import TestClient

from backend.api.main import app
from backend.database import repository
from backend.database.models import Withdrawal
from backend.database.session import init_db


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def _setup_db():
    init_db()
    from backend.database.session import get_session_factory
    db = get_session_factory()()
    db.query(Withdrawal).delete()
    db.commit()
    db.close()


def test_withdrawal_requires_tx_hash():
    _setup_db()
    with pytest.raises(ValueError):
        repository.record_withdrawal(tx_hash="", amount=10.0, recipient="0xabc", network_id=1)


def test_withdrawal_rejects_zero_amount():
    _setup_db()
    with pytest.raises(ValueError):
        repository.record_withdrawal(tx_hash="0xw1", amount=0, recipient="0xabc", network_id=1)
    with pytest.raises(ValueError):
        repository.record_withdrawal(tx_hash="0xw2", amount=-5, recipient="0xabc", network_id=1)


def test_withdrawal_rejects_missing_recipient():
    _setup_db()
    with pytest.raises(ValueError):
        repository.record_withdrawal(tx_hash="0xw3", amount=1.0, recipient="", network_id=1)


def test_withdrawal_hashes_are_unique_no_double_count():
    _setup_db()
    import sqlite3
    # unique constraint lives in the table; duplicate inserts must fail
    repository.record_withdrawal(tx_hash="0xuniq1", amount=1.0, recipient="0xabc", network_id=1)
    from backend.database.session import get_session_factory
    from backend.database.models import Withdrawal
    db = get_session_factory()()
    db.add(Withdrawal(tx_hash="0xuniq1", network_id=1, amount=1.0, recipient="0xabc"))
    with pytest.raises(Exception):
        db.commit()
    db.close()


def test_wallet_overview_separates_simulated_from_realized(client):
    _setup_db()
    r = client.get("/api/wallet/overview")
    assert r.status_code == 200
    body = r.json()
    # On a fresh database with no confirmed transactions, realized is 0.0 and
    # the response must not present simulation data as realized profit.
    assert body["realized_profit_usd"] == 0.0
    assert body["withdrawn_profit_usd"] == 0.0
    assert body["available_withdrawable_usd"] == 0.0


def test_withdrawal_endpoints_require_admin(client):
    r = client.post("/api/wallet/withdrawals", json={"tx_hash": "0xabc", "amount": 1, "recipient": "0xa", "network_id": 1})
    assert r.status_code in (401, 403, 503)


def test_wallet_balances_unconfigured_is_honest(client):
    _setup_db()
    r = client.get("/api/wallet/balances?network=base")
    assert r.status_code == 200
    body = r.json()
    assert body["configured"] is False
    assert body["tokens"] == []
    assert "No executor contract deployed" in body["note"]
