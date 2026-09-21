"""Atomic fenced publication of validated serving generations."""

from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None

TENANT = "tenant_id=current_setting('app.tenant_id',true)"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE platform.search_generation DROP CONSTRAINT search_generation_state_check"
    )
    op.execute("""ALTER TABLE platform.search_generation
      ADD CONSTRAINT search_generation_state_check CHECK
        (state IN ('creating','building','active','retained','retired')),
      ADD COLUMN retained_at timestamptz""")

    op.execute("DROP TRIGGER guard_generation_transition ON platform.search_generation")
    op.execute("DROP FUNCTION platform.guard_generation_transition()")
    op.execute("""CREATE FUNCTION platform.guard_generation_transition() RETURNS trigger
      LANGUAGE plpgsql AS $$ BEGIN
      IF ROW(NEW.placement_bucket,NEW.tenant_id,NEW.generation_id,NEW.physical_index,NEW.schema_version)
         IS DISTINCT FROM ROW(OLD.placement_bucket,OLD.tenant_id,OLD.generation_id,OLD.physical_index,OLD.schema_version)
      THEN RAISE EXCEPTION 'Generation identity is immutable'; END IF;
      IF NEW.state<>OLD.state THEN
        IF NOT ((OLD.state='creating' AND NEW.state IN ('building','retired')) OR
                (OLD.state='building' AND NEW.state IN ('active','retired')) OR
                (OLD.state='active' AND NEW.state IN ('retained','retired')) OR
                (OLD.state='retained' AND NEW.state='retired'))
        THEN RAISE EXCEPTION 'Invalid generation transition'; END IF;
        IF current_user='search_worker' AND NOT (OLD.state='creating' AND NEW.state='building')
        THEN RAISE EXCEPTION 'Only generation control may publish or retire generations'; END IF;
        IF NEW.version<>OLD.version+1 OR NEW.epoch<>OLD.epoch+
          (CASE WHEN NEW.state='retired' THEN 1 ELSE 0 END)
        THEN RAISE EXCEPTION 'Generation version or epoch mismatch'; END IF;
      ELSIF NEW.version<>OLD.version OR NEW.epoch<>OLD.epoch THEN
        RAISE EXCEPTION 'Generation version requires a lifecycle transition';
      END IF;
      RETURN NEW; END $$""")
    op.execute("""CREATE TRIGGER guard_generation_transition BEFORE UPDATE
      ON platform.search_generation FOR EACH ROW
      EXECUTE FUNCTION platform.guard_generation_transition()""")

    op.execute("""CREATE FUNCTION platform.resolve_generation_activation_placement(
      p_tenant text,p_source text)
      RETURNS TABLE(placement_bucket smallint,placement_epoch bigint)
      LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
        SELECT t.placement_bucket,t.placement_epoch FROM platform.tenant t
        WHERE t.tenant_id=p_tenant
          AND p_tenant=current_setting('app.tenant_id',true)
          AND p_source=current_setting('app.source_id',true)
          AND EXISTS (SELECT 1 FROM platform.ownership_scope s
            WHERE s.tenant_id=p_tenant AND s.source_id=p_source AND s.lifecycle_allowed)
      $$""")
    op.execute(
        "REVOKE ALL ON FUNCTION platform.resolve_generation_activation_placement FROM PUBLIC"
    )
    op.execute("""GRANT EXECUTE ON FUNCTION
      platform.resolve_generation_activation_placement TO search_app""")

    op.execute("""CREATE TABLE platform.generation_activation (
      placement_bucket smallint NOT NULL,tenant_id text NOT NULL,
      activation_request_id uuid NOT NULL,generation_id uuid NOT NULL,
      previous_generation_id uuid,generation_epoch bigint NOT NULL,
      previous_generation_epoch bigint,validation_completed_at timestamptz NOT NULL,
      validation_boundary_hash text NOT NULL CHECK
        (validation_boundary_hash ~ '^sha256:[0-9a-f]{64}$'),
      requested_by_source_id text NOT NULL,actor text NOT NULL,
      activated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY (placement_bucket,tenant_id,activation_request_id),
      UNIQUE (placement_bucket,tenant_id,generation_id),
      FOREIGN KEY (placement_bucket,tenant_id,generation_id)
        REFERENCES platform.search_generation ON DELETE RESTRICT,
      FOREIGN KEY (placement_bucket,tenant_id,previous_generation_id)
        REFERENCES platform.search_generation ON DELETE RESTRICT
    )""")
    op.execute("""CREATE INDEX generation_activation_history
      ON platform.generation_activation (tenant_id,activated_at DESC)""")
    op.execute("ALTER TABLE platform.generation_activation ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.generation_activation FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY generation_activation_app ON platform.generation_activation
      TO search_app USING (tenant_id=current_setting('app.tenant_id',true)
        AND requested_by_source_id=current_setting('app.source_id',true))
      WITH CHECK (tenant_id=current_setting('app.tenant_id',true)
        AND requested_by_source_id=current_setting('app.source_id',true))""")
    op.execute("GRANT SELECT,INSERT ON platform.generation_activation TO search_app")
    op.execute("""GRANT UPDATE(state,version,activated_at,retained_at)
      ON platform.search_generation TO search_app""")
    op.execute("""CREATE POLICY generation_activation_update ON platform.search_generation
      FOR UPDATE TO search_app USING (tenant_id=current_setting('app.tenant_id',true))
      WITH CHECK (tenant_id=current_setting('app.tenant_id',true))""")
    op.execute("""CREATE POLICY generation_transition_app ON platform.generation_transition
      FOR INSERT TO search_app WITH CHECK
        (tenant_id=current_setting('app.tenant_id',true))""")
    op.execute("GRANT INSERT ON platform.generation_transition TO search_app")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM platform.generation_activation) THEN
      RAISE EXCEPTION 'Retain immutable generation activation evidence'; END IF; END $$""")
    op.execute("REVOKE INSERT ON platform.generation_transition FROM search_app")
    op.execute("DROP POLICY generation_transition_app ON platform.generation_transition")
    op.execute("DROP POLICY generation_activation_update ON platform.search_generation")
    op.execute("REVOKE SELECT,INSERT ON platform.generation_activation FROM search_app")
    op.execute("DROP TABLE platform.generation_activation")
    op.execute("DROP FUNCTION platform.resolve_generation_activation_placement")
    op.execute(
        "REVOKE UPDATE(state,version,activated_at,retained_at) ON platform.search_generation FROM search_app"
    )
    op.execute("DROP TRIGGER guard_generation_transition ON platform.search_generation")
    op.execute("DROP FUNCTION platform.guard_generation_transition()")
    op.execute("ALTER TABLE platform.search_generation DROP COLUMN retained_at")
    op.execute(
        "ALTER TABLE platform.search_generation DROP CONSTRAINT search_generation_state_check"
    )
    op.execute("""ALTER TABLE platform.search_generation ADD CONSTRAINT
      search_generation_state_check CHECK (state IN ('creating','building','active','retired'))""")
    op.execute("""CREATE FUNCTION platform.guard_generation_transition() RETURNS trigger
      LANGUAGE plpgsql AS $$ BEGIN
      IF ROW(NEW.placement_bucket,NEW.tenant_id,NEW.generation_id,NEW.physical_index,NEW.schema_version)
         IS DISTINCT FROM ROW(OLD.placement_bucket,OLD.tenant_id,OLD.generation_id,OLD.physical_index,OLD.schema_version)
      THEN RAISE EXCEPTION 'Generation identity is immutable'; END IF;
      IF NEW.state<>OLD.state THEN
        IF NOT ((OLD.state='creating' AND NEW.state IN ('building','retired')) OR
                (OLD.state='building' AND NEW.state IN ('active','retired')) OR
                (OLD.state='active' AND NEW.state='retired'))
        THEN RAISE EXCEPTION 'Invalid generation transition'; END IF;
        IF current_user='search_worker' AND NOT (OLD.state='creating' AND NEW.state='building')
        THEN RAISE EXCEPTION 'Only the operator controls activation and retirement'; END IF;
        IF NEW.version<>OLD.version+1 OR NEW.epoch<>OLD.epoch+
          (CASE WHEN NEW.state='retired' THEN 1 ELSE 0 END)
        THEN RAISE EXCEPTION 'Generation version or epoch mismatch'; END IF;
      ELSIF NEW.version<>OLD.version OR NEW.epoch<>OLD.epoch THEN
        RAISE EXCEPTION 'Generation version requires a lifecycle transition';
      END IF;
      RETURN NEW; END $$""")
    op.execute("""CREATE TRIGGER guard_generation_transition BEFORE UPDATE
      ON platform.search_generation FOR EACH ROW
      EXECUTE FUNCTION platform.guard_generation_transition()""")
