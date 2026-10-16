"""Source-private compact canonical evidence for experimental exact search."""

from alembic import op

revision = "0066"
down_revision = "0065"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.exact_search_snapshot (
      tenant_id text NOT NULL,source_id text NOT NULL,token_hash text NOT NULL
        CHECK(token_hash ~ '^[0-9a-f]{64}$'),
      principal_id text NOT NULL,credential_version bigint NOT NULL CHECK(credential_version>0),
      ready boolean NOT NULL DEFAULT false,
      reserved_bytes bigint NOT NULL CHECK(reserved_bytes BETWEEN 1 AND 268435456),
      generation_id uuid,generation_version bigint,generation_epoch bigint,
      compiled_semantic_digest text,request_hash text,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),expires_at timestamptz NOT NULL,
      CHECK(expires_at>created_at AND expires_at<=created_at+interval '120 seconds'),
      CHECK(NOT ready OR (generation_id IS NOT NULL AND generation_version IS NOT NULL AND generation_epoch IS NOT NULL
        AND compiled_semantic_digest IS NOT NULL AND request_hash IS NOT NULL AND generation_version>0 AND generation_epoch>0
        AND compiled_semantic_digest ~ '^sha256:[0-9a-f]{64}$' AND request_hash ~ '^[0-9a-f]{64}$')),
      PRIMARY KEY(tenant_id,source_id,token_hash),
      FOREIGN KEY(tenant_id,source_id) REFERENCES platform.source_registration ON DELETE CASCADE
    )""")
    op.execute(
        "CREATE INDEX exact_search_snapshot_expiry ON platform.exact_search_snapshot(expires_at)"
    )
    op.execute("""CREATE TABLE platform.exact_search_snapshot_item (
      tenant_id text NOT NULL,source_id text NOT NULL,token_hash text NOT NULL,
      ordinal integer NOT NULL CHECK(ordinal BETWEEN 0 AND 999999),item_id text NOT NULL,
      proof jsonb NOT NULL CHECK(jsonb_typeof(proof)='object' AND octet_length(proof::text)<=8192),
      PRIMARY KEY(tenant_id,source_id,token_hash,ordinal),
      UNIQUE(tenant_id,source_id,token_hash,item_id),
      FOREIGN KEY(tenant_id,source_id,token_hash) REFERENCES platform.exact_search_snapshot ON DELETE CASCADE
    )""")
    scope = "tenant_id=current_setting('app.tenant_id',true) AND source_id=current_setting('app.source_id',true)"
    owner = "principal_id=current_setting('app.principal_id',true) AND credential_version=NULLIF(current_setting('app.credential_version',true),'')::bigint"
    for table in ("exact_search_snapshot", "exact_search_snapshot_item"):
        op.execute(f"ALTER TABLE platform.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE platform.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON platform.{table} FROM PUBLIC,search_worker")
        op.execute(f"GRANT SELECT,INSERT,DELETE ON platform.{table} TO search_app")
    op.execute(
        f"CREATE POLICY exact_snapshot_read ON platform.exact_search_snapshot FOR SELECT USING({scope})"
    )
    op.execute(
        f"CREATE POLICY exact_snapshot_insert ON platform.exact_search_snapshot FOR INSERT WITH CHECK({scope} AND {owner} AND NOT ready)"
    )
    op.execute(
        f"CREATE POLICY exact_snapshot_finish ON platform.exact_search_snapshot FOR UPDATE USING({scope} AND {owner} AND NOT ready) WITH CHECK({scope} AND {owner})"
    )
    op.execute("""GRANT UPDATE(ready,reserved_bytes,generation_id,generation_version,generation_epoch,
      compiled_semantic_digest,request_hash) ON platform.exact_search_snapshot TO search_app""")
    op.execute(f"""CREATE POLICY exact_snapshot_release ON platform.exact_search_snapshot FOR DELETE USING(
      {scope} AND (expires_at<=clock_timestamp() OR ({owner}
      AND token_hash=current_setting('app.release_cursor_hash',true))))""")
    parent = f"""EXISTS(SELECT 1 FROM platform.exact_search_snapshot s WHERE
      s.tenant_id=exact_search_snapshot_item.tenant_id AND s.source_id=exact_search_snapshot_item.source_id
      AND s.token_hash=exact_search_snapshot_item.token_hash AND {owner})"""
    op.execute(
        f"CREATE POLICY exact_item_read ON platform.exact_search_snapshot_item FOR SELECT USING({scope} AND {parent})"
    )
    building = parent[:-1] + " AND NOT s.ready AND s.expires_at>clock_timestamp())"
    op.execute(
        f"CREATE POLICY exact_item_insert ON platform.exact_search_snapshot_item FOR INSERT WITH CHECK({scope} AND {building})"
    )
    op.execute(
        f"CREATE POLICY exact_item_delete ON platform.exact_search_snapshot_item FOR DELETE USING({scope} AND {building})"
    )


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.exact_search_snapshot WHERE expires_at>clock_timestamp())
      THEN RAISE EXCEPTION 'Wait for exact search snapshots before downgrade'; END IF; END $$""")
    op.execute("DROP TABLE platform.exact_search_snapshot_item")
    op.execute("DROP TABLE platform.exact_search_snapshot")
