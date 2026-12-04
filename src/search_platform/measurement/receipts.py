"""Bounded, best-effort response receipts outside the serving transaction."""

from collections import Counter
from queue import Empty, Full, Queue
from threading import Event, Lock, Thread
from typing import Any

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine
from search_platform.measurement import store
from search_platform.tenancy.authentication import Claims


class ReceiptQueue:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.pending: Queue[tuple[Claims, dict[str, Any]]] = Queue(maxsize=256)
        self.stopping = Event()
        self.lock = Lock()
        self.counts: dict[tuple[str, str], Counter[str]] = {}
        self.worker = Thread(target=self._run, name="measurement-receipts", daemon=True)
        self.worker.start()

    def _count(self, claims: Claims, field: str) -> None:
        with self.lock:
            key = (claims.tenant_id, claims.source_id)
            self.counts.setdefault(key, Counter())[field] += 1

    def submit(self, claims: Claims, **receipt: Any) -> None:
        if self.stopping.is_set():
            self._count(claims, "dropped")
            return
        try:
            self.pending.put_nowait((claims, receipt))
        except Full:
            self._count(claims, "dropped")

    def snapshot(self, claims: Claims) -> dict[str, int]:
        with self.lock:
            counts = self.counts.get((claims.tenant_id, claims.source_id), Counter())
            return {field: counts[field] for field in ("saved", "suppressed", "failed", "dropped")}

    def _run(self) -> None:
        engine = build_engine(self.settings.model_copy(update={"database_pool_size": 1}))
        try:
            while not self.stopping.is_set():
                try:
                    claims, receipt = self.pending.get(timeout=0.1)
                except Empty:
                    continue
                try:
                    saved = store.receipt(engine, claims, **receipt)
                    self._count(claims, "saved" if saved else "suppressed")
                except Exception:
                    # Receipt failure is accounted separately from search success.
                    self._count(claims, "failed")
                finally:
                    self.pending.task_done()
        finally:
            while True:
                try:
                    claims, _ = self.pending.get_nowait()
                except Empty:
                    break
                self._count(claims, "dropped")
                self.pending.task_done()
            engine.dispose()

    def close(self) -> None:
        self.stopping.set()
        self.worker.join()
