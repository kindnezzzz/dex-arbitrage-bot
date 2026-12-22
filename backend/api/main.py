"""FastAPI application: health, status, dashboard, settings and bot controls.

The API never exposes the private key or any secret, and never reports
simulated profit as realized profit.
"""
import os
import threading
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy import text

from backend.api import auth
from backend.config.networks import NETWORKS
from backend.config.settings import get_settings
from backend.database import repository
from backend.database.session import get_db, get_engine, init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    settings = get_settings()
    if settings.scanner_inprocess:
        def _run_scanner() -> None:
            from backend.scanner.worker import ScannerWorker

            ScannerWorker().run_forever()

        threading.Thread(target=_run_scanner, name="scanner-inprocess", daemon=True).start()
        repository.log("info", "api", "startup", "scanner started in-process (SCANNER_INPROCESS=true)")
    repository.log("info", "api", "startup", f"mode={get_settings().execution_mode}")
    yield
    repository.log("info", "api", "shutdown")


app = FastAPI(title="DEX Arbitrage Bot API", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


def _heartbeat(name: str) -> dict:
    age = repository.heartbeat_age_seconds(name)
    settings = get_settings()
    healthy = age is not None and age <= settings.heartbeat_max_age_seconds
    return {"worker": name, "healthy": healthy, "age_seconds": None if age is None else round(age, 1)}


@app.get("/api/health")
def health():
    """Uptime-robot-facing health endpoint."""
    settings = get_settings()
    checks: dict = {"mode": settings.execution_mode, "kill_switch": settings.kill_switch}
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as exc:  # noqa: BLE001
        checks["database"] = f"error: {type(exc).__name__}"
        raise HTTPException(status_code=503, detail=checks) from exc
    try:
        import redis

        client = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=2)
        client.ping()
        checks["redis"] = "ok"
    except Exception as exc:  # noqa: BLE001
        checks["redis"] = f"error: {type(exc).__name__}"
    checks["workers"] = [_heartbeat("scanner"), _heartbeat("execution")]
    return {"status": "ok", "checks": checks}


@app.get("/api/status")
def status_view():
    settings = get_settings()
    return {
        "app": settings.app_name,
        "environment": settings.environment,
        "mode": settings.execution_mode,
        "live_permitted": settings.live_trading_permitted,
        "kill_switch": settings.kill_switch,
        "networks": [{"slug": slug, "chain_id": cfg["chain_id"], "name": cfg["name"]} for slug, cfg in NETWORKS.items()],
        "admin_enabled": auth.admin_enabled(),
    }


@app.get("/api/dashboard/overview")
def overview():
    return {
        "counts": repository.counts(),
        "realized_profit_usd": repository.realized_profit_usd(),
        "mode": get_settings().execution_mode,
    }


@app.get("/api/logs")
def logs(limit: int = 50):
    return [
        {
            "level": row.level,
            "component": row.component,
            "event": row.event,
            "detail": row.detail,
            "created_at": row.created_at.isoformat(),
        }
        for row in repository.recent_logs(limit)
    ]


@app.get("/api/opportunities")
def opportunities(limit: int = 100):
    from sqlalchemy import select

    from backend.database.models import Opportunity

    db = next(get_db())
    rows = list(db.execute(select(Opportunity).order_by(Opportunity.detected_at.desc()).limit(limit)).scalars())
    return [
        {
            "id": r.id,
            "network_id": r.network_id,
            "strategy": r.strategy,
            "route": r.route,
            "borrow_amount": r.borrow_amount,
            "net_profit_usd": r.net_profit_usd,
            "status": r.status,
            "detected_at": r.detected_at.isoformat(),
        }
        for r in rows
    ]


@app.get("/api/transactions")
def transactions(limit: int = 100):
    from sqlalchemy import select

    from backend.database.models import Transaction

    db = next(get_db())
    rows = list(db.execute(select(Transaction).order_by(Transaction.created_at.desc()).limit(limit)).scalars())
    return [
        {
            "tx_hash": r.tx_hash,
            "status": r.status,
            "borrow_amount": r.borrow_amount,
            "net_profit_usd": r.net_profit_usd,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


# ----------------------------- admin controls -----------------------------

class ModeChange(BaseModel):
    mode: str  # "simulation" | "live"
    confirm: bool = False


@app.post("/api/bot/mode")
def set_mode(payload: ModeChange, admin: str = Depends(auth.require_admin)):
    settings = get_settings()
    if payload.mode not in ("simulation", "live"):
        raise HTTPException(status_code=422, detail="mode must be 'simulation' or 'live'")
    if payload.mode == "live":
        if not payload.confirm:
            raise HTTPException(status_code=428, detail="Live trading requires confirm=true")
        if not settings.live_execution_authorized:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Live trading is not authorized on this deployment. "
                    "Set LIVE_EXECUTION_AUTHORIZED=true only after simulation results justify it."
                ),
            )
    settings.execution_mode = payload.mode
    repository.audit("bot.mode", actor=admin, detail=f"mode={payload.mode}")
    repository.log("warning" if payload.mode == "live" else "info", "api", "mode-change", f"mode={payload.mode}")
    return {"mode": payload.mode}


@app.post("/api/bot/emergency-stop")
def emergency_stop(admin: str = Depends(auth.require_admin)):
    settings = get_settings()
    settings.kill_switch = True
    settings.execution_mode = "simulation"
    repository.audit("bot.emergency_stop", actor=admin, detail="kill_switch=true, mode reverted to simulation")
    repository.log("warning", "api", "emergency-stop", "kill switch engaged")
    return {"kill_switch": True, "mode": "simulation"}


class SettingUpdate(BaseModel):
    min_profit_usd: float | None = None
    min_profit_bps: float | None = None
    max_borrow_usd: float | None = None
    max_gas_cost_usd: float | None = None
    max_slippage_bps: int | None = None
    max_price_impact_bps: int | None = None
    min_pool_liquidity_usd: float | None = None
    route_depth: int | None = None


@app.put("/api/settings")
def update_settings(payload: SettingUpdate, admin: str = Depends(auth.require_admin)):
    settings = get_settings()
    changes = {}
    for field, value in payload.model_dump(exclude_none=True).items():
        setattr(settings, field, value)
        changes[field] = value
    if changes:
        repository.audit("settings.update", actor=admin, detail=str(changes))
    return changes


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
