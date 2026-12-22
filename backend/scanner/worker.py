"""Scanner background worker (Phase 4 fills in the market logic).

Phase 2 scope: keep a heartbeat so the deployment proves the worker rail,
retries safely, and reports its state. It detects nothing yet and submits
nothing ever.
"""
from backend.config.settings import get_settings
from backend.health import Worker


class ScannerWorker(Worker):
    name = "scanner"

    def tick(self, settings) -> None:  # noqa: ANN001
        # Phase 4: chain monitor, pool discovery, market data, route finding.
        self._last = "awaiting Phase 4 scanner implementation"

    def state(self) -> dict:
        return {"phase": 2, "note": getattr(self, "_last", "starting")}


if __name__ == "__main__":
    ScannerWorker().run_forever()
