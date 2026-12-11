"""Private vector contract, engine protocol and generation-fenced publication.

Real DB: HYBRID_TEST_ADMIN_URL. Optional real engine: HYBRID_TEST_OPENSEARCH_URL.
The protocol adapter is synthetic and cannot qualify actual ANN behavior.
"""

import copy
import hashlib
import json
import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from alembic import command
from pydantic import ValidationError
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import DBAPIError
from test_hybrid_jobs import manifest, materialize
from test_hybrid_jobs import pg as pg

from search_platform.configuration import (
    generation_construction,
    generation_planning,
    lexical_registry_activation_store,
    lexical_registry_compilation_store,
    lexical_registry_store,
    serving_compatibility,
)
from search_platform.configuration.hybrid import HybridSettings
from search_platform.configuration.lexical_registry import normalize
from search_platform.configuration.lexical_registry_compilation import compile_registry
from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.generation_planning import GenerationPlanRequest
from search_platform.contracts.lexical_registry import (
    LexicalRegistryActivationRequest,
    LexicalRegistryCandidate,
    LexicalRegistryCompilationRequest,
    LexicalRegistryPublicationRequest,
)
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.contracts.serving_baseline import ServingCompatibilityRequest
from search_platform.hybrid import ann, store, vector_store, vector_worker
from search_platform.hybrid.vector_contract import (
    HASH_FIELD,
    INPUT_FIELD,
    SOURCE_FIELD,
    VECTOR_FIELD,
    VectorTarget,
    document,
    document_version,
)
from search_platform.hybrid.vector_engine import VectorEngine
from search_platform.indexing.document import canonical_json, identity
from search_platform.infrastructure.local_provision import provision
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.projection.store import LeaseLost, worker_transaction
from search_platform.tenancy.authentication import Claims


def candidate():
    return LexicalRegistryCandidate.model_validate(
        {
            "schema_version": "1.0",
            "registry_id": "vector-test",
            "revision": 1,
            "fields": [
                {"name": "title", "path": "title", "type": "text", "searchable": True},
                *[
                    {"name": name, "path": path, "type": kind, "filterable": True}
                    for name, path, kind in (
                        ("brand", "brand_id", "keyword"),
                        ("category", "category_direct_ids", "keyword"),
                        ("seller", "offers.seller_id", "keyword"),
                        ("stock", "offers.stock_state", "keyword"),
                        ("price", "offers.price_amount", "long"),
                    )
                ],
                {"name": "sku", "path": "identifiers", "type": "keyword", "searchable": True},
                {
                    "name": "size",
                    "path": "attributes.value_ids",
                    "type": "keyword",
                    "filterable": True,
                    "attribute_key": "size",
                },
            ],
        }
    )


def target():
    return VectorTarget(
        "vector-tenant",
        0,
        uuid4(),
        2,
        1,
        1,
        manifest(),
        compile_registry(normalize(candidate()), "1.1"),
    )


def config(**overrides):
    return HybridSettings(
        **{
            "search_hybrid_enabled": True,
            "search_hybrid_vector_enabled": True,
            "search_hybrid_embedding_url": "http://encoder/v1/embeddings",
            **overrides,
        }
    )


def row_for(target, item="a", revision=1, vector=None, lifecycle="active", catalog=None):
    incarnation = uuid4()
    materialization = {
        "schema_version": "item-title-v1",
        "tenant_id": target.tenant_id,
        "item_id": item,
        "incarnation": str(incarnation),
        "lifecycle": lifecycle,
        "metadata": {} if lifecycle == "tombstoned" else {"title": "unrelated lexical title"},
    }
    if catalog is not None:
        materialization["catalog"] = catalog
    return {
        "placement_bucket": 0,
        "tenant_id": target.tenant_id,
        "item_id": item,
        "source_id": "source",
        "incarnation": incarnation,
        "projection_revision": revision,
        "source_head_revision": revision,
        "content_hash": "sha256:"
        + hashlib.sha256(canonical_json(materialization).encode()).hexdigest(),
        "document": materialization,
        "input_sha256": "sha256:" + "b" * 64,
        "vector": vector,
    }


