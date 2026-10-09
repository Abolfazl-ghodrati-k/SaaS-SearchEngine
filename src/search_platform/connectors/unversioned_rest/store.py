"""SQLite durability for connector transport work and snapshot orchestration."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import cast
from uuid import uuid4

from search_platform.connectors.unversioned_rest.models import Webhook


@dataclass(frozen=True)
class Work:
    tenant_id: str
    event_id: str
    item_id: str
    attempts: int
    lease_token: str


class Store:
    def __init__(self, path: Path):
        self.path = path
        self._initialize()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self.connect() as connection:
            connection.executescript("""
            CREATE TABLE IF NOT EXISTS webhook_work(
              tenant_id TEXT NOT NULL,event_id TEXT NOT NULL,item_id TEXT NOT NULL,hint TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT 'pending',attempts INTEGER NOT NULL DEFAULT 0,
              next_attempt_at TEXT NOT NULL,lease_token TEXT,lease_until TEXT,last_error TEXT,
              PRIMARY KEY(tenant_id,event_id));
            CREATE INDEX IF NOT EXISTS webhook_claim
              ON webhook_work(status,next_attempt_at,lease_until);
            CREATE TABLE IF NOT EXISTS platform_cache(
              tenant_id TEXT NOT NULL,item_id TEXT NOT NULL,value TEXT NOT NULL,
              PRIMARY KEY(tenant_id,item_id));
            """)

    def enqueue(self, tenant_id: str, webhook: Webhook) -> bool:
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as connection:
            cursor = connection.execute(
                """INSERT OR IGNORE INTO webhook_work
                (tenant_id,event_id,item_id,hint,next_attempt_at) VALUES(?,?,?,?,?)""",
                (tenant_id, webhook.event_id, webhook.item_id, webhook.hint, now),
            )
            return cursor.rowcount == 1

    def claim(self, tenant_id: str, lease_seconds: int = 30) -> Work | None:
        now = datetime.now(timezone.utc)
        token = str(uuid4())
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """SELECT * FROM webhook_work WHERE tenant_id=? AND attempts<8
                AND ((status IN ('pending','retry') AND next_attempt_at<=?)
                  OR (status='processing' AND lease_until<?))
                ORDER BY rowid LIMIT 1""",
                (tenant_id, now.isoformat(), now.isoformat()),
            ).fetchone()
            if row is None:
                return None
            attempts = int(row["attempts"]) + 1
            connection.execute(
                """UPDATE webhook_work SET status='processing',attempts=?,lease_token=?,lease_until=?
                WHERE tenant_id=? AND event_id=?""",
                (
                    attempts,
                    token,
                    (now + timedelta(seconds=lease_seconds)).isoformat(),
                    tenant_id,
                    row["event_id"],
                ),
            )
            return Work(tenant_id, row["event_id"], row["item_id"], attempts, token)

    def complete(self, work: Work) -> bool:
        with self.connect() as connection:
            cursor = connection.execute(
                """UPDATE webhook_work SET status='complete',lease_token=NULL,lease_until=NULL
                WHERE tenant_id=? AND event_id=? AND lease_token=?""",
                (work.tenant_id, work.event_id, work.lease_token),
            )
            return cursor.rowcount == 1

    def fail(self, work: Work, code: str, retryable: bool) -> None:
        terminal = not retryable or work.attempts >= 8
        delay = min(60, 2 ** min(work.attempts, 5))
        with self.connect() as connection:
            connection.execute(
                """UPDATE webhook_work SET status=?,next_attempt_at=?,last_error=?,
                lease_token=NULL,lease_until=NULL WHERE tenant_id=? AND event_id=? AND lease_token=?""",
                (
                    "quarantined" if terminal else "retry",
                    (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat(),
                    code[:64],
                    work.tenant_id,
                    work.event_id,
                    work.lease_token,
                ),
            )

    def expire(self, tenant_id: str, event_id: str) -> None:
        with self.connect() as connection:
            connection.execute(
                "UPDATE webhook_work SET lease_until=? WHERE tenant_id=? AND event_id=?",
                (datetime(2000, 1, 1, tzinfo=timezone.utc).isoformat(), tenant_id, event_id),
            )

    def make_due(self, tenant_id: str, event_id: str) -> None:
        with self.connect() as connection:
            connection.execute(
                "UPDATE webhook_work SET next_attempt_at=? WHERE tenant_id=? AND event_id=?",
                (datetime(2000, 1, 1, tzinfo=timezone.utc).isoformat(), tenant_id, event_id),
            )

    def status(self, tenant_id: str, event_id: str) -> sqlite3.Row | None:
        with self.connect() as connection:
            return cast(
                sqlite3.Row | None,
                connection.execute(
                    "SELECT * FROM webhook_work WHERE tenant_id=? AND event_id=?",
                    (tenant_id, event_id),
                ).fetchone(),
            )

    def clear_cache(self) -> None:
        with self.connect() as connection:
            connection.execute("DELETE FROM platform_cache")
