"""Opt-in, bounded SQL timing evidence. Never accept parameters or exception text.

One JSON request record covers the complete HTTP application, including billing.
Durations are client wall time, not PostgreSQL executor time. Pool acquisition
includes opening a connection; commit/rollback timing surrounds the driver call.
"""

import hashlib
import json
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from threading import Lock
from time import perf_counter
from typing import Any

SCHEMA_VERSION = 1
MAX_EVENTS = 256
MAX_TEMPLATES = 64
MAX_TEMPLATE_CHARS = 2048
REDACTED_TEMPLATE = "[redacted SQL with ambiguous quote escape]"
ROUTES = (
    "/v1/search",
    "/v1/search/cursors/release",
    "/v2/search",
    "/v2/search/facets/more",
    "/v2/search/contexts/release",
)
# PostgreSQL identifiers (and dollar-quote tags) permit non-ASCII characters.
_dollar = re.compile(r"\$(?:[A-Za-z_\x80-\U0010ffff][A-Za-z_0-9\x80-\U0010ffff]*)?\$")
_bind = re.compile(r"%\([^)]+\)[a-zA-Z]|%[a-zA-Z]|(?<!:):[A-Za-z_][A-Za-z_0-9]*")
_number = re.compile(r"(?<![A-Za-z_0-9$])\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")


def sql_template(statement: str) -> str:
    """Remove literals, quoted identifiers, comments and bind names before logging.

    This is a diagnostic rendering only; the SQL sent to PostgreSQL is untouched.
    In particular SQL literals inside nested comments or dollar quotes must never
    become log text. Unquoted schema/function/column names remain identifiable.
    Ordinary literals with backslashes have different quote boundaries depending
    on standard_conforming_strings. Redact the entire template in that case;
    only explicit E'...' literals have an unambiguous backslash-escape grammar.
    """
    result: list[str] = []
    position = 0
    while position < len(statement):
        char = statement[position]
        if statement.startswith("--", position):
            end = statement.find("\n", position + 2)
            position = len(statement) if end < 0 else end + 1
            result.append(" ")
        elif statement.startswith("/*", position):
            depth = 1
            position += 2
            while position < len(statement) and depth:
                if statement.startswith("/*", position):
                    depth += 1
                    position += 2
                elif statement.startswith("*/", position):
                    depth -= 1
                    position += 2
                else:
                    position += 1
            result.append(" ")
        elif char in "'\"":
            quote = char
            escape_literal = (
                quote == "'"
                and position > 0
                and statement[position - 1] in "eE"
                and (
                    position == 1
                    or not (
                        statement[position - 2].isalnum()
                        or statement[position - 2] in "_$"
                        or ord(statement[position - 2]) >= 128
                    )
                )
            )
            position += 1
            closed = False
            while position < len(statement):
                if statement[position] == "\\" and quote == "'":
                    if not escape_literal:
                        return REDACTED_TEMPLATE
                    position += 2
                elif statement[position] == quote:
                    position += 1
                    if position < len(statement) and statement[position] == quote:
                        position += 1
                    else:
                        closed = True
                        break
                else:
                    position += 1
            if not closed:
                return REDACTED_TEMPLATE
            result.append("?")
        elif char == "$" and (match := _dollar.match(statement, position)):
            marker = match.group()
            end = statement.find(marker, match.end())
            position = len(statement) if end < 0 else end + len(marker)
            result.append("?")
        elif match := _bind.match(statement, position):
            position = match.end()
            result.append("?")
        elif char.isdigit() and (match := _number.match(statement, position)):
            position = match.end()
            result.append("?")
        else:
            result.append(char)
            position += 1
    return " ".join("".join(result).split())