class ProtocolEngine:
    def __init__(self):
        self.resources, self.documents, self.calls = {}, {}, []
        self.lose_write_ack = False
        self.search_payload = None
        self.on_request = None

    def request(self, method, path, **kwargs):
        if self.on_request:
            self.on_request(method, path, kwargs)
        self.calls.append((method, path, kwargs))
        parts = path.strip("/").split("/")
        name = parts[0]
        if len(parts) == 1:
            if method == "GET":
                return (
                    httpx.Response(200, json={name: copy.deepcopy(self.resources[name])})
                    if name in self.resources
                    else httpx.Response(404)
                )
            assert method == "PUT" and name not in self.resources
            body = copy.deepcopy(kwargs["json"])
            self.resources[name] = {
                "mappings": body["mappings"],
                "settings": {"index": {**body["settings"], "uuid": str(uuid4())}},
                "aliases": {},
            }
            return httpx.Response(200, json={"acknowledged": True})
        if parts[1] == "_refresh":
            return httpx.Response(200, json={"_shards": {"total": 1, "successful": 1, "failed": 0}})
        if parts[1] == "_search":
            return httpx.Response(200, json=self.search_payload)
        assert parts[1] == "_doc"
        key = (name, parts[2])
        if method == "PUT":
            version = kwargs["params"]["version"]
            if key in self.documents and self.documents[key]["_version"] >= version:
                return httpx.Response(409)
            source = copy.deepcopy(kwargs["json"])
            source.pop(VECTOR_FIELD, None)
            self.documents[key] = {
                "_index": name,
                "_id": parts[2],
                "_version": version,
                "_source": source,
            }
            if self.lose_write_ack:
                self.lose_write_ack = False
                raise EngineFailure("ENGINE_UNAVAILABLE")
            return httpx.Response(
                201, json={k: v for k, v in self.documents[key].items() if k != "_source"}
            )
        return (
            httpx.Response(200, json=self.documents[key])
            if key in self.documents
            else httpx.Response(404)
        )


def result_payload(target, row, **overrides):
    body = document(target, row)
    source = {
        key: body[key]
        for key in (
            "tenant_id",
            "item_id",
            "incarnation",
            "projection_revision",
            "projection_hash",
            INPUT_FIELD,
            SOURCE_FIELD,
        )
    }
    return {
        "timed_out": False,
        "_shards": {"total": 1, "successful": 1, "failed": 0},
        "hits": {
            "hits": [
                {
                    "_index": target.name,
                    "_id": identity(target.tenant_id, row["item_id"]),
                    "_score": 1.0,
                    "_source": source,
                }
            ]
        },
        **overrides,
    }


def test_default_off_and_protected_identity_make_no_engine_or_database_calls():
    adapter, engine = Mock(), Mock()
    ctx = target()
    assert not vector_worker.run_once(
        engine, adapter, HybridSettings(), ctx.tenant_id, ctx.generation_id
    )
    assert (
        ann.candidates(
            adapter,
            HybridSettings(),
            ctx,
            "uuid",
            ProfileSearchRequest(q="test"),
            [1.0, 0.0],
            ctx.manifest.space_id,
            source_ids=("source",),
            now=datetime.now(timezone.utc),
        )
        == ()
    )
    request = ProfileSearchRequest(
        q="A15", protected_identifiers=[{"field": "sku", "value": "A15"}]
    )
    assert (
        ann.candidates(
            adapter,
            config(),
            ctx,
            "uuid",
            request,
            [1.0, 0.0],
            ctx.manifest.space_id,
            source_ids=("source",),
            now=datetime.now(timezone.utc),
        )
        == ()
    )
    assert not adapter.method_calls and not engine.method_calls


def test_vector_settings_require_explicit_master_and_valid_budgets():
    with pytest.raises(ValidationError):
        HybridSettings(search_hybrid_vector_enabled=True)
    for name, value in (
        ("search_hybrid_ann_candidates", 1001),
        ("search_hybrid_ann_timeout_ms", 0),
        ("search_hybrid_vector_response_bytes", 1023),
    ):
        with pytest.raises(ValidationError):
            config(**{name: value})


