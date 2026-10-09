"""Bounded tenant serving proofs and immutable analyzer semantics 1.1."""

from alembic import op
from sqlalchemy import text

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None

NEW_RUNTIME = '{"analyzer":"catalog_text_v2","boolean_fields":["searchable"],"caller_filters":[],"caller_sorts":[],"char_mapping":["U+200C=>U+0020"],"dynamic":"strict","facets":[],"index_schema":"title-index-v1","internal_max_result_limit":100,"keyword_fields":["schema_version","tenant_id","item_id","incarnation","projection_hash","lifecycle"],"long_fields":["canonical_revision","projection_revision"],"mandatory_filters":["tenant_id=authenticated_tenant","lifecycle=active","searchable=true"],"number_of_replicas":0,"number_of_shards":1,"numeric_coercion":false,"pagination":"first_page_only_no_cursor","public_result_limit":20,"query_max_length":256,"query_normalization":"NFC_then_strip_reject_blank","runtime_contract_schema_version":"1.0","runtime_contract_version":"fixed_catalog_runtime/1.1","search_mode":"match_default_or","searchable_fields":["title"],"sort":["_score:desc","item_id:asc"],"surface":"catalog","token_filters":["lowercase","decimal_digit","arabic_normalization","persian_normalization"],"tokenizer":"standard","visibility":"canonical_active_incarnation_revision_and_visibility_proof"}'
NEW_DIGEST = "sha256:405c38d10ebfded5625f284f920951c3c683511eb0df8f08855c9bcbd13186f4"

OLD_BASELINE_CHECKS = {
    "fixed_runtime_semantics": 'CHECK (((kind <> \'legacy_fixed_runtime\'::text) OR ((runtime_contract = \'{"sort": ["_score:desc", "item_id:asc"], "facets": [], "dynamic": "strict", "surface": "catalog", "analyzer": "catalog_text_v1", "tokenizer": "standard", "pagination": "first_page_only_no_cursor", "visibility": "canonical_active_incarnation_revision_and_visibility_proof", "long_fields": ["canonical_revision", "projection_revision"], "search_mode": "match_default_or", "caller_sorts": [], "char_mapping": ["U+200C=>U+0020"], "index_schema": "title-index-v1", "token_filters": ["lowercase", "decimal_digit", "arabic_normalization", "persian_normalization"], "boolean_fields": ["searchable"], "caller_filters": [], "keyword_fields": ["schema_version", "tenant_id", "item_id", "incarnation", "projection_hash", "lifecycle"], "number_of_shards": 1, "numeric_coercion": false, "query_max_length": 256, "mandatory_filters": ["tenant_id=authenticated_tenant", "lifecycle=active", "searchable=true"], "searchable_fields": ["title"], "number_of_replicas": 0, "public_result_limit": 20, "query_normalization": "NFC_then_strip_reject_blank", "runtime_contract_version": "fixed_catalog_runtime/1.0", "internal_max_result_limit": 100, "runtime_contract_schema_version": "1.0"}\'::jsonb) AND (baseline_semantic_digest = \'sha256:2b34d46d03e90579b996cb8664be638d1ab828dc6a89b4f381b4d22eb43deab9\'::text))))',
    "serving_baseline_check": "CHECK ((((kind = 'legacy_fixed_runtime'::text) AND (runtime_contract IS NOT NULL) AND (jsonb_typeof(runtime_contract) = 'object'::text) AND (NOT ((runtime_contract ->> 'runtime_contract_schema_version'::text) IS DISTINCT FROM '1.0'::text)) AND (NOT ((runtime_contract ->> 'runtime_contract_version'::text) IS DISTINCT FROM 'fixed_catalog_runtime/1.0'::text)) AND (registry_id IS NULL) AND (registry_revision IS NULL) AND (registry_semantic_digest IS NULL) AND (compilation_id IS NULL) AND (compiler_version IS NULL) AND (artifact_schema_version IS NULL) AND (compiled_semantic_digest IS NULL)) OR ((kind = 'compiled_registry_runtime'::text) AND (runtime_contract IS NULL) AND (registry_id IS NOT NULL) AND (registry_revision IS NOT NULL) AND (registry_semantic_digest IS NOT NULL) AND (compilation_id IS NOT NULL) AND (compiler_version IS NOT NULL) AND (artifact_schema_version IS NOT NULL) AND (compiled_semantic_digest IS NOT NULL) AND (baseline_semantic_digest = compiled_semantic_digest))))",
}


