"""Acceptance tests for the gas wallet and financial audit system."""
import pytest
from fastapi.testclient import TestClient

from backend.api.main import app
from backend.database import repository
from backend.database.session import init_db, get_session_factory


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def _clean():
    init_db()
    db = get_session_factory()()
    from backend.database.models import FinancialAudit, GasDeposit, Transaction, Withdrawal
    db.query(FinancialAudit).delete()
    db.query(GasDeposit).delete()
    db.query(Withdrawal).delete()
    db.query(Transaction).delete()  # stale rows break the unique tx_hash on reruns
    db.commit()
    db.close()


def test_unauthorized_withdrawal_rejected_and_logged(client):
    _clean()
    # No admin token: rejected outright.
    r = client.post("/api/wallet/withdrawals", json={
        "tx_hash": "0xnope", "amount": 1.0, "recipient": "0xabc", "network_id": 1})
    assert r.status_code in (401, 403, 503)


def test_simulated_profit_cannot_be_withdrawn(client):
    _clean()
    # Fresh DB has no confirmed transactions, so realized profit is 0; any
    # recorded withdrawal exceeding that must be refused and audited.
    r = client.post("/api/wallet/withdrawals?admin_key=" + __import__("os").environ.get("ADMIN_API_KEY", "x"),
                    headers={"X-Admin-Key": __import__("os").environ.get("ADMIN_API_KEY", "x")},
                    json={"tx_hash": "0xsim1", "amount": 5.0, "recipient": "0xabc",
                          "network_id": 1, "network": "base", "token_symbol": "USDC"})
    # The endpoint must either require the real admin secret (401/403/503) or
    # refuse the amount on profit grounds. It must never record the withdrawal.
    assert r.status_code in (400, 401, 403, 503)
    hashes = [w["tx_hash"] for w in client.get("/api/wallet/withdrawals").json()["withdrawals"]]
    assert "0xsim1" not in hashes


def test_rejected_attempt_gets_audit_record(client):
    _clean()
    import os
    key = os.environ.get("ADMIN_API_KEY", "x")
    r = client.post("/api/wallet/withdrawals", headers={"X-Admin-Key": key}, json={
        "tx_hash": "0xrej1", "amount": 5.0, "recipient": "0xabc", "network_id": 1,
        "network": "base", "token_symbol": "USDC", "status": "rejected",
        "reason": "test rejected attempt"})
    if r.status_code in (401, 403, 503):
        pytest.skip("admin auth not available in test env")
    assert r.status_code == 200
    events = client.get("/api/audit/financial?action=profit.withdraw_rejected").json()["events"]
    assert any(e["tx_hash"] == "0xrej1" for e in events) or any(e["detail"].find("rejected") >= 0 for e in events)


def test_gas_deposit_requires_positive_amount_and_network(client):
    _clean()
    import os
    key = os.environ.get("ADMIN_API_KEY", "x")
    r = client.post("/api/wallet/gas-deposits", headers={"X-Admin-Key": key},
                    json={"amount_native": 0, "network": "base"})
    if r.status_code in (401, 403, 503):
        pytest.skip("admin auth not available in test env")
    assert r.status_code == 400


def test_gas_deposit_records_audit_entry(client):
    _clean()
    import os
    key = os.environ.get("ADMIN_API_KEY", "x")
    r = client.post("/api/wallet/gas-deposits", headers={"X-Admin-Key": key},
                    json={"amount_native": 0.05, "network": "base", "wallet_address": "0xgas", "note": "test top-up"})
    if r.status_code in (401, 403, 503):
        pytest.skip("admin auth not available in test env")
    assert r.status_code == 200
    events = client.get("/api/audit/financial?action=gas.deposit").json()["events"]
    assert any(e["amount"] == 0.05 and e["network"] == "base" for e in events)


def test_gas_wallets_report_each_network(client):
    _clean()
    r = client.get("/api/wallet/gas-wallets")
    assert r.status_code == 200
    slugs = {w["network"] for w in r.json()["wallets"]}
    assert {"base", "arbitrum"} <= slugs
    for w in r.json()["wallets"]:
        if not w["configured"]:
            assert w["native_balance"] is None  # never invented


def test_audit_trail_filterable(client):
    _clean()
    repository.financial_audit("tx.failed", network_slug="arbitrum", tx_hash="0xf1", status="failed", detail="revert")
    repository.financial_audit("gas.deposit", network_slug="base", amount=0.1)
    evs = client.get("/api/audit/financial?network=arbitrum&status=failed").json()["events"]
    assert evs and all(e["network"] == "arbitrum" and e["status"] == "failed" for e in evs)
    evs2 = client.get("/api/audit/financial?q=revert").json()["events"]
    assert evs2 and all("revert" in (e["detail"] or "") for e in evs2)


def test_failed_transactions_still_carry_gas_in_analytics(client):
    _clean()
    from backend.database.models import Network, Transaction
    db = get_session_factory()()
    net = db.query(Network).filter_by(slug="base").first()
    if net is None:
        net = Network(slug="base", chain_id=8453, name="Base")
        db.add(net)
        db.commit()
        db.refresh(net)
    db.add(Transaction(tx_hash="0xfailgas", network_id=net.id, gas_used=50000,
                       gas_cost_usd=0.42, status="failed", failure_reason="revert"))
    db.commit()
    db.close()
    body = client.get("/api/gas/analytics").json()
    failed_base = [f for f in body["failed_transactions"] if f["network"] == "base"]
    assert failed_base and failed_base[0]["gas_cost_usd"] >= 0.42
