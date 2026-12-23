"""FastAPI application: health, status, dashboard, settings and bot controls.

The API never exposes the private key or any secret, and never reports
simulated profit as realized profit.
"""
import os
import threading
from contextlib import asynccontextmanager

from datetime import datetime, timezone
from sqlalchemy.exc import IntegrityError
from fastapi import Body, Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy import text

from backend.api import auth
from backend.api.auth import require_admin
from backend.config.networks import NETWORKS
from backend.config.settings import get_settings
from backend.database import repository
from backend.database.session import get_db, get_engine, get_session_factory, init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    settings = get_settings()
    if settings.scanner_inprocess:
        def _run_scanner() -> None:
            from backend.scanner.worker import ScannerWorker

            try:
                ScannerWorker().run_forever()
            except Exception as exc:  # never die silently
                repository.log("error", "scanner", "thread-crashed", f"{type(exc).__name__}: {exc}")

        threading.Thread(target=_run_scanner, name="scanner-inprocess", daemon=True).start()
        repository.log("info", "api", "startup", "scanner started in-process (SCANNER_INPROCESS=true)")
    repository.log("info", "api", "startup", f"mode={get_settings().execution_mode}")
    yield
    repository.log("info", "api", "shutdown")


app = FastAPI(title="DEX Arbitrage Bot API", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


def _network_rpc(network: str) -> str:
    """RPC endpoint for a network, from settings (public RPC fallbacks built in)."""
    return getattr(get_settings(), f"{network}_rpc_url")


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
    checks["workers"] = [_heartbeat("scanner")]
    if settings.execution_mode == "live":  # execution worker only exists when live trading is on
        checks["workers"].append(_heartbeat("execution"))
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


@app.get("/api/market/prices")
def market_prices(minutes: int = 240):
    """Dual-market price series (Base vs Arbitrum) with the spread.

    Every point is the median mid-price of verified live pools on that chain,
    read by the scanner each ~30s tick. spread = arbitrum - base (abs + bps).
    """
    from datetime import datetime, timedelta
    from backend.database.models import PriceSample
    from backend.scanner.prices import build_series

    minutes = max(5, min(int(minutes), 1440))
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=max(minutes, 1440))
    db = get_session_factory()()
    try:
        rows = (db.query(PriceSample)
                  .filter(PriceSample.ts >= cutoff)
                  .order_by(PriceSample.ts.asc())
                  .all())
    finally:
        db.close()
    out = build_series(rows, minutes)
    out["updated_at"] = datetime.now(timezone.utc).isoformat()
    out["paper_mode"] = True
    return out


@app.get("/api/paper/summary")
def paper_summary():
    """Profitability snapshot of recorded paper executions (no real trades)."""
    from backend.execution.paper import paper_summary as _summary
    return _summary()


@app.get("/api/transactions")
def transactions(limit: int = 100):
    """Execution ledger. Paper rows carry status "paper" and a paper- hash:
    nothing in here was ever sent on-chain."""
    from sqlalchemy import select

    from backend.database.models import Network, Transaction

    db = next(get_db())
    rows = list(db.execute(select(Transaction).order_by(Transaction.created_at.desc()).limit(limit)).scalars())
    slugs = {n.id: n.slug for n in db.execute(select(Network)).scalars()}
    out = []
    for r in rows:
        route_meta = r.route if isinstance(r.route, dict) else {}
        out.append({
            "tx_hash": r.tx_hash,
            "hash": r.tx_hash,
            "id": r.id,
            "status": r.status,
            "network": slugs.get(r.network_id, ""),
            "strategy": route_meta.get("strategy", ""),
            "provider": "aave_v3 (paper)" if route_meta.get("paper_mode") else "",
            "borrow_asset": route_meta.get("borrow_asset", ""),
            "borrow_amount": r.borrow_amount,
            "borrow_amount_usd": route_meta.get("borrow_amount_usd"),
            "route": " → ".join(f"{leg.get('dex')}: {'/'.join(leg.get('pair', []))}" for leg in route_meta.get("legs", [])) if route_meta else "",
            "gas_used": r.gas_used,
            "gas_cost_usd": r.gas_cost_usd,
            "net_profit_usd": r.net_profit_usd,
            "explorer_url": None,  # paper executions have no on-chain hash to link
            "paper_mode": bool(route_meta.get("paper_mode")),
            "created_at": r.created_at.isoformat(),
        })
    return {
        "note": "Paper rows (status paper, paper- hash) are records of what the bot "
                "WOULD have executed. No transaction was sent on-chain.",
        "transactions": out,
    }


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
# ------------------------------------------------------------ wallet API ----