def test_generation_model_and_control_fences_have_distinct_resource_names():
    ctx = target()
    names = {
        ctx.name,
        replace(ctx, generation_version=3).name,
        replace(ctx, generation_epoch=2).name,
        replace(ctx, control_epoch=2).name,
        replace(ctx, tenant_id="foreign").name,
        replace(ctx, manifest=manifest(artifact_sha256="sha256:" + "c" * 64)).name,
    }
    assert len(names) == 6
    assert ctx.mapping["mappings"]["properties"][VECTOR_FIELD]["method"]["engine"] == "lucene"
    assert ctx.mapping["mappings"]["_source"]["excludes"] == [VECTOR_FIELD]


def test_placeholder_then_vector_then_tombstone_have_strictly_increasing_versions():
    ctx = target()
    row = row_for(ctx, vector=[1.0, 0.0])
    full = document(ctx, row)
    row["vector"] = None
    assert VECTOR_FIELD not in document(ctx, row)
    assert full[HASH_FIELD] != document(ctx, row)[HASH_FIELD]
    assert document_version(1, False) < document_version(1, True) < document_version(2, False)
    tombstone = document(ctx, row_for(ctx, revision=2, vector=[1.0, 0.0], lifecycle="tombstoned"))
    assert not tombstone["searchable"] and VECTOR_FIELD not in tombstone
    for revision in (0, 2**62, True):
        with pytest.raises(ValueError):
            document_version(revision, True)


def test_engine_reconciles_duplicate_and_lost_ack_and_rejects_stale_write():
    ctx, adapter = target(), ProtocolEngine()
    service = VectorEngine(adapter)
    uuid = service.ensure(ctx, None)
    body = document(ctx, row_for(ctx, vector=[1.0, 0.0]))
    adapter.lose_write_ack = True
    assert service.write(ctx, uuid, body, 3)
    assert service.write(ctx, uuid, body, 3)
    newer = document(ctx, row_for(ctx, revision=2, vector=None))
    assert service.write(ctx, uuid, newer, 4)
    assert not service.write(ctx, uuid, body, 3)
    service.refresh(ctx, uuid)
    assert sum(method == "PUT" and path == "/" + ctx.name for method, path, _ in adapter.calls) == 1


@pytest.mark.parametrize(
    "drift", ["uuid", "alias", "dimension", "space", "knn", "meta", "filter_field"]
)
def test_engine_rejects_foreign_or_recreated_or_incompatible_resource(drift):
    ctx, adapter = target(), ProtocolEngine()
    service = VectorEngine(adapter)
    uuid = service.ensure(ctx, None)
    actual = adapter.resources[ctx.name]
    if drift == "uuid":
        actual["settings"]["index"]["uuid"] = "recreated"
    elif drift == "alias":
        actual["aliases"]["serving"] = {}
    elif drift == "dimension":
        actual["mappings"]["properties"][VECTOR_FIELD]["dimension"] = 3
    elif drift == "space":
        actual["mappings"]["properties"][VECTOR_FIELD]["method"]["space_type"] = "l2"
    elif drift == "knn":
        actual["settings"]["index"]["knn"] = False
    elif drift == "meta":
        actual["mappings"]["_meta"]["tenant_id"] = "foreign"
    else:
        actual["mappings"]["properties"]["brand_id"]["index"] = False
    with pytest.raises(EngineFailure):
        service.verify(ctx, uuid)


def test_ann_uses_same_offer_constraints_inside_knn_and_freezes_time():
    ctx = target()
    request = ProfileSearchRequest(
        q="paraphrase",
        filters=[
            {"field": "price", "operator": "range", "value": {"lte": 100}},
            {"field": "stock", "operator": "equals", "value": "in_stock"},
        ],
        currency="IRR",
        amount_scale=0,
    )
    now = datetime.now(timezone.utc)
    body = ann.query(ctx, request, [1.0, 0.0], ctx.manifest.space_id, ("source",), now, config())
    clause = body["query"]["knn"][VECTOR_FIELD]
    assert clause["k"] == body["size"] == 150
    filters = clause["filter"]["bool"]["filter"]
    nested = [entry["nested"] for entry in filters if "nested" in entry]
    assert len(nested) == 1 and nested[0]["path"] == "offers"
    encoded = json.dumps(nested)
    assert all(
        value in encoded
        for value in (
            "offers.price_amount",
            "offers.stock_state",
            "offers.currency",
            "offers.valid_until",
            now.isoformat(),
        )
    )
    assert '"match"' not in json.dumps(body) and '"post_filter"' not in json.dumps(body)


