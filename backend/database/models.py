"""Persistent schema. Data must survive restarts and redeploys, so every
trading record lives here, never in temporary files.

Realized profit is only ever recorded on confirmed transactions: detected,
simulated, submitted and failed opportunities each keep their own status and
are never reported as realized profit.
"""
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.session import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Network(Base):
    __tablename__ = "networks"
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(32), unique=True)
    chain_id: Mapped[int] = mapped_column(Integer, unique=True)
    name: Mapped[str] = mapped_column(String(64))
    rpc_url: Mapped[str] = mapped_column(Text, default="")
    ws_url: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_block: Mapped[int] = mapped_column(Integer, default=0)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Dex(Base):
    __tablename__ = "dexes"
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(64))
    network_id: Mapped[int] = mapped_column(ForeignKey("networks.id"))
    router_address: Mapped[str] = mapped_column(String(80), default="")
    adapter_kind: Mapped[str] = mapped_column(String(32), default="")  # uniswap_v2|uniswap_v3|slipstream|...
    fee_bps: Mapped[float | None] = mapped_column(Float, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)  # enabled only after verification
    verified: Mapped[bool] = mapped_column(Boolean, default=False)


class Token(Base):
    __tablename__ = "tokens"
    __table_args__ = (UniqueConstraint("network_id", "address"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    network_id: Mapped[int] = mapped_column(ForeignKey("networks.id"))
    address: Mapped[str] = mapped_column(String(80))
    symbol: Mapped[str] = mapped_column(String(32))
    decimals: Mapped[int] = mapped_column(Integer)
    is_borrowable: Mapped[bool] = mapped_column(Boolean, default=False)
    allowlisted: Mapped[bool] = mapped_column(Boolean, default=False)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    risk_notes: Mapped[str] = mapped_column(Text, default="")


class Pool(Base):
    __tablename__ = "pools"
    __table_args__ = (UniqueConstraint("dex_id", "address"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    dex_id: Mapped[int] = mapped_column(ForeignKey("dexes.id"))
    address: Mapped[str] = mapped_column(String(80))
    token0_id: Mapped[int] = mapped_column(ForeignKey("tokens.id"))
    token1_id: Mapped[int] = mapped_column(ForeignKey("tokens.id"))
    fee_bps: Mapped[float | None] = mapped_column(Float, nullable=True)
    reserve0: Mapped[float | None] = mapped_column(Float, nullable=True)
    reserve1: Mapped[float | None] = mapped_column(Float, nullable=True)
    liquidity_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Opportunity(Base):
    __tablename__ = "opportunities"
    id: Mapped[int] = mapped_column(primary_key=True)
    network_id: Mapped[int] = mapped_column(ForeignKey("networks.id"))
    strategy: Mapped[str] = mapped_column(String(16))  # two_dex | triangular
    route: Mapped[list] = mapped_column(JSON, default=list)  # ordered leg descriptors
    borrow_asset_id: Mapped[int] = mapped_column(ForeignKey("tokens.id"))
    provider_id: Mapped[int | None] = mapped_column(ForeignKey("flash_loan_providers.id"), nullable=True)
    borrow_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    gross_profit_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    net_profit_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    estimated_gas_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="detected")  # detected|simulated|submitted|confirmed|failed|expired
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Simulation(Base):
    __tablename__ = "simulations"
    id: Mapped[int] = mapped_column(primary_key=True)
    opportunity_id: Mapped[int] = mapped_column(ForeignKey("opportunities.id"))
    network_id: Mapped[int] = mapped_column(ForeignKey("networks.id"))
    provider_id: Mapped[int | None] = mapped_column(ForeignKey("flash_loan_providers.id"), nullable=True)
    borrow_asset_id: Mapped[int | None] = mapped_column(ForeignKey("tokens.id"), nullable=True)
    borrow_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    route: Mapped[list] = mapped_column(JSON, default=list)
    expected_output: Mapped[float | None] = mapped_column(Float, nullable=True)
    estimated_gas: Mapped[int | None] = mapped_column(Integer, nullable=True)
    flash_loan_fee: Mapped[float | None] = mapped_column(Float, nullable=True)
    expected_net_profit: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(16))  # passed|failed
    failure_reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class FlashLoanProvider(Base):
    __tablename__ = "flash_loan_providers"
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(32), unique=True)  # aave_v3 | balancer | uniswap_v2_flash
    name: Mapped[str] = mapped_column(String(64))
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    priority: Mapped[int] = mapped_column(Integer, default=100)
    fallback_allowed: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(16), default="unknown")  # unknown|available|unavailable
    last_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")


