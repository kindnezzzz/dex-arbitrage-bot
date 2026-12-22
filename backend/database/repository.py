"""Small data-access helpers. Keep queries narrow; never write on reads."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from backend.database.models import AuditEvent, Opportunity, Profit, SystemLog, Transaction, WorkerHeartbeat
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
