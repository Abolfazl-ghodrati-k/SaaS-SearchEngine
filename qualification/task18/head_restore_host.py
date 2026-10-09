"""Actual current-head dump/restore on the already promoted owned HA writer."""

import hashlib
import json
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "docs/p1/task18-evidence"
RUNTIME = EVIDENCE / "restore-runtime"
HA = [
    "docker",
    "compose",
    "--env-file",
    ".env.example",
    "-f",
    "qualification/task18/ha.compose.yaml",
    "-f",
    "qualification/task18/ha-rejoin.compose.yaml",
]
TEST = [
    "docker",
    "compose",
    "--env-file",
    ".env.example",
    "-f",
    "compose.yaml",
    "-f",
    "qualification/task18/restore.compose.yaml",
    "--profile",
    "test",
    "run",
    "--rm",
    "--no-deps",
    "tests",
]
A = "task18-ha-standby-a-1"


def main():
    commands = []
    began = time.monotonic()
    log = EVIDENCE / "finish-final-head0061-restore.log"
    assert not log.exists()
    with log.open("w") as output:

        def run(argv):
            commands.append(argv)
            subprocess.run(
                argv, cwd=ROOT, stdout=output, stderr=subprocess.STDOUT, check=True, timeout=300
            )

        run(HA + ["up", "-d", "--no-deps", "standby-a", "standby-b", "primary"])
        deadline = time.monotonic() + 180
        while True:
            probe = subprocess.run(
                [
                    "docker",
                    "exec",
                    A,
                    "psql",
                    "-h",
                    "localhost",
                    "-U",
                    "search_admin",
                    "-d",
                    "search_restore",
                    "-At",
                    "-c",
                    "SELECT NOT pg_is_in_recovery() AND EXISTS(SELECT FROM pg_stat_replication WHERE application_name='standby_b' AND state='streaming' AND sync_state='sync')",
                ],
                capture_output=True,
                text=True,
            )
            if probe.returncode == 0 and probe.stdout.strip() == "t":
                break
            if time.monotonic() > deadline:
                raise TimeoutError("Promoted writer/direct synchronous replica readiness")
            time.sleep(1)
        run(
            TEST
            + [
                "python",
                "-c",
                "import os,subprocess; os.environ['DATABASE_URL']=os.environ['TEST_ADMIN_URL'].replace('@primary:', '@standby-a:'); subprocess.run(['alembic','upgrade','head'],check=True)",
            ]
        )
        run(TEST + ["python", "/app/qualification/task18/head_restore.py", "prepare"])
        run(
            [
                "docker",
                "exec",
                A,
                "bash",
                "-euc",
                "pg_dump -h localhost -U search_admin -Fc search_restore > /tmp/task18-final-head.dump",
            ]
        )
        backup = RUNTIME / "canonical-head0061.dump"
        assert not backup.exists()
        run(["docker", "cp", A + ":/tmp/task18-final-head.dump", str(backup)])
        manifest = json.loads((RUNTIME / "final-head-backup-manifest.json").read_text())
        database = manifest["database"]
        assert database.startswith("task18_final_restore_") and all(
            c.isalnum() or c == "_" for c in database
        )
        run(["docker", "exec", A, "createdb", "-h", "localhost", "-U", "search_admin", database])
        run(
            [
                "docker",
                "exec",
                A,
                "pg_restore",
                "-h",
                "localhost",
                "-U",
                "search_admin",
                "--exit-on-error",
                "-d",
                database,
                "/tmp/task18-final-head.dump",
            ]
        )
        run(TEST + ["python", "/app/qualification/task18/head_restore.py", "verify"])
        run(["docker", "exec", A, "dropdb", "-h", "localhost", "-U", "search_admin", database])
        run(
            [
                "docker",
                "exec",
                A,
                "psql",
                "-h",
                "localhost",
                "-U",
                "search_admin",
                "-d",
                "search_restore",
                "-At",
                "-c",
                "SELECT json_agg(json_build_object('application',application_name,'state',state,'sync',sync_state,'replay_lsn',replay_lsn)) FROM pg_stat_replication",
            ]
        )
        run(HA + ["stop", "primary", "standby-a", "standby-b"])
    result = dict(
        commands=commands,
        exit_code=0,
        seconds=time.monotonic() - began,
        head=manifest["evidence"]["head"],
        backup=backup.name,
        sha256=hashlib.sha256(backup.read_bytes()).hexdigest(),
        isolated_clone_dropped=database,
        owned_HA_volumes_retained=True,
    )
    (EVIDENCE / "finish-final-head0061-restore-execution.json").write_text(
        json.dumps(result, indent=2)
    )
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
