"""Shared worker helpers: heartbeats, graceful loops, mode guards."""
import signal
import time

from backend.config.settings import get_settings
from backend.database import repository


class Worker:
    name = "worker"
    interval = 10

    def __init__(self) -> None:
        self._stop = False
        # signal.signal only works in the main thread; when a worker runs
        # in-process inside the API (a background thread), skip registration
        # and rely on the daemon thread dying with the process.
        try:
            signal.signal(signal.SIGTERM, self._handle_stop)
            signal.signal(signal.SIGINT, self._handle_stop)
        except ValueError:
            pass

    def _handle_stop(self, *_args) -> None:
        self._stop = True

    def sleep(self, seconds: float | None = None) -> None:
        deadline = time.monotonic() + (seconds or self.interval)
        while not self._stop and time.monotonic() < deadline:
            time.sleep(0.5)

    @property
    def stopped(self) -> bool:
        return self._stop

    def run_forever(self) -> None:  # pragma: no cover - entrypoint
        settings = get_settings()
        repository.log("info", self.name, "startup")
        while not self._stop:
            try:
                self.tick(settings)
                repository.beat(self.name, self.state())
            except Exception as exc:  # noqa: BLE001
                repository.log("error", self.name, "tick-failed", f"{type(exc).__name__}: {exc}")
                self.sleep(min(30, self.interval))
            else:
                self.sleep(self.interval)
        repository.log("info", self.name, "shutdown")

    def tick(self, settings) -> None:  # noqa: ANN001
        raise NotImplementedError

    def state(self) -> dict:
        return {}