@pytest.mark.parametrize(
    "changes",
    [
        {"cursor": "old"},
        {"sort": {"field": "price", "direction": "asc"}},
        {"grouping": "canonical_group"},
        {"facets": ["brand"]},
    ],
)
def test_candidate_generator_rejects_unsupported_response_semantics(changes):
    ctx = target()
    with pytest.raises(AcceptanceError):
        ann.query(
            ctx,
            ProfileSearchRequest(q="test", **changes),
            [1.0, 0.0],
            ctx.manifest.space_id,
            ("source",),
            datetime.now(timezone.utc),
            config(),
        )


def test_currency_alone_is_still_a_mandatory_same_offer_constraint():
    ctx = target()
    body = ann.query(
        ctx,
        ProfileSearchRequest(q="test", currency="IRR", amount_scale=0),
        [1.0, 0.0],
        ctx.manifest.space_id,
        ("source",),
        datetime.now(timezone.utc),
        config(),
    )
    assert '"offers.currency": "IRR"' in json.dumps(body)


def test_refresh_failure_does_not_record_visible_progress_and_retries_idempotently(vector_env):
    env, adapter = vector_env, ProtocolEngine()

    def fail_refresh(method, path, kwargs):
        if path.endswith("/_refresh"):
            raise EngineFailure("ENGINE_UNAVAILABLE")

    adapter.on_request = fail_refresh
    with pytest.raises(EngineFailure):
        vector_worker.run_once(env["worker"], adapter, config(), env["tenant"], env["generation"])
    with worker_transaction(env["worker"], env["tenant"]) as c:
        assert (
            c.execute(text("SELECT count(*) FROM platform.hybrid_vector_progress")).scalar_one()
            == 0
        )
    adapter.on_request = None
    assert vector_worker.run_once(
        env["worker"], adapter, config(), env["tenant"], env["generation"]
    )
    assert not vector_worker.run_once(
        env["worker"], adapter, config(), env["tenant"], env["generation"]
    )


def test_source_update_during_vector_write_rejects_stale_progress(vector_env):
    env, adapter = vector_env, ProtocolEngine()
    changed = False

    def update(method, path, kwargs):
        nonlocal changed
        if "/_doc/" in path and method == "PUT" and not changed:
            changed = True
            materialize(env, revision=2, title="new during publication")

    adapter.on_request = update
    with pytest.raises(LeaseLost):
        vector_worker.run_once(env["worker"], adapter, config(), env["tenant"], env["generation"])
    adapter.on_request = None
    assert vector_worker.run_once(
        env["worker"], adapter, config(), env["tenant"], env["generation"]
    )
    assert all(value["_version"] == 4 for value in adapter.documents.values())


@pytest.mark.parametrize(
    "vector,space",
    [
        ([0.0, 0.0], None),
        ([1.0, 0.0, 0.0], None),
        ([1.0, 0.0], "sha256:" + "f" * 64),
        ([float("nan"), 0.0], None),
    ],
)
def test_query_embedding_must_match_pinned_space_and_normalization(vector, space):
    ctx = target()
    with pytest.raises(ValueError):
        ann.query(
            ctx,
            ProfileSearchRequest(q="test"),
            vector,
            space or ctx.manifest.space_id,
            ("source",),
            datetime.now(timezone.utc),
            config(),
        )


