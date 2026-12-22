"""Execution worker.

This worker submits live transactions ONLY when every gate is open:
simulation results passed, mode == live, live execution authorized, and the
kill switch off. In every other state it runs inert and records why.
"""
from backend.config.settings import get_settings
from backend.health import Worker
from backend.database import repository


class ExecutionWorker(Worker):
    name = "execution"

    def tick(self, settings) -> None:  # noqa: ANN001
        if settings.kill_switch:
            self._reason = "kill switch engaged"
        elif not settings.live_trading_permitted:
            self._reason = f"mode={settings.execution_mode}, live not authorized"
        else:
            # Phase 9+: pull simulated, re-validated opportunities from the queue.
            self._reason = "live permitted; no validated opportunities queued yet"
        self._last = self._reason

    def state(self) -> dict:
        return {"gate": getattr(self, "_last", "starting")}


if __name__ == "__main__":
    ExecutionWorker().run_forever()
