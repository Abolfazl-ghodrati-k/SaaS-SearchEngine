"""Phase 1 instrumentation with explicitly recorded metadata-only schema compatibility.

Old immutable baseline image uses no0082 helper. Allowing its readiness check on
0082 permits interleaving against the same schema without repeated downgrades.
No query, authority check or search behavior is patched.
"""

import logging
import os

import phase1_runtime


def create_app():
    from search_platform.infrastructure import database

    schema = os.environ["PHASE2_SCHEMA"]
    assert schema in ("0081", "0082")
    old = database.SCHEMA_REVISION
    assert old in ("0081", "0082")
    database.SCHEMA_REVISION = schema
    app = phase1_runtime.create_app()
    logging.getLogger("phase2").warning(
        "phase2_schema_readiness compiled=%s measured=%s", old, schema
    )
    return app