@pytest.mark.parametrize(
    "corrupt",
    [
        "tenant",
        "source",
        "index",
        "id",
        "score",
        "revision",
        "duplicate",
        "vector",
        "timeout",
        "shards",
    ],
)
def test_ann_response_is_strictly_bounded_and_scope_checked(corrupt):
    ctx, adapter = target(), ProtocolEngine()
    uuid = VectorEngine(adapter).ensure(ctx, None)
    payload = result_payload(ctx, row_for(ctx, vector=[1.0, 0.0]))
    hit = payload["hits"]["hits"][0]
    if corrupt == "tenant":
        hit["_source"]["tenant_id"] = "foreign"
    elif corrupt == "source":
        hit["_source"][SOURCE_FIELD] = "foreign"
    elif corrupt == "index":
        hit["_index"] = "wrong"
    elif corrupt == "id":
        hit["_id"] = "wrong"
    elif corrupt == "score":
        hit["_score"] = float("nan")
    elif corrupt == "revision":
        hit["_source"]["projection_revision"] = True
    elif corrupt == "duplicate":
        payload["hits"]["hits"].append(copy.deepcopy(hit))
    elif corrupt == "vector":
        hit["_source"][VECTOR_FIELD] = [1.0, 0.0]
    elif corrupt == "timeout":
        payload["timed_out"] = True
    else:
        payload["_shards"]["failed"] = 1
    # json cannot encode NaN; use a string, which is also rejected.
    if corrupt == "score":
        hit["_score"] = "NaN"
    adapter.search_payload = payload
    with pytest.raises(EngineFailure):
        ann.candidates(
            adapter,
            config(),
            ctx,
            uuid,
            ProfileSearchRequest(q="test"),
            [1.0, 0.0],
            ctx.manifest.space_id,
            source_ids=("source",),
            now=datetime.now(timezone.utc),
        )


def test_ann_returns_only_provisional_identity_evidence_and_respects_response_budget():
    ctx, adapter = target(), ProtocolEngine()
    uuid = VectorEngine(adapter).ensure(ctx, None)
    adapter.search_payload = result_payload(ctx, row_for(ctx, vector=[1.0, 0.0]))
    hits = ann.candidates(
        adapter,
        config(),
        ctx,
        uuid,
        ProfileSearchRequest(q="test"),
        [1.0, 0.0],
        ctx.manifest.space_id,
        source_ids=("source",),
        now=datetime.now(timezone.utc),
    )
    assert len(hits) == 1 and hits[0].item_id == "a"
    call = adapter.calls[-1]
    assert call[2]["max_response_bytes"] == config().search_hybrid_vector_response_bytes


@pytest.fixture
def vector_env(pg):
    tenant = "hybrid-vector-" + uuid4().hex
    principal, version = provision(pg["admin"], tenant, "source")
    app = create_engine(pg["admin"].url)

    @event.listens_for(app, "begin")
    def role(connection):
        connection.exec_driver_sql("SET LOCAL ROLE search_app")

    claims = Claims(
        sub=principal,
        tenant_id=tenant,
        source_id="source",
        credential_version=version,
        iat=0,
        nbf=0,
        exp=9999999999,
    )
    try:
        lexical_registry_store.publish(
            app,
            claims,
            "vector-test",
            LexicalRegistryPublicationRequest(
                publication_id="publish", expected_head_revision=None, candidate=candidate()
            ),
            "test",
        )
        lexical_registry_activation_store.create(
            app,
            claims,
            "vector-test",
            LexicalRegistryActivationRequest(activation_id="activate", registry_revision=1),
            "test",
        )
        lexical_registry_compilation_store.create(
            app,
            claims,
            "vector-test",
            1,
            LexicalRegistryCompilationRequest(compilation_id="compile", compiler_version="1.1"),
            "test",
        )
        serving_compatibility.create(
            app,
            claims,
            "vector-test",
            "activate",
            ServingCompatibilityRequest(
                analysis_id="analysis", baseline_id=None, compilation_id="compile"
            ),
            "test",
        )
        generation_planning.create(
            app,
            claims,
            "vector-test",
            "activate",
            GenerationPlanRequest(plan_id="plan", compatibility_analysis_id="analysis"),
            "test",
        )
        created = generation_construction.create(
            app, claims, "vector-test", "activate", "plan", "test"
        )
        generation = created.generation_id
        with pg["admin"].begin() as c:
            c.execute(
                text(
                    "UPDATE platform.search_generation SET state='building',version=version+1 WHERE tenant_id=:tenant"
                ),
                {"tenant": tenant},
            )
        env = {**pg, "tenant": tenant, "generation": generation}
        materialize(env)
        store.bind(pg["worker"], tenant, generation, manifest(), enabled=True)
        yield env
    finally:
        app.dispose()


