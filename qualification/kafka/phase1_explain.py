"""Read-only representative plans under the real app role and compact tenant scope."""

import json
from pathlib import Path

from phase1_runtime import fingerprint
from sqlalchemy import event, text

from search_platform.configuration import compiled_index_construction as compiled
from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine
from search_platform.search.indexed import _authority
from search_platform.tenancy.authentication import Claims, authenticated_transaction


def main():
    state = json.loads(Path("/evidence/state.json").read_text())
    customer = state["customers"][0]
    import time

    now = int(time.time())
    claims = Claims(
        sub=customer["principal"],
        tenant_id=customer["tenant"],
        source_id=customer["source"],
        credential_version=customer["credential_version"],
        iat=now,
        nbf=now,
        exp=now + 300,
    )
    engine = build_engine(Settings())
    plans = []

    @event.listens_for(engine, "before_cursor_execute")
    def explain(connection, cursor, statement, parameters, context, many):
        if statement.startswith("SELECT") and "FROM platform." in statement:
            with connection.connection.cursor() as diagnostic:
                diagnostic.execute(
                    "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + statement, parameters
                )
                plans.append(
                    {
                        "fingerprint": fingerprint(statement)[0],
                        "statement": fingerprint(statement)[1],
                        "plan": diagnostic.fetchone()[0],
                    }
                )

    try:
        with authenticated_transaction(engine, claims, compact=True) as (connection, _):
            role = connection.execute(
                text("SELECT current_user, current_setting('app.tenant_id')")
            ).fetchone()
            generation, _ = _authority(connection, claims)
            compiled._verify_plan_binding(connection, generation)
            compiled._load_artifact(connection, generation)
        print(
            json.dumps({"role": role[0], "tenant": role[1], "plans": plans}, default=str),
            flush=True,
        )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
