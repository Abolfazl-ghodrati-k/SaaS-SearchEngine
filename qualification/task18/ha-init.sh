#!/usr/bin/env bash
set -euo pipefail
mkdir -p /archive
chown postgres:postgres /archive
printf '\nhost replication search_admin 0.0.0.0/0 scram-sha-256\n' >> "$PGDATA/pg_hba.conf"
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" --set=worker_password="$WORKER_DB_PASSWORD" <<'SQL'
SELECT set_config('bootstrap.worker_password', :'worker_password', false) IS NOT NULL AS configured;
DO $$ BEGIN
  EXECUTE format('CREATE ROLE search_worker LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS',current_setting('bootstrap.worker_password'));
END $$;
SQL