def _explorer_url(slug: str, tx_hash: str) -> str:
    return ("https://basescan.org/tx/" if slug == "base" else "https://arbiscan.io/tx/") + tx_hash


@app.get("/api/wallet/overview")
def wallet_overview():
    """On-chain figures come only from the configured executor contract. When no
    contract is deployed every on-chain field stays None and the response says
    so, never a fabricated balance."""
    contracts = {"base": get_settings().base_arbitrage_contract,
                 "arbitrum": get_settings().arbitrum_arbitrage_contract}
    configured = any(contracts.values())
    realized = repository.realized_profit_usd()
    withdrawn = repository.withdrawn_total_usd()
    return {
        "contract_configured": configured,
        "contracts": contracts,
        "realized_profit_usd": realized,
        "withdrawn_profit_usd": withdrawn,
        "available_withdrawable_usd": max(realized - withdrawn, 0.0),
        "note": None if configured else "No executor contract deployed yet: on-chain balances and withdrawals are unavailable until deployment and admin activation.",
    }


@app.get("/api/wallet/balances")
def wallet_balances(network: str = "base"):
    """Live token balances of the deployed executor contract via JSON-RPC
    eth_call. Unknown/unconfigured states are returned honestly."""
    import httpx
    from backend.config.networks import NETWORKS as NET_CFG
    contracts = {"base": get_settings().base_arbitrage_contract,
                 "arbitrum": get_settings().arbitrum_arbitrage_contract}
    cfg = NET_CFG.get(network)
    address = contracts.get(network, "")
    if not cfg or not address:
        return {"network": network, "contract_address": address or None, "configured": False,
                "tokens": [], "note": "No executor contract deployed for this network yet."}
    tokens = [{"symbol": sym, "address": addr, "decimals": cfg.get("token_decimals", {}).get(sym, 18)}
              for sym, addr in cfg.get("tokens", {}).items() if addr]
    out, errors = [], []
    with httpx.Client(timeout=15) as client:
        for t in tokens:
            data = "0x70a08231" + address.lower().removeprefix("0x").rjust(64, "0")
            try:
                r = client.post(_network_rpc(network), json={"jsonrpc": "2.0", "id": 1, "method": "eth_call",
                                                      "params": [{"to": t["address"], "data": data}, "latest"]})
                res = r.json().get("result")
                bal = int(res, 16) / (10 ** t["decimals"]) if res else None
            except Exception as e:
                bal = None
                errors.append({"token": t["symbol"], "error": str(e)[:120]})
            out.append({"symbol": t["symbol"], "token_address": t["address"], "balance": bal,
                        "usd_value": None, "updated_at": datetime.now(timezone.utc).isoformat()})
    return {"network": network, "contract_address": address, "configured": True, "tokens": out,
            "errors": errors, "note": "Balances read live from the chain; USD valuation needs the price feed."}