class ProviderNetwork(Base):
    __tablename__ = "provider_networks"
    __table_args__ = (UniqueConstraint("provider_id", "network_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("flash_loan_providers.id"))
    network_id: Mapped[int] = mapped_column(ForeignKey("networks.id"))
    contract_address: Mapped[str] = mapped_column(String(80), default="")
    verified: Mapped[bool] = mapped_column(Boolean, default=False)


class ProviderAsset(Base):
    __tablename__ = "provider_assets"
    __table_args__ = (UniqueConstraint("provider_id", "network_id", "token_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("flash_loan_providers.id"))
    network_id: Mapped[int] = mapped_column(ForeignKey("networks.id"))
    token_id: Mapped[int] = mapped_column(ForeignKey("tokens.id"))
    available_liquidity: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_borrow: Mapped[float | None] = mapped_column(Float, nullable=True)
    fee_bps: Mapped[float | None] = mapped_column(Float, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Transaction(Base):
    __tablename__ = "transactions"
    tx_hash: Mapped[str] = mapped_column(String(80), unique=True)
    id: Mapped[int] = mapped_column(primary_key=True)
    network_id: Mapped[int] = mapped_column(ForeignKey("networks.id"))
    block_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    opportunity_id: Mapped[int | None] = mapped_column(ForeignKey("opportunities.id"), nullable=True)
    provider_id: Mapped[int | None] = mapped_column(ForeignKey("flash_loan_providers.id"), nullable=True)
    borrow_asset_id: Mapped[int | None] = mapped_column(ForeignKey("tokens.id"), nullable=True)
    borrow_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    flash_loan_fee: Mapped[float | None] = mapped_column(Float, nullable=True)
    route: Mapped[list] = mapped_column(JSON, default=list)
    input_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    final_output: Mapped[float | None] = mapped_column(Float, nullable=True)
    gas_used: Mapped[int | None] = mapped_column(Integer, nullable=True)
    gas_cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    net_profit_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="submitted")  # submitted|pending|confirmed|failed|stuck
    failure_reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BotSetting(Base):
    __tablename__ = "bot_settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_by: Mapped[str] = mapped_column(String(64), default="system")


class SystemLog(Base):
    __tablename__ = "system_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    level: Mapped[str] = mapped_column(String(8), default="info")
    component: Mapped[str] = mapped_column(String(32), default="")
    event: Mapped[str] = mapped_column(String(64), default="")
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class WorkerHeartbeat(Base):
    __tablename__ = "worker_heartbeats"
    worker_name: Mapped[str] = mapped_column(String(32), primary_key=True)
    last_beat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    state: Mapped[dict] = mapped_column(JSON, default=dict)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    actor: Mapped[str] = mapped_column(String(64), default="admin")
    action: Mapped[str] = mapped_column(String(64))
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GasRecord(Base):
    __tablename__ = "gas_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    network_id: Mapped[int] = mapped_column(ForeignKey("networks.id"))
    gas_price_gwei: Mapped[float | None] = mapped_column(Float, nullable=True)
    eth_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Profit(Base):
    """Realized profit, one row per confirmed transaction only."""
    __tablename__ = "profits"
    id: Mapped[int] = mapped_column(primary_key=True)
    transaction_id: Mapped[int] = mapped_column(ForeignKey("transactions.id"), unique=True)
    network_id: Mapped[int] = mapped_column(ForeignKey("networks.id"))
    strategy: Mapped[str] = mapped_column(String(16), default="")
    provider_slug: Mapped[str] = mapped_column(String(32), default="")
    borrow_symbol: Mapped[str] = mapped_column(String(32), default="")
    net_profit_usd: Mapped[float] = mapped_column(Float)
    gas_cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    flash_loan_fee_usd: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Withdrawal(Base):
    """An owner/admin profit withdrawal from the arbitrage executor contract.

    Rows are recorded only after a real on-chain withdrawal transaction is
    submitted/confirmed; nothing is ever fabricated here. status mirrors the
    transaction lifecycle: submitted | confirmed | failed.
    """
    __tablename__ = "withdrawals"

    id: Mapped[int] = mapped_column(primary_key=True)
    tx_hash: Mapped[str] = mapped_column(String(80), unique=True)
    network_id: Mapped[int] = mapped_column(ForeignKey("networks.id"))
    token_id: Mapped[int | None] = mapped_column(ForeignKey("tokens.id"), nullable=True)  # None = native
    amount: Mapped[float] = mapped_column(Float)
    recipient: Mapped[str] = mapped_column(String(80))
    withdrawn_by: Mapped[str] = mapped_column(String(80), default="")
    status: Mapped[str] = mapped_column(String(16), default="submitted")
    explorer_url: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class FinancialAudit(Base):
    """Append-only financial audit trail. Every financial action gets one row;
    corrections create a NEW row referencing the old one, history is never
    edited. status is one of: successful | pending | failed.
    """
    __tablename__ = "financial_audit"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    actor: Mapped[str] = mapped_column(String(64), default="system")
    action: Mapped[str] = mapped_column(String(64))  # wallet.connect | contract.balance_change | gas.deposit | gas.withdraw | loan.borrow | loan.repay | swap.executed | tx.confirmed | tx.failed | profit.realized | profit.withdraw | profit.withdraw_rejected | withdrawal.settings_changed | emergency.stop | ...
    network_slug: Mapped[str] = mapped_column(String(32), default="")
    address: Mapped[str] = mapped_column(String(80), default="")  # wallet or contract involved
    token_symbol: Mapped[str] = mapped_column(String(32), default="")
    amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    tx_hash: Mapped[str] = mapped_column(String(80), default="")
    balance_before: Mapped[float | None] = mapped_column(Float, nullable=True)
    balance_after: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="successful")
    detail: Mapped[str] = mapped_column(Text, default="")
    session_info: Mapped[str] = mapped_column(String(120), default="")  # dashboard IP/session where appropriate
    correction_of: Mapped[int | None] = mapped_column(Integer, nullable=True)  # id of the corrected event


class GasDeposit(Base):
    """Manual gas replenishment of an execution wallet, recorded by the admin
    after the transfer they made themselves. Nothing here moves money: no
    process ever transfers funds from the owner's personal wallet."""
    __tablename__ = "gas_deposits"
    id: Mapped[int] = mapped_column(primary_key=True)
    network_slug: Mapped[str] = mapped_column(String(32))
    wallet_address: Mapped[str] = mapped_column(String(80), default="")
    amount_native: Mapped[float] = mapped_column(Float)
    usd_estimate: Mapped[float | None] = mapped_column(Float, nullable=True)
    tx_hash: Mapped[str] = mapped_column(String(80), default="")  # optional on-chain reference
    recorded_by: Mapped[str] = mapped_column(String(64), default="admin")
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PriceSample(Base):
    """One per-pool mid-price observation taken from live reserves each scan tick.

    Written by the scanner; consumed by /api/market/prices for the dual-market
    price + spread chart. Prices are reserve ratios, never invented.
    """
    __tablename__ = "price_samples"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    network: Mapped[str] = mapped_column(String(32), index=True)
    pair: Mapped[str] = mapped_column(String(64), index=True)   # e.g. "WETH/USDC"
    dex: Mapped[str] = mapped_column(String(64))
    price: Mapped[float] = mapped_column(Float)                 # base token priced in quote
