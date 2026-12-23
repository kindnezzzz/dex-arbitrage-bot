"""Central configuration.

Every value comes from environment variables so nothing sensitive or
environment-specific is ever committed. Live execution is doubly gated:
EXECUTION_MODE must be "live" AND LIVE_EXECUTION_AUTHORIZED must be true.
"""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "DEX Arbitrage Bot"
    environment: str = "production"

    # Infrastructure
    database_url: str = "sqlite:///./local.db"
    redis_url: str = "redis://localhost:6379/0"

    # Administration
    admin_api_token: str = ""

    # Trading mode gates
    execution_mode: str = "simulation"
    live_execution_authorized: bool = False
    kill_switch: bool = False

    # Networks
    base_rpc_url: str = "https://mainnet.base.org"
    base_ws_url: str = ""
    arbitrum_rpc_url: str = "https://arb1.arbitrum.io/rpc"
    arbitrum_ws_url: str = ""

    # Execution wallet (dedicated, restricted funds)
    executor_private_key: str = ""
    executor_address: str = ""

    # Risk limits (dashboard-configurable in Phase 10)
    min_profit_usd: float = 5.0
    min_profit_bps: float = 10.0
    max_borrow_usd: float = 100_000.0
    max_gas_cost_usd: float = 5.0
    max_slippage_bps: int = 50
    max_price_impact_bps: int = 100
    min_pool_liquidity_usd: float = 50_000.0
    route_depth: int = 3

    # Arbitrage executor contract (set after deployment; empty = not deployed)
    base_arbitrage_contract: str = ""
    arbitrum_arbitrage_contract: str = ""

    # Dedicated gas/execution wallet per network (admin-configured EVM
    # addresses, never keys). The old single executor_address stays as a
    # fallback for deployments that predate per-network wallets.
    gas_wallet_base: str = ""
    gas_wallet_arbitrum: str = ""
    # Signing keys for the dedicated gas wallets. The backend holds ONLY the
    # burner gas wallet's key (needed to sign gas-paying transactions); the
    # owner's personal wallet keys never touch the server.
    gas_wallet_base_private_key: str = ""
    gas_wallet_arbitrum_private_key: str = ""

    # Withdrawal security: the dashboard asks for explicit confirmation before
    # a withdrawal is signed, and only allowlisted tokens may be withdrawn.
    withdrawals_require_confirmation: bool = True
    withdrawal_token_allowlist: list = ["USDC", "USDT", "WETH", "WBTC"]

    # Gas management: minimum native reserve in the executor wallet before live
    # execution is allowed; live submits suspend automatically below it.
    min_gas_reserve_native: float = 0.005
    low_gas_warning_threshold: float = 0.01


    # ------------------------- paper execution (profitability research) -----
    # Paper mode records what a live execution WOULD have done, using live
    # on-chain reads for prices, depth and gas. No transaction is ever sent.
    paper_provider_slug: str = "aave_v3"      # flash-loan source priced in paper mode
    paper_execution_haircut_bps: float = 50.0  # competition/latency haircut on gross profit
    paper_max_depth_fraction: float = 0.02     # never size above 2% of the smallest pool's depth
    paper_size_sweep_usd: list = [25, 50, 100, 250, 500, 1000, 2500, 5000, 10000]
    paper_gas_units_base: int = 250_000        # flash-loan + overhead gas estimate
    paper_gas_units_per_hop: int = 150_000     # per swap leg
    paper_cooldown_minutes: float = 10.0       # same route cannot paper-execute twice this fast

    # In-process worker (free Render plans have no background workers)
    scanner_inprocess: bool = False

    # Worker pacing (seconds)
    scanner_poll_seconds: int = 12
    execution_poll_seconds: int = 5
    heartbeat_max_age_seconds: int = 600

    @property
    def live_trading_permitted(self) -> bool:
        """Live execution only when BOTH gates are open."""
        return self.execution_mode == "live" and self.live_execution_authorized


@lru_cache
def get_settings() -> Settings:
    return Settings()