def compiler_constraints(new: bool) -> None:
    connection = op.get_bind()
    rows = (
        connection.execute(
            text("""SELECT c.conname,t.relname,pg_get_constraintdef(c.oid) AS definition
      FROM pg_constraint c JOIN pg_class t ON t.oid=c.conrelid
      JOIN pg_namespace n ON n.oid=t.relnamespace
      WHERE n.nspname='platform' AND c.contype='c'
        AND pg_get_constraintdef(c.oid) LIKE '%compiler_version =%'
      """)
        )
        .mappings()
        .all()
    )
    original = "compiler_version = '1.0'::text"
    expanded = "compiler_version = ANY (ARRAY['1.0'::text, '1.1'::text])"
    for row in rows:
        definition = (
            row["definition"].replace(original, expanded)
            if new
            else row["definition"].replace(expanded, original)
        )
        op.execute(f'ALTER TABLE platform.{row["relname"]} DROP CONSTRAINT "{row["conname"]}"')
        op.execute(
            f'ALTER TABLE platform.{row["relname"]} ADD CONSTRAINT "{row["conname"]}" {definition}'
        )


def cleanup_snapshot_compatibility(new: bool) -> None:
    definition = (
        op.get_bind()
        .execute(
            text(
                "SELECT pg_get_functiondef('platform.generation_cleanup_eligible(text,uuid)'::regprocedure)"
            )
        )
        .scalar_one()
    )
    for prefix in ("r", "a"):
        original = f"{prefix}.generation_snapshot"
        normalized = f"({original} || jsonb_build_object('analyzer_version',COALESCE({original}->>'analyzer_version','1.0')))"
        definition = (
            definition.replace(original, normalized)
            if new
            else definition.replace(normalized, original)
        )
    op.execute(definition)


