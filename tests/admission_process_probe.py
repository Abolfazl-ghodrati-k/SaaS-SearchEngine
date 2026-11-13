"""One finite independently connected indexed acquisition; no HTTP/engine work."""

import json
import sys

from sqlalchemy import create_engine, text

from search_platform.contracts.errors import AcceptanceError
from search_platform.tenancy.authentication import Claims, authenticated_transaction


def main():
    data = json.loads(sys.stdin.read())
    engine = create_engine(data["url"])
    try:
        with authenticated_transaction(
            engine, Claims.model_validate(data["claims"]), compact=True
        ) as (c, _):
            lease = c.execute(
                text("SELECT platform.acquire_indexed_budget(NULL,CAST(:operation AS jsonb))"),
                {"operation": json.dumps(data["operation"])},
            ).scalar_one()
        print(json.dumps({"lease": str(lease) if lease else None}))
    except AcceptanceError as exc:
        print(json.dumps({"error": exc.error.code}))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
