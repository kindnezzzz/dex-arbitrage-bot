"""Scanner worker: reads live pools, detects routes, records paper executions.

Live-trading gates are untouched: this worker never submits a transaction.
Its only side effect is recording what a real execution would have looked
like, so the paper ledger answers "is this bot profitable" from live chain
state rather than theory.
"""
from backend.config.networks import NETWORKS
from backend.config.settings import get_settings
from backend.execution.paper import record_paper_execution
from backend.health import Worker
from backend.scanner import market
from backend.scanner import prices as price_sampler


class ScannerWorker(Worker):
    name = "scanner"
    interval = 30

    def __init__(self) -> None:
        super().__init__()
        self._rpcs: dict[str, market.RpcClient] = {}
        self._ticks = 0
        self._tick_stats = {
            "last_tick": None,
            "pools_verified": 0,
            "candidates_seen": 0,
            "paper_recorded": 0,
            "skipped_cooldown": 0,
        }

    def tick(self, settings) -> None:  # noqa: ANN001
        eth_price = market.load_eth_price()
        seen = 0
        pools_total = 0
        recorded = 0
        for network in NETWORKS:
            url = _rpc_url(network)
            rpc = self._rpcs.setdefault(network, market.RpcClient(url))
            gas_price = rpc.gas_price_wei()
            pools = market.resolve_pools(rpc, network)
            pools_total += len(pools)
            try:
                price_sampler.record_samples(network, pools)
            except Exception:
                pass  # chart sampling must never break the scan loop
            from backend.scanner.detector import detect
            candidates = detect(network, pools, eth_price, gas_price, settings)
            seen += len(candidates)
            for candidate in candidates:
                result = record_paper_execution(candidate, network)
                if result is not None:
                    recorded += 1
        self._ticks += 1
        if self._ticks % 120 == 0:  # roughly hourly
            try:
                price_sampler.prune(24.0)
            except Exception:
                pass
        self._tick_stats.update({
            "last_tick": __import__("datetime").datetime.now(
                __import__("datetime").timezone.utc).isoformat(),
            "pools_verified": pools_total,
            "candidates_seen": seen,
            "paper_recorded": recorded,
        })
        self._last = (f"pools={pools_total} candidates={seen} paper_recorded={recorded} "
                      f"eth=${eth_price:.0f}" if eth_price else "eth price unavailable")

    def state(self) -> dict:
        return {"paper_mode": True, **self._tick_stats, "note": getattr(self, "_last", "starting")}


def _rpc_url(network: str) -> str:
    import os

    settings = get_settings()
    configured = {
        "base": getattr(settings, "base_rpc_url", "") or os.environ.get("BASE_RPC_URL", ""),
        "arbitrum": getattr(settings, "arbitrum_rpc_url", "") or os.environ.get("ARBITRUM_RPC_URL", ""),
    }.get(network, "")
    return configured or market.DEFAULT_RPCS[network]


if __name__ == "__main__":
    ScannerWorker().run_forever()