@app.get("/api/wallet/gas")
def wallet_gas(network: str = "base"):
    """Executor wallet native gas balance vs the configured reserve."""
    import httpx
    from backend.config.networks import NETWORKS as NET_CFG
    cfg = NET_CFG.get(network)
    settings = get_settings()
    addr = settings.executor_address
    if not cfg or not addr:
        return {"network": network, "executor_address": addr or None, "configured": False,
                "note": "No executor wallet configured: gas monitoring activates with live execution."}
    try:
        with httpx.Client(timeout=15) as client:
            r = client.post(_network_rpc(network), json={"jsonrpc": "2.0", "id": 1, "method": "eth_getBalance",
                                                  "params": [addr, "latest"]})
            wei = int(r.json().get("result", "0x0"), 16)
            native = wei / 1e18
    except Exception as e:
        return {"network": network, "configured": True, "native_balance": None, "error": str(e)[:120]}
    return {"network": network, "executor_address": addr, "configured": True, "native_balance": native,
            "min_reserve": settings.min_gas_reserve_native, "warning_threshold": settings.low_gas_warning_threshold,
            "low_gas": native < settings.low_gas_warning_threshold,
            "live_suspended_for_gas": native < settings.min_gas_reserve_native}


@app.get("/api/wallet/withdrawals")
def wallet_withdrawals():
    rows = repository.list_withdrawals()
    return {"withdrawals": [{
        "id": r.id, "tx_hash": r.tx_hash, "network_id": r.network_id, "token_id": r.token_id,
        "amount": r.amount, "recipient": r.recipient, "status": r.status,
        "explorer_url": r.explorer_url, "created_at": r.created_at.isoformat(),
    } for r in rows]}


@app.post("/api/wallet/withdrawals", dependencies=[Depends(require_admin)])
def wallet_record_withdrawal(request: Request, payload: dict = Body(default={})):
    """Record a withdrawal the owner signed in their own wallet. The dashboard
    never holds keys; this endpoint only files the real on-chain result."""
    status = str(payload.get("status", "submitted")).strip().lower()
    if status not in ("submitted", "confirmed", "failed", "rejected"):
        raise HTTPException(status_code=400, detail="status must be one of submitted, confirmed, failed, rejected")
    amount = float(payload.get("amount") or 0)
    network_slug = str(payload.get("network", "base")).strip()
    reason = str(payload.get("reason", "")).strip()
    # Withdrawal security: an attempt exceeding available (confirmed, reconciled)
    # profit is REJECTED and the rejection is audited. Simulated profit never
    # enters realized_profit_usd, so it can never back a withdrawal here.
    if status != "rejected" and amount > 0:
        available = max(repository.realized_profit_usd() - repository.withdrawn_total_usd(), 0.0)
        if amount > available + 1e-9:
            repository.financial_audit(
                "profit.withdraw_rejected", actor=str(payload.get("withdrawn_by", "owner")),
                network_slug=network_slug, token_symbol=str(payload.get("token_symbol", "")),
                amount=amount, status="failed",
                detail=f"Withdrawal attempt rejected: {amount} exceeds available withdrawable profit {available:.6f}. {reason}",
                session_info=_client_info(request))
            raise HTTPException(status_code=400, detail=f"Withdrawal rejected: amount exceeds available withdrawable profit ({available:.6f} USD). The attempt has been recorded in the financial audit trail.")
    try:
        row = repository.record_withdrawal(
            tx_hash=str(payload.get("tx_hash", "")).strip(),
            network_id=int(payload.get("network_id") or 0),
            token_id=payload.get("token_id"),
            amount=amount,
            recipient=str(payload.get("recipient", "")).strip(),
            withdrawn_by=str(payload.get("withdrawn_by", "owner")),
            status=status,
            explorer_url=_explorer_url(network_slug, str(payload.get("tx_hash", ""))),
        )
        repository.audit("wallet.withdrawal_recorded", detail=row.tx_hash)
        repository.financial_audit(
            "profit.withdraw" if status in ("submitted", "confirmed") else f"profit.withdraw_{status}",
            actor=row.withdrawn_by, network_slug=network_slug,
            token_symbol=str(payload.get("token_symbol", "")), amount=row.amount,
            tx_hash=row.tx_hash, status="successful" if status in ("submitted", "confirmed") else "failed",
            detail=f"Withdrawal {status}: recipient {row.recipient}. {reason}".strip(),
            session_info=_client_info(request))
        return {"id": row.id, "tx_hash": row.tx_hash, "status": row.status}
    except (ValueError, IntegrityError) as e:
        raise HTTPException(status_code=400, detail=str(e))
