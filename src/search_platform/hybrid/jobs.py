"""Bind, pause, resume and inspect generation embedding work using worker credentials."""

import argparse
import json
import sys
from uuid import UUID

from pydantic import ValidationError

from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.evaluation.cli import read
from search_platform.hybrid import store
from search_platform.hybrid.contracts import EmbeddingManifest
from search_platform.infrastructure.database import build_engine, check_database


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("bind", "pause", "resume", "status"))
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--generation", required=True, type=UUID)
    parser.add_argument("--manifest")
    parser.add_argument("--enable", action="store_true", help="enable a newly created binding")
    args = parser.parse_args(argv)
    if (args.action == "bind") != (args.manifest is not None) or (
        args.enable and args.action != "bind"
    ):
        parser.error("--manifest is required only for bind; --enable is allowed only with bind")
    engine = build_engine(Settings())
    try:
        check_database(engine)
        if args.action == "bind":
            store.bind(
                engine,
                args.tenant,
                args.generation,
                read(args.manifest, EmbeddingManifest),
                enabled=args.enable,
            )
        elif args.action in ("pause", "resume"):
            store.set_enabled(engine, args.tenant, args.generation, args.action == "resume")
        print(json.dumps(store.status(engine, args.tenant, args.generation)))
    except AcceptanceError as exc:
        print(exc.error.code, file=sys.stderr)
        return 2
    except ValidationError as exc:
        print(json.dumps(exc.errors(include_input=False, include_context=False)), file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
