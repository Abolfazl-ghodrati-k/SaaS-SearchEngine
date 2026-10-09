"""Persistent normal consumers; startup finishes before ingestion timing begins."""

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from sqlalchemy import text


class Workers:
    def __init__(self, fixture, count, *, stages=6, stage_wait_seconds=120):
        self.fixture = fixture
        self.count = count
        self.phase = 0
        self.stages = stages
        if not 120 <= stage_wait_seconds <= 2400:
            raise ValueError("Bounded aggregate stage wait must be 120..2400 seconds")
        self.stage_wait_seconds = stage_wait_seconds
        self.closed = False
        self.records = []

    def __enter__(self):
        self.directory = tempfile.TemporaryDirectory(prefix="task18-persistent-workers-")
        self.root = Path(self.directory.name)
        self.logs = [self.root.joinpath(str(i) + ".log").open("w") for i in range(self.count)]
        start = time.monotonic()
        self.processes = [
            subprocess.Popen(
                [
                    sys.executable,
                    str(Path(__file__).with_name("persistent_consumer.py")),
                    self.fixture["tenants"][0],
                    self.directory.name,
                    str(i),
                    str(self.stages),
                ],
                stdout=self.logs[i],
                stderr=subprocess.STDOUT,
            )
            for i in range(self.count)
        ]
        try:
            self.wait(
                lambda: all(
                    self.root.joinpath(str(i) + ".ready").exists() for i in range(self.count)
                ),
                60,
            )
        except BaseException:
            self.__exit__(None, None, None)
            raise
        self.startup_seconds = time.monotonic() - start
        return self

    def wait(self, ready, seconds):
        deadline = time.monotonic() + seconds
        while not ready():
            if (
                any(p.poll() not in (None, 0) for p in self.processes)
                or time.monotonic() > deadline
            ):
                errors = [
                    self.root.joinpath(str(i) + ".log").read_text()[-4000:]
                    for i in range(self.count)
                ]
                raise RuntimeError("Persistent consumer failed: " + str(errors))
            time.sleep(0.01)

    def stage(self):
        phase = self.phase
        self.phase += 1
        began = time.perf_counter()
        self.root.joinpath("start-" + str(phase)).touch()
        self.wait(
            lambda: all(
                self.root.joinpath(str(phase) + "-" + str(i) + ".json").exists()
                for i in range(self.count)
            ),
            self.stage_wait_seconds,
        )
        rows = [
            json.loads(self.root.joinpath(str(phase) + "-" + str(i) + ".json").read_text())
            for i in range(self.count)
        ]
        self.records.extend(rows)
        return time.perf_counter() - began, rows

    def converge(self, fixture):
        projection, first = self.stage()
        indexing, second = self.stage()
        with fixture["admin"].connect() as c:
            names = (
                c.execute(
                    text(
                        "SELECT physical_index FROM platform.search_generation WHERE tenant_id=:t AND state IN ('building','active')"
                    ),
                    dict(t=fixture["tenants"][0]),
                )
                .scalars()
                .all()
            )
        began = time.perf_counter()
        for name in names:
            fixture["adapter"].refresh(name)
        _visibility, third = self.stage()
        return dict(
            projection_seconds=projection,
            index_write_seconds=indexing,
            visibility_seconds=time.perf_counter() - began,
            consumer_processes=self.count,
            initialization_seconds_before_bulk=self.startup_seconds,
            consumer_records=first + second + third,
            indexed_physical_documents=sum(x["completed"] for x in second),
            failed_attempts=sum(x["failed_attempts"] for x in first + second + third),
        )

    def __exit__(self, *args):
        if self.closed:
            return
        self.closed = True
        for p in self.processes:
            if p.poll() is None:
                p.terminate()
        for p in self.processes:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(timeout=10)
        for log in self.logs:
            log.close()
        self.log_tails = [
            self.root.joinpath(str(i) + ".log").read_text()[-5000:] for i in range(self.count)
        ]
        self.directory.cleanup()
