"""Small data-access helpers. Keep queries narrow; never write on reads."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from backend.database.models import (
    AuditEvent,
    FinancialAudit,
    GasDeposit,
    Network,
    Opportunity,
    Profit,
    SystemLog,
    Token,
    Transaction,
    Withdrawal,
    WorkerHeartbeat,
)
from backend.database.session import get_session_factory


def log(level: str, component: str, event: str, detail: str = "") -> None:
    db = get_session_factory()()
    try:
        db.add(SystemLog(level=level, component=component, event=event, detail=detail))
        db.commit()
    finally:
        db.close()


def audit(action: str, actor: str = "admin", detail: str = "") -> None:
    db = get_session_factory()()
    try:
        db.add(AuditEvent(actor=actor, action=action, detail=detail))
        db.commit()
    finally:
        db.close()


def beat(worker_name: str, state: dict | None = None) -> None:
    db = get_session_factory()()
    try:
        row = db.get(WorkerHeartbeat, worker_name)
        if row is None:
            row = WorkerHeartbeat(worker_name=worker_name)
            db.add(row)
        row.last_beat_at = datetime.now(timezone.utc)
        if state is not None:
            row.state = state
        db.commit()
    finally:
        db.close()


def heartbeat_age_seconds(worker_name: str) -> float | None:
    db = get_session_factory()()
    try:
        row = db.get(WorkerHeartbeat, worker_name)
        if row is None:
            return None
        return (datetime.now(timezone.utc) - row.last_beat_at).total_seconds()
    finally:
        db.close()


def realized_profit_usd() -> float:
    """Realized profit ONLY: from confirmed transactions via the profits table."""
    db = get_session_factory()()
    try:
        total = db.scalar(select(func.coalesce(func.sum(Profit.net_profit_usd), 0.0)))
        return float(total or 0.0)
    finally:
        db.close()


def counts() -> dict:
    db = get_session_factory()()
    try:
        tx = db.scalar(select(func.count(Transaction.id))) or 0
        confirmed = db.scalar(select(func.count(Transaction.id)).where(Transaction.status == "confirmed")) or 0
        failed = db.scalar(select(func.count(Transaction.id)).where(Transaction.status == "failed")) or 0
        pending = db.scalar(select(func.count(Transaction.id)).where(Transaction.status.in_(["submitted", "pending"]))) or 0
        opps = db.scalar(select(func.count(Opportunity.id))) or 0
        return {"transactions": tx, "confirmed": confirmed, "failed": failed, "pending": pending, "opportunities": opps}
    finally:
        db.close()


def recent_logs(limit: int = 50):
    db = get_session_factory()()
    try:
        return list(db.execute(select(SystemLog).order_by(SystemLog.created_at.desc()).limit(limit)).scalars())
    finally:
        db.close()


def prune_old(days: int = 30) -> None:
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    db = get_session_factory()()
    try:
        for row in db.execute(select(SystemLog).where(SystemLog.created_at < cutoff)).scalars():
            db.delete(row)
        db.commit()
    finally:
        db.close()


# ---------------------------------------------------------------- wallet ----

def record_withdrawal(**kw):
    """Record a withdrawal AFTER it exists on-chain. Rejects fabricated rows:
    a non-empty tx hash is mandatory, amounts must be positive, recipient must
    be set, and the hash must be unique (no double counting)."""
    if not kw.get("tx_hash"):
        raise ValueError("tx_hash is required: withdrawals are only recorded for real transactions")
    if not kw.get("amount") or float(kw["amount"]) <= 0:
        raise ValueError("withdrawal amount must be positive")
    if not kw.get("recipient"):
        raise ValueError("recipient is required")
    db = get_session_factory()()
    try:
        row = Withdrawal(**kw)
        db.add(row)
        db.commit()
        db.refresh(row)
        return row
    finally:
        db.close()


def list_withdrawals(limit: int = 100):
    db = get_session_factory()()
    try:
        return list(db.execute(select(Withdrawal).order_by(Withdrawal.created_at.desc()).limit(limit)).scalars())
    finally:
        db.close()


def withdrawn_total_usd() -> float:
    db = get_session_factory()()
    try:
        total = db.scalar(select(func.coalesce(func.sum(Withdrawal.amount), 0.0)).where(Withdrawal.status == "confirmed"))
        return float(total or 0.0)
    finally:
        db.close()
# ---------------------------------------------------- financial audit trail --

def financial_audit(action: str, actor: str = "system", network_slug: str = "",
                    address: str = "", token_symbol: str = "", amount: float | None = None,
                    tx_hash: str = "", balance_before: float | None = None,
                    balance_after: float | None = None, status: str = "successful",
                    detail: str = "", session_info: str = "",
                    correction_of: int | None = None) -> FinancialAudit:
    """Append one financial audit record. There is no update or delete path:
    a correction appends a NEW row with correction_of pointing at the old one."""
    db = get_session_factory()()
    try:
        row = FinancialAudit(
            action=action, actor=actor, network_slug=network_slug, address=address,
            token_symbol=token_symbol, amount=amount, tx_hash=tx_hash,
            balance_before=balance_before, balance_after=balance_after, status=status,
            detail=detail[:2000], session_info=session_info[:120], correction_of=correction_of)
        db.add(row)
        db.commit()
        db.refresh(row)
        return row
    finally:
        db.close()


def query_financial_audit(limit: int = 200, **filters):
    """Searchable, filterable audit read. Filters combine with AND."""
    db = get_session_factory()()
    try:
        q = select(FinancialAudit)
        if filters.get("network"):
            q = q.where(FinancialAudit.network_slug == filters["network"])
        if filters.get("address"):
            q = q.where(FinancialAudit.address == filters["address"].strip())
        if filters.get("action"):
            q = q.where(FinancialAudit.action == filters["action"])
        if filters.get("token"):
            q = q.where(FinancialAudit.token_symbol == filters["token"])
        if filters.get("tx_hash"):
            q = q.where(FinancialAudit.tx_hash == filters["tx_hash"].strip())
        if filters.get("status"):
            q = q.where(FinancialAudit.status == filters["status"])
        if filters.get("actor"):
            q = q.where(FinancialAudit.actor == filters["actor"])
        if filters.get("from"):
            q = q.where(FinancialAudit.ts >= filters["from"])
        if filters.get("to"):
            q = q.where(FinancialAudit.ts <= filters["to"])
        if filters.get("q"):
            like = f"%{filters['q']}%"
            q = q.where(FinancialAudit.detail.ilike(like) | FinancialAudit.tx_hash.ilike(like))
        rows = db.execute(q.order_by(FinancialAudit.ts.desc()).limit(min(limit, 500))).scalars().all()
        return list(rows)
    finally:
        db.close()


# ---------------------------------------------------------- gas wallet ----

def record_gas_deposit(**kw) -> GasDeposit:
    """Record a manual gas replenishment. Positive amount required."""
    if not kw.get("amount_native") or float(kw["amount_native"]) <= 0:
        raise ValueError("gas deposit amount must be positive")
    if not kw.get("network_slug"):
        raise ValueError("network is required")
    db = get_session_factory()()
    try:
        row = GasDeposit(**kw)
        db.add(row)
        db.commit()
        db.refresh(row)
        return row
    finally:
        db.close()


def list_gas_deposits(network_slug: str | None = None, limit: int = 100):
    db = get_session_factory()()
    try:
        q = select(GasDeposit)
        if network_slug:
            q = q.where(GasDeposit.network_slug == network_slug)
        return list(db.execute(q.order_by(GasDeposit.created_at.desc()).limit(limit)).scalars())
    finally:
        db.close()


def gas_spent_summary():
    """Gas expenditure from real transactions only, per network and per day.
    Failed transactions carry their gas too: gas_used/gas_cost_usd are recorded
    on every settled transaction regardless of status."""
    db = get_session_factory()()
    try:
        rows = db.execute(
            select(
                Network.slug,
                func.date(Transaction.created_at).label("day"),
                func.count(Transaction.id),
                func.coalesce(func.sum(Transaction.gas_used), 0),
                func.coalesce(func.sum(Transaction.gas_cost_usd), 0.0),
            )
            .join(Network, Transaction.network_id == Network.id)
            .where(Transaction.gas_used.isnot(None))
            .group_by(Network.slug, func.date(Transaction.created_at))
            .order_by(func.date(Transaction.created_at).desc())
        ).all()
        by_network = db.execute(
            select(
                Network.slug,
                func.count(Transaction.id),
                func.coalesce(func.sum(Transaction.gas_cost_usd), 0.0),
            )
            .join(Network, Transaction.network_id == Network.id)
            .where(Transaction.gas_used.isnot(None))
            .group_by(Network.slug)
        ).all()
        failed = db.execute(
            select(
                Network.slug,
                func.count(Transaction.id),
                func.coalesce(func.sum(Transaction.gas_cost_usd), 0.0),
            )
            .join(Network, Transaction.network_id == Network.id)
            .where((Transaction.gas_used.isnot(None)) & (Transaction.status == "failed"))
            .group_by(Network.slug)
        ).all()
        return {
            "daily": [{"network": r[0], "date": str(r[1]), "transactions": r[2], "gas_used": r[3], "gas_cost_usd": float(r[4])} for r in rows],
            "by_network": [{"network": r[0], "transactions": r[1], "gas_cost_usd": float(r[2])} for r in by_network],
            "failed_transactions": [{"network": r[0], "count": r[1], "gas_cost_usd": float(r[2])} for r in failed],
        }
    finally:
        db.close()