def upgrade() -> None:
    compiler_constraints(True)
    cleanup_snapshot_compatibility(True)
    op.execute("""ALTER TABLE platform.search_generation ADD COLUMN analyzer_version text
      NOT NULL DEFAULT '1.0' CHECK (analyzer_version IN ('1.0','1.1'))""")
    op.execute("""CREATE FUNCTION platform.guard_analyzer_version() RETURNS trigger
      LANGUAGE plpgsql AS $$ BEGIN
      IF TG_OP='UPDATE' AND NEW.analyzer_version IS DISTINCT FROM OLD.analyzer_version THEN
        RAISE EXCEPTION 'Generation analyzer provenance is immutable'; END IF;
      IF TG_OP='INSERT' AND NEW.generation_plan_id IS NOT NULL THEN
        NEW.analyzer_version := NEW.compiler_version;
      END IF;
      IF NEW.generation_plan_id IS NOT NULL AND NEW.analyzer_version IS DISTINCT FROM NEW.compiler_version THEN
        RAISE EXCEPTION 'Analyzer provenance does not match compilation'; END IF;
      RETURN NEW; END $$""")
    op.execute("""CREATE TRIGGER guard_analyzer_version BEFORE INSERT OR UPDATE
      ON platform.search_generation FOR EACH ROW EXECUTE FUNCTION platform.guard_analyzer_version()""")
    # Preserve both exact frozen contracts, not arbitrary JSON or newer live defaults.
    rows = (
        op.get_bind()
        .execute(
            text("""SELECT conname,pg_get_constraintdef(oid) AS definition
      FROM pg_constraint WHERE conrelid='platform.serving_baseline'::regclass
        AND contype='c' AND pg_get_constraintdef(oid) LIKE '%fixed_catalog_runtime/1.0%'""")
        )
        .mappings()
        .all()
    )
    for row in rows:
        definition = row["definition"]
        if row["conname"] == "fixed_runtime_semantics":
            definition = (
                definition[:-1]
                + f" OR (kind='legacy_fixed_runtime' AND runtime_contract='{NEW_RUNTIME}'::jsonb AND baseline_semantic_digest='{NEW_DIGEST}'))"
            )
        else:
            definition = (
                "CHECK ("
                + definition[7:-1]
                + " OR "
                + definition[7:-1].replace("fixed_catalog_runtime/1.0", "fixed_catalog_runtime/1.1")
                + ")"
            )
        op.execute(f'ALTER TABLE platform.serving_baseline DROP CONSTRAINT "{row["conname"]}"')
        op.get_bind().exec_driver_sql(
            f'ALTER TABLE platform.serving_baseline ADD CONSTRAINT "{row["conname"]}" {definition}'
        )
    op.execute("""CREATE FUNCTION platform.guard_baseline_analyzer() RETURNS trigger
      LANGUAGE plpgsql AS $$ BEGIN
      IF NOT EXISTS (SELECT FROM platform.search_generation g WHERE g.tenant_id=NEW.tenant_id
        AND g.generation_id=NEW.generation_id AND
        NEW.runtime_contract->>'runtime_contract_version' = 'fixed_catalog_runtime/' || g.analyzer_version)
      THEN RAISE EXCEPTION 'Serving baseline analyzer provenance mismatch'; END IF;
      RETURN NEW; END $$""")
    op.execute("""CREATE TRIGGER guard_baseline_analyzer BEFORE INSERT ON platform.serving_baseline
      FOR EACH ROW EXECUTE FUNCTION platform.guard_baseline_analyzer()""")
    op.execute("""CREATE FUNCTION platform.search_candidate_proofs(p_tenant text,p_generation uuid,p_items text[])
      RETURNS TABLE(item_id text,projection_revision bigint,canonical_revision bigint,
        incarnation uuid,materialization_hash text,title text)
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
      BEGIN
      IF p_tenant IS DISTINCT FROM current_setting('app.tenant_id',true)
        OR p_items IS NULL OR cardinality(p_items) NOT BETWEEN 1 AND 100
        OR array_ndims(p_items)<>1
        OR EXISTS (SELECT FROM unnest(p_items) i WHERE i IS NULL OR length(i) NOT BETWEEN 1 AND 128)
        OR NOT EXISTS (SELECT FROM platform.source_registration s WHERE s.tenant_id=p_tenant
          AND s.source_id=current_setting('app.source_id',true) AND s.active
          AND s.principal_id=current_setting('app.principal_id',true)
          AND s.credential_version::text=current_setting('app.credential_version',true))
      THEN RETURN; END IF;
      RETURN QUERY SELECT v.item_id,v.projection_revision,v.canonical_revision,v.incarnation,
        v.materialization_hash,c.metadata->>'title'
        FROM platform.visibility_progress v JOIN platform.canonical_item c
          USING (placement_bucket,tenant_id,item_id)
        JOIN platform.search_generation g USING (placement_bucket,tenant_id,generation_id)
        WHERE v.tenant_id=p_tenant AND v.generation_id=p_generation AND v.item_id=ANY(p_items)
          AND c.lifecycle='active' AND c.incarnation=v.incarnation
          AND c.head_revision=v.canonical_revision;
      END $$""")
    op.execute("REVOKE ALL ON FUNCTION platform.search_candidate_proofs FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION platform.search_candidate_proofs TO search_app")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM platform.search_generation WHERE analyzer_version<>'1.0')
      OR EXISTS (SELECT FROM platform.lexical_registry_compilation WHERE compiler_version<>'1.0')
      OR EXISTS (SELECT FROM platform.serving_baseline WHERE runtime_contract->>'runtime_contract_version'='fixed_catalog_runtime/1.1')
      THEN RAISE EXCEPTION 'Retain analyzer 1.1 provenance; downgrade refused'; END IF; END $$""")
    op.execute("DROP FUNCTION platform.search_candidate_proofs")
    op.execute("DROP TRIGGER guard_baseline_analyzer ON platform.serving_baseline")
    op.execute("DROP FUNCTION platform.guard_baseline_analyzer")
    op.execute("DROP TRIGGER guard_analyzer_version ON platform.search_generation")
    op.execute("DROP FUNCTION platform.guard_analyzer_version")
    op.execute("ALTER TABLE platform.search_generation DROP COLUMN analyzer_version")
    compiler_constraints(False)
    cleanup_snapshot_compatibility(False)
    for name, definition in OLD_BASELINE_CHECKS.items():
        op.execute(f'ALTER TABLE platform.serving_baseline DROP CONSTRAINT "{name}"')
        op.get_bind().exec_driver_sql(
            f'ALTER TABLE platform.serving_baseline ADD CONSTRAINT "{name}" {definition}'
        )