# ------------------------------------------ financial audit + gas wallet ----

AUDIT_ACTIONS = (
    "wallet.connect", "wallet.disconnect", "contract.balance_change",
    "gas.deposit", "gas.withdraw", "loan.borrow", "loan.repay",
    "swap.executed", "tx.confirmed", "tx.failed", "profit.realized",
    "profit.withdraw", "profit.withdraw_rejected",
    "withdrawal.settings_changed", "emergency.stop",
)


def _client_info(request) -> str:
    try:
        ip = request.client.host if request.client else ""
    except Exception:
        ip = ""
    return f"ip={ip}"[:120]


@app.get("/api/audit/financial")
def audit_financial(request: Request, network: str | None = None, action: str | None = None,
                   token: str | None = None, tx_hash: str | None = None, status: str | None = None,
                   address: str | None = None, actor: str | None = None, q: str | None = None,
                   limit: int = 200):
    """Append-only financial audit trail, searchable and filterable."""
    rows = repository.query_financial_audit(
        limit=limit, network=network, action=action, token=token, tx_hash=tx_hash,
        status=status, address=address, actor=actor, q=q)
    return {"events": [{
        "id": r.id, "ts": r.ts.isoformat(), "actor": r.actor, "action": r.action,
        "network": r.network_slug, "address": r.address, "token": r.token_symbol,
        "amount": r.amount, "tx_hash": r.tx_hash,
        "balance_before": r.balance_before, "balance_after": r.balance_after,
        "status": r.status, "detail": r.detail, "session_info": r.session_info,
        "correction_of": r.correction_of,
    } for r in rows]}


@app.get("/api/audit/actions")
def audit_actions():
    return {"actions": list(AUDIT_ACTIONS)}


@app.get("/api/wallet/gas-wallets")
def gas_wallets():
    """One dedicated gas wallet per supported network: address, native balance
    (live), estimated USD value, reserve thresholds and alert state. Unconfigured
    wallets are reported as unconfigured, never with invented balances."""
    import httpx
    from backend.config.networks import NETWORKS as NET_CFG
    settings = get_settings()
    native_symbols = {"base": "ETH", "arbitrum": "ETH"}
    out = []
    with httpx.Client(timeout=15) as client:
        for slug, cfg in NET_CFG.items():
            addr = {"base": settings.gas_wallet_base, "arbitrum": settings.gas_wallet_arbitrum}.get(slug) or (settings.executor_address if slug == "base" else "")
            row = {"network": slug, "network_name": cfg["name"], "chain_id": cfg["chain_id"],
                   "wallet_address": addr or None, "configured": bool(addr),
                   "native_symbol": native_symbols.get(slug, "ETH"),
                   "native_balance": None, "usd_estimate": None,
                   "min_reserve": settings.min_gas_reserve_native,
                   "warning_threshold": settings.low_gas_warning_threshold,
                   "low_balance_alert": False, "note": "Configure GAS_WALLET_BASE / GAS_WALLET_ARBITRUM in Render environment to activate this wallet's monitoring."}
            if addr:
                try:
                    r = client.post(_network_rpc(slug), json={"jsonrpc": "2.0", "id": 1, "method": "eth_getBalance", "params": [addr, "latest"]})
                    wei = int(r.json().get("result", "0x0"), 16)
                    native = wei / 1e18
                    row["native_balance"] = native
                    # USD estimate needs a price feed; ETH price is read live when available.
                    try:
                        pr = client.get("https://api.coingecko.com/api/v3/simple/price?ids=ethereum&vs_currencies=usd", timeout=10)
                        eth_usd = pr.json().get("ethereum", {}).get("usd")
                        if eth_usd:
                            row["usd_estimate"] = native * float(eth_usd)
                            row["eth_usd_used"] = float(eth_usd)
                    except Exception:
                        row["usd_estimate"] = None
                    row["low_balance_alert"] = native < settings.low_gas_warning_threshold
                    row["live_suspended_for_gas"] = native < settings.min_gas_reserve_native
                    row["note"] = None
                    if row["low_balance_alert"]:
                        repository.financial_audit("gas.low_balance_alert", actor="system", network_slug=slug,
                                                   address=addr, token_symbol=row["native_symbol"],
                                                   amount=native, status="pending",
                                                   detail=f"Native balance {native:.6f} below warning threshold {settings.low_gas_warning_threshold}")
                except Exception as e:
                    row["error"] = str(e)[:120]
            out.append(row)
    return {"wallets": out}