def ready_vector(env):
    store.sync_current(env["worker"], env["tenant"], env["generation"])
    job = store.claim(env["worker"], env["tenant"], env["generation"], "embed")
    store.finish(env["worker"], job, [1.0, 0.0])


def test_real_postgres_publication_promotes_placeholder_to_vector_and_clears_on_delete(vector_env):
    env, adapter = vector_env, ProtocolEngine()
    adapter.on_request = lambda *_: (
        (_ for _ in ()).throw(AssertionError("SQL held across I/O"))
        if env["worker"].pool.checkedout()
        else None
    )
    assert vector_worker.run_once(
        env["worker"], adapter, config(), env["tenant"], env["generation"]
    )
    assert all(INPUT_FIELD not in doc["_source"] for doc in adapter.documents.values())
    ready_vector(env)
    assert vector_worker.run_once(
        env["worker"], adapter, config(), env["tenant"], env["generation"]
    )
    assert all(
        doc["_version"] == 3 and INPUT_FIELD in doc["_source"] for doc in adapter.documents.values()
    )
    report = store.status(env["worker"], env["tenant"], env["generation"])
    assert report["vector_resources"][0]["current"] is True
    assert report["vector_resources"][0]["indexed"] == 1
    assert not vector_worker.run_once(
        env["worker"], adapter, config(), env["tenant"], env["generation"]
    )
    materialize(env, revision=2, lifecycle="tombstoned")
    vector_worker.run_once(env["worker"], adapter, config(), env["tenant"], env["generation"])
    assert all(
        doc["_version"] == 4
        and not doc["_source"]["searchable"]
        and INPUT_FIELD not in doc["_source"]
        for doc in adapter.documents.values()
    )


def test_postgres_fences_resource_and_progress_after_pause_and_rejects_uuid_recreation(vector_env):
    env = vector_env
    ctx, _ = vector_store.allocate(env["worker"], env["tenant"], env["generation"])
    vector_store.pin_uuid(env["worker"], ctx, "uuid-original")
    with pytest.raises(ValueError):
        vector_store.pin_uuid(env["worker"], ctx, "recreated")
    row = vector_store.batch(env["worker"], ctx, 1)[0]
    store.set_enabled(env["worker"], env["tenant"], env["generation"], False)
    with pytest.raises(LeaseLost):
        vector_store.record(env["worker"], ctx, row, document(ctx, row)[HASH_FIELD])
    store.set_enabled(env["worker"], env["tenant"], env["generation"], True)
    newer, uuid = vector_store.allocate(env["worker"], env["tenant"], env["generation"])
    assert newer.name != ctx.name and uuid is None
    with pytest.raises(DBAPIError):
        command.downgrade(env["config"], "0105")


def test_postgres_resource_rls_and_immutable_provenance(vector_env):
    env = vector_env
    ctx, _ = vector_store.allocate(env["worker"], env["tenant"], env["generation"])
    with worker_transaction(env["worker"], "foreign") as c:
        assert (
            c.execute(text("SELECT count(*) FROM platform.hybrid_vector_index")).scalar_one() == 0
        )
    with pytest.raises(DBAPIError):
        with env["admin"].begin() as c:
            c.execute(
                text(
                    "UPDATE platform.hybrid_vector_index SET mapping_digest=:digest WHERE physical_index=:name"
                ),
                {"name": ctx.name, "digest": "sha256:" + "0" * 64},
            )


