# Targeted documentation consultation

Installed in both local environment and frozen c11c3d5 runtime: SQLAlchemy 2.0.52, psycopg 3.3.5, FastAPI 0.141.1, Starlette 1.6.0, AnyIO 4.15.1, HTTPX 0.28.1, Uvicorn 0.52.4. Runtime identities are in each `api.log.gz` (`phase1_identity`).

Context7 resolve: SQLAlchemy → `/websites/sqlalchemy_en_20_core`.
One query: does `Engine.connect()` retain a DBAPI connection until close despite commit, where does pre-ping occur, and are worker pools independent?

Returned official documentation:
- https://docs.sqlalchemy.org/en/20/core/connections.html — Connection context completion closes the Connection and returns underlying DBAPI resources; close rolls back an active transaction. Commit alone is not pool return.
- https://docs.sqlalchemy.org/en/20/core/pooling.html — pre-ping runs when checking a connection out; pool resources crossing process boundaries require explicit management.

Independent per-process pools confirmed directly by application lifespan `build_engine` per worker, startup identities, and observed database sessions, rather than inferred from the documentation snippet. Installed `PGDialect_psycopg.do_ping` and `QueuePool._do_get` were inspected: warm ping uses autocommit SELECT 1; the underlying queue's get is the blocking slot wait. `library-source-notes.json` retains selected installed interfaces, including FastAPI sync dispatch and Starlette AnyIO dispatch. No entire documentation library retrieved; no repeated questions. No Psycopg pool is used here: SQLAlchemy owns QueuePool over Psycopg connections.