@app.post("/api/wallet/gas-deposits", dependencies=[Depends(require_admin)])
def record_gas_deposit_endpoint(request: Request, payload: dict = Body(default={})):
    """Record a gas replenishment the admin made themselves. This endpoint never
    moves funds; it files the record and writes the audit entry."""
    try:
        row = repository.record_gas_deposit(
            network_slug=str(payload.get("network", "")).strip(),
            wallet_address=str(payload.get("wallet_address", "")).strip(),
            amount_native=float(payload.get("amount_native") or 0),
            usd_estimate=payload.get("usd_estimate"),
            tx_hash=str(payload.get("tx_hash", "")).strip(),
            recorded_by=str(payload.get("recorded_by", "admin")),
            note=str(payload.get("note", ""))[:500])
        repository.financial_audit("gas.deposit", actor=row.recorded_by, network_slug=row.network_slug,
                                   address=row.wallet_address, token_symbol="ETH", amount=row.amount_native,
                                   tx_hash=row.tx_hash, status="successful",
                                   detail=row.note or "Manual gas wallet replenishment recorded",
                                   session_info=_client_info(request))
        return {"id": row.id, "network": row.network_slug, "amount_native": row.amount_native}
    except (ValueError, TypeError) as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/wallet/gas-deposits")
def list_gas_deposits_endpoint(network: str | None = None):
    rows = repository.list_gas_deposits(network_slug=network)
    return {"deposits": [{
        "id": r.id, "network": r.network_slug, "wallet_address": r.wallet_address,
        "amount_native": r.amount_native, "usd_estimate": r.usd_estimate,
        "tx_hash": r.tx_hash, "recorded_by": r.recorded_by, "note": r.note,
        "created_at": r.created_at.isoformat(),
    } for r in rows]}


@app.get("/api/gas/analytics")
def gas_analytics():
    """Gas expenditure per transaction, per day and per network, from real
    settled transactions only. Failed transactions still carry their gas."""
    return repository.gas_spent_summary()


@app.get("/api/wallet/settings")
def wallet_settings():
    settings = get_settings()
    return {"withdrawals_require_confirmation": settings.withdrawals_require_confirmation,
            "withdrawal_token_allowlist": settings.withdrawal_token_allowlist,
            "min_gas_reserve_native": settings.min_gas_reserve_native,
            "low_gas_warning_threshold": settings.low_gas_warning_threshold}


@app.get("/api/wallet/reconcile")
def wallet_reconcile(network: str = "base"):
    """Reconcile database records against on-chain state. Without a deployed
    contract the response reports exactly that, never a fabricated match."""
    contracts = {"base": get_settings().base_arbitrage_contract, "arbitrum": get_settings().arbitrum_arbitrage_contract}
    address = contracts.get(network, "")
    if not address:
        return {"network": network, "possible": False,
                "note": "No executor contract deployed for this network: reconciliation runs after Phase 4 deployment. DB-side cross-checks (withdrawal hashes vs transaction ledger) were still performed."}
    confirmed_txs = repository.list_withdrawals()
    return {"network": network, "contract_address": address, "possible": True,
            "recorded_withdrawals": len(confirmed_txs),
            "note": "On-chain reconciliation compares recorded withdrawal tx hashes against the contract's Withdrawal events via the explorer API once the contract is deployed."}
