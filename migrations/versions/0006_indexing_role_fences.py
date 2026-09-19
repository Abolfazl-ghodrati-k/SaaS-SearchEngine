"""Keep generation activation with the operator and indexing snapshots immutable."""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("REVOKE INSERT,UPDATE ON platform.search_generation FROM search_worker")
    op.execute(
        "GRANT UPDATE (state,version,seed_cursor,seeding_complete) ON platform.search_generation TO search_worker"
    )
    op.execute("REVOKE UPDATE ON platform.index_work,platform.index_progress FROM search_worker")
    op.execute("""GRANT UPDATE (state,worker_id,lease_token,lease_until,attempts,next_attempt_at,
        last_error_code,completed_at) ON platform.index_work TO search_worker""")
    op.execute("""GRANT UPDATE (projection_revision,canonical_revision,incarnation,materialization_hash,indexed_at)
        ON platform.index_progress TO search_worker""")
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
          IF NEW.version<>OLD.version+1 OR NEW.epoch<>OLD.epoch+(CASE WHEN NEW.state='retired' THEN 1 ELSE 0 END)
          THEN RAISE EXCEPTION 'Generation version or epoch mismatch'; END IF;
        ELSIF NEW.version<>OLD.version OR NEW.epoch<>OLD.epoch THEN
          RAISE EXCEPTION 'Generation version requires a lifecycle transition';
        END IF;
        RETURN NEW; END $$""")
    op.execute("""CREATE TRIGGER guard_generation_transition BEFORE UPDATE ON platform.search_generation
        FOR EACH ROW EXECUTE FUNCTION platform.guard_generation_transition()""")


def downgrade() -> None:
    op.execute("DROP TRIGGER guard_generation_transition ON platform.search_generation")
    op.execute("DROP FUNCTION platform.guard_generation_transition()")
    op.execute("GRANT INSERT,UPDATE ON platform.search_generation TO search_worker")
    op.execute("GRANT UPDATE ON platform.index_work,platform.index_progress TO search_worker")
