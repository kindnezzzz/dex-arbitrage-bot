"""Smoke tests: the API boots, health reports honestly, admin gates hold."""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:///./test.db")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("ADMIN_API_TOKEN", "test-token")

import pytest
from fastapi.testclient import TestClient

from backend.api.main import app
from backend.config.settings import get_settings


@pytest.fixture(scope="module")
def client():
    get_settings.cache_clear()
    with TestClient(app) as c:
        yield c


def test_health_ok(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["checks"]["database"] == "ok"
    assert body["checks"]["mode"] in ("simulation", "live")


def test_defaults_to_simulation(client):
    assert get_settings().execution_mode == "simulation"
    assert get_settings().live_trading_permitted is False


def test_admin_requires_token(client):
    r = client.post("/api/bot/mode", json={"mode": "live", "confirm": True})
    assert r.status_code in (401, 503)


def test_live_mode_refused_without_authorization(client):
    headers = {"X-Admin-Token": "test-token"}
    r = client.post("/api/bot/mode", json={"mode": "live", "confirm": True}, headers=headers)
    assert r.status_code == 409
    assert "LIVE_EXECUTION_AUTHORIZED" in r.json()["detail"]


def test_live_mode_refused_without_confirm(client):
    headers = {"X-Admin-Token": "test-token"}
    r = client.post("/api/bot/mode", json={"mode": "live"}, headers=headers)
    assert r.status_code == 428


def test_simulation_mode_switchable(client):
    headers = {"X-Admin-Token": "test-token"}
    r = client.post("/api/bot/mode", json={"mode": "simulation"}, headers=headers)
    assert r.status_code == 200
    assert r.json()["mode"] == "simulation"


def test_emergency_stop(client):
    headers = {"X-Admin-Token": "test-token"}
    r = client.post("/api/bot/emergency-stop", headers=headers)
    assert r.status_code == 200
    assert r.json()["kill_switch"] is True
    assert get_settings().execution_mode == "simulation"


def test_networks_have_distinct_token_tables():
    from backend.config.networks import NETWORKS

    assert NETWORKS["base"]["chain_id"] == 8453
    assert NETWORKS["arbitrum"]["chain_id"] == 42161
    assert NETWORKS["base"]["tokens"]["USDC"] != NETWORKS["arbitrum"]["tokens"]["USDC"]
    # Unverified assets stay out of the allowlist by being None.
    assert NETWORKS["base"]["tokens"]["USDT"] is None
