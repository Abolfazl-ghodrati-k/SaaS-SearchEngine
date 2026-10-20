# Focused documentation decisions

Local/runtime versions inspected before retrieval: PostgreSQL17.9, SQLAlchemy2.0.52, Psycopg3.3.5, FastAPI0.141.1, Starlette1.6.0, AnyIO4.15.1, HTTPX0.28.1, Uvicorn0.52.4. Dependencies/lock unchanged. Phase1 SQLAlchemy connection/pool documentation reused from `../phase-1/context7-notes.md`.

One Context7 resolve (PostgreSQL17) and one focused query using `/websites/postgresql_17`: sequential volatile PL/pgSQL commands after advisory-lock waiting, invoker RLS and explicit search_path.

- https://www.postgresql.org/docs/17/xfunc-volatility.html: VOLATILE functions obtain fresh snapshots for each internal query. Helper0082 explicitly uses VOLATILE; quota is queried after lock acquisition, not in one optimizer-reordered CTE snapshot.
- https://www.postgresql.org/docs/17/transaction-iso.html: READ COMMITTED uses command snapshots including prior committed transactions. Concurrency regression verifies bounded cursor quota.
- https://www.postgresql.org/docs/17/applevel-consistency.html: explicit locks must be considered with snapshot lifetime; no REPEATABLE READ assumption introduced.
- https://www.postgresql.org/docs/17/sql-createfunction.html and https://www.postgresql.org/docs/17/ddl-rowsecurity.html: explicit security semantics/search paths and invoker privileges/RLS. New helper is SECURITY INVOKER with pg_catalog,pg_temp search_path; all platform objects fully qualified; no new definer bypass or table grant. Existing narrow all-credential count function remains unchanged.

No external documentation was queried for facts established by repository source or runtime measurements. Python cache behavior is tested locally; no new library/API was adopted.