@dataclass
class Trace:
    started: float = field(default_factory=perf_counter)
    events: list[dict[str, Any]] = field(default_factory=list)
    templates: dict[str, str] = field(default_factory=dict)
    event_count: int = 0
    events_dropped: int = 0
    templates_dropped: int = 0
    templates_truncated: int = 0
    transactions: int = 0
    sql_count: int = 0
    active_transactions: dict[int | None, int] = field(default_factory=dict)

    def append(
        self,
        kind: str,
        started: float,
        backend: int | None,
        *,
        finished: float | None = None,
        **fields: Any,
    ) -> None:
        completed = perf_counter() if finished is None else finished
        self.event_count += 1
        if len(self.events) == MAX_EVENTS:
            self.events_dropped += 1
            return
        self.events.append(
            {
                "kind": kind,
                "sequence": self.event_count,
                "start_offset_ms": (started - self.started) * 1000,
                "duration_ms": (completed - started) * 1000,
                "backend_pid": backend,
                "transaction_sequence": self.active_transactions.get(backend),
                **fields,
            }
        )

    def begin(self, backend: int | None) -> None:
        self.transactions += 1
        self.active_transactions[backend] = self.transactions

    def sql(
        self,
        statement: str,
        started: float,
        backend: int | None,
        failed: bool,
        *,
        finished: float | None = None,
    ) -> None:
        completed = perf_counter() if finished is None else finished
        self.sql_count += 1
        if len(self.events) == MAX_EVENTS:
            self.append("sql", started, backend, finished=completed)
            return
        template = sql_template(statement)
        fingerprint = hashlib.sha256(template.encode()).hexdigest()[:16]
        if fingerprint not in self.templates:
            if len(self.templates) < MAX_TEMPLATES:
                self.templates[fingerprint] = template[:MAX_TEMPLATE_CHARS]
                self.templates_truncated += int(len(template) > MAX_TEMPLATE_CHARS)
            else:
                self.templates_dropped += 1
        self.append(
            "sql", started, backend, fingerprint=fingerprint, failed=failed, finished=completed
        )

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "pid": os.getpid(),
            "events": self.events,
            "templates": self.templates,
            "event_count": self.event_count,
            "events_dropped": self.events_dropped,
            "templates_dropped": self.templates_dropped,
            "templates_truncated": self.templates_truncated,
            "max_template_chars": MAX_TEMPLATE_CHARS,
            "transaction_count": self.transactions,
            "sql_count": self.sql_count,
        }


current: ContextVar[Trace | None] = ContextVar("query_diagnostics", default=None)


@contextmanager
def capture(enabled: bool) -> Iterator[Trace | None]:
    value = Trace() if enabled else None
    token = current.set(value)
    try:
        yield value
    finally:
        current.reset(token)


class Counters:
    """Protected /metrics proof of actual capture, independently in each worker."""

    def __init__(self) -> None:
        self.lock = Lock()
        self.requests = self.captured = self.dropped = 0
        self.sql_count = 0

    def complete(self, value: Trace | None) -> None:
        with self.lock:
            self.requests += 1
            if value is not None:
                self.captured += 1
                self.dropped += value.events_dropped
                self.sql_count += value.sql_count

    def snapshot(self, enabled: bool) -> dict[str, Any]:
        with self.lock:
            return {
                "enabled": enabled,
                "schema_version": SCHEMA_VERSION,
                "capture_routes": ROUTES,
                "request_count": self.requests,
                "captured_requests": self.captured,
                "events_dropped": self.dropped,
                "sql_count": self.sql_count,
                "max_events_per_request": MAX_EVENTS,
                "max_templates_per_request": MAX_TEMPLATES,
            }


class Output:
    """Optional private PID JSONL files avoid interleaved multiworker pipe logs.

    The configured directory must already exist, belong to the current UID and
    have mode 0700. Each append opens a regular owned 0600 file without following
    a symlink; one O_APPEND write preserves complete records between threads.
    Failures count lost records and never change an application's HTTP outcome.
    """

    def __init__(self, enabled: bool) -> None:
        self.directory = os.environ.get("QUERY_DIAGNOSTIC_DIRECTORY") if enabled else None
        self.lock = Lock()
        self.written = self.failures = 0
        if self.directory is not None:
            if not self.directory.startswith("/"):
                raise ValueError("Query diagnostic directory must be absolute and private")
            try:
                descriptor = self._directory()
                os.close(descriptor)
            except OSError as exc:
                raise ValueError("Query diagnostic directory must be owned with mode 0700") from exc

    def _directory(self) -> int:
        assert self.directory is not None
        descriptor = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        info = os.fstat(descriptor)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            os.close(descriptor)
            raise PermissionError("Private diagnostic directory required")
        return descriptor

    def write(self, value: dict[str, Any]) -> bool:
        assert self.directory is not None
        payload = (json.dumps(value, separators=(",", ":")) + "\n").encode("utf-8")
        directory = descriptor = None
        succeeded = False
        try:
            directory = self._directory()
            descriptor = os.open(
                f"queries-{os.getpid()}.jsonl",
                os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK,
                0o600,
                dir_fd=directory,
            )
            info = os.fstat(descriptor)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_nlink != 1
            ):
                raise PermissionError("Private diagnostic file required")
            succeeded = os.write(descriptor, payload) == len(payload)
        except OSError:
            succeeded = False
        finally:
            if descriptor is not None:
                os.close(descriptor)
            if directory is not None:
                os.close(directory)
            with self.lock:
                self.written += int(succeeded)
                self.failures += int(not succeeded)
        return succeeded

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "mode": "private_jsonl" if self.directory is not None else "logger",
                "records_written": self.written,
                "write_failures": self.failures,
            }