def test_invalid_materialization_quarantines_only_its_current_vector_target(vector_env):
    env, adapter = vector_env, ProtocolEngine()
    with env["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.item_materialization SET content_hash=:hash WHERE tenant_id=:tenant"
            ),
            {"tenant": env["tenant"], "hash": "sha256:" + "0" * 64},
        )
    assert vector_worker.run_once(
        env["worker"], adapter, config(), env["tenant"], env["generation"]
    )
    report = store.status(env["worker"], env["tenant"], env["generation"])
    assert report["vector_resources"][0]["quarantined"] == 1
    assert not vector_worker.run_once(
        env["worker"], adapter, config(), env["tenant"], env["generation"]
    )
    materialize(env, revision=2)
    assert vector_worker.run_once(
        env["worker"], adapter, config(), env["tenant"], env["generation"]
    )


@pytest.mark.parametrize("body", [b"unavailable private proxy", b"[]"])
def test_bad_engine_json_raises_redacted_engine_failure(body):
    ctx = target()
    adapter = Mock()
    adapter.request.return_value = httpx.Response(200, content=body)
    with pytest.raises(EngineFailure) as error:
        VectorEngine(adapter).verify(ctx)
    assert str(error.value) == "VECTOR_RESPONSE_INVALID"


def test_optional_real_engine_filtered_ann_same_offer_and_vector_clearance():
    endpoint = os.environ.get("HYBRID_TEST_OPENSEARCH_URL")
    if not endpoint:
        pytest.skip("isolated OpenSearch URL required for actual ANN qualification")
    ctx = target()
    settings = Settings(
        database_url="postgresql+psycopg://unused",
        auth_signing_key="s" * 32,
        opensearch_url=endpoint,
        opensearch_password=os.environ.get("HYBRID_TEST_OPENSEARCH_PASSWORD", "unused"),
        opensearch_verify_certs=os.environ.get("HYBRID_TEST_OPENSEARCH_VERIFY_CERTS", "true")
        == "true",
    )
    adapter = OpenSearch(settings)
    service = VectorEngine(adapter)
    uuid = None
    now = datetime.now(timezone.utc)
    until = (now + timedelta(days=1)).isoformat()

    def offer(seller, amount, stock):
        return {
            "seller_id": seller,
            "price_amount": amount,
            "stock_state": stock,
            "stock_verified_until": until,
            "currency": "IRR",
            "amount_scale": 0,
            "eligible": True,
            "valid_until": until,
            "commercial_verified_until": until,
        }

    try:
        uuid = service.ensure(ctx, None)
        bad = row_for(
            ctx,
            item="cross-offer",
            vector=[1.0, 0.0],
            catalog={
                "offers": [offer("cheap", 50, "out_of_stock"), offer("stocked", 150, "in_stock")]
            },
        )
        good = row_for(
            ctx,
            item="eligible",
            vector=[0.6, 0.8],
            catalog={"offers": [offer("good", 80, "in_stock")]},
        )
        for row in (bad, good):
            service.write(ctx, uuid, document(ctx, row), 3)
        service.refresh(ctx, uuid)
        request = ProfileSearchRequest(
            q="paraphrase",
            filters=[
                {"field": "price", "operator": "range", "value": {"lte": 100}},
                {"field": "stock", "operator": "equals", "value": "in_stock"},
            ],
            currency="IRR",
            amount_scale=0,
        )
        result = ann.candidates(
            adapter,
            config(),
            ctx,
            uuid,
            request,
            [1.0, 0.0],
            ctx.manifest.space_id,
            source_ids=("source",),
            now=now,
        )
        assert [hit.item_id for hit in result] == ["eligible"]
        # A newer placeholder removes the vector; an old vector write cannot restore it.
        cleared = row_for(
            ctx,
            item="eligible",
            revision=2,
            vector=None,
            catalog={"offers": [offer("good", 80, "in_stock")]},
        )
        service.write(ctx, uuid, document(ctx, cleared), 4)
        assert not service.write(ctx, uuid, document(ctx, good), 3)
        service.refresh(ctx, uuid)
        assert (
            ann.candidates(
                adapter,
                config(),
                ctx,
                uuid,
                request,
                [1.0, 0.0],
                ctx.manifest.space_id,
                source_ids=("source",),
                now=now,
            )
            == ()
        )
    finally:
        try:
            if uuid is not None:
                service.verify(ctx, uuid)
                adapter.request("DELETE", "/" + ctx.name)
        finally:
            adapter.close()
