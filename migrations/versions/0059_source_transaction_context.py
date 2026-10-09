"""One round trip establishes source context and verifies current registration."""

from alembic import op

revision = "0059"
down_revision = "0058"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # SECURITY INVOKER retains forced RLS. Sequential PL/pgSQL statements ensure
    # every GUC is installed before the source query initializes its RLS policy.
    op.execute("""CREATE FUNCTION platform.authenticate_source_context(
      p_tenant text,p_source text,p_principal text,p_version bigint) RETURNS boolean
      LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,platform AS $$ BEGIN
      PERFORM set_config('app.tenant_id',p_tenant,true),set_config('app.source_id',p_source,true),
        set_config('app.principal_id',p_principal,true),set_config('app.credential_version',p_version::text,true);
      RETURN EXISTS(SELECT FROM platform.source_registration
        WHERE tenant_id=p_tenant AND source_id=p_source AND active
        AND principal_id=p_principal AND credential_version=p_version);
      END $$""")
    op.execute(
        "REVOKE ALL ON FUNCTION platform.authenticate_source_context FROM PUBLIC,search_worker"
    )
    op.execute("GRANT EXECUTE ON FUNCTION platform.authenticate_source_context TO search_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION platform.authenticate_source_context")
