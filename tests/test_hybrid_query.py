"""Independent Step 4 SDK checks; Step 1–3 source/QA inputs are not modified."""

import asyncio
import copy
import json
import threading
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, event, text
from test_hybrid_jobs import materialize
from test_hybrid_vectors import ProtocolEngine, ready_vector, row_for, target
from test_hybrid_vectors import pg as pg
from test_hybrid_vectors import vector_env as vector_env

from search_platform.configuration.hybrid_query import QuerySettings
from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.hybrid import store, vector_store
from search_platform.hybrid.query_contract import Candidate, QueryContext, Verification
from search_platform.hybrid.query_http import QueryHTTP, verify_metadata
from search_platform.hybrid.query_runtime import HybridRetriever, fuse
from search_platform.hybrid.query_store import BoundedBlocking, PostgresRepository, hard_matches
from search_platform.hybrid.serving_store import ServingRepository
from search_platform.hybrid.vector_contract import INPUT_FIELD, SOURCE_FIELD
from search_platform.hybrid.vector_engine import VectorEngine
from search_platform.indexing.document import identity, index_name
from search_platform.infrastructure.opensearch import EngineFailure
from search_platform.tenancy.authentication import Claims


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch):
    for key in QuerySettings.model_fields:
        monkeypatch.delenv(key.upper(), raising=False)


def settings(**overrides):
    return QuerySettings(
        **{
            "search_hybrid_enabled": True,
            "search_hybrid_vector_enabled": True,
            "search_hybrid_query_enabled": True,
            "search_hybrid_embedding_url": "http://encoder/v1/embeddings",
            **overrides,
        }
    )


def context():
    ctx = target()
    return QueryContext(
        ctx.tenant_id,
        ctx.generation_id,
        ctx.generation_version,
        ctx.generation_epoch,
        index_name(ctx.generation_id),
        ctx.artifact,
        ("source",),
        (),
        datetime.now(timezone.utc),
        ctx,
        "uuid",
    )


def claims(ctx):
    return Claims(
        sub="principal",
        tenant_id=ctx.tenant_id,
        source_id="source",
        credential_version=1,
        iat=0,
        nbf=0,
        exp=9999999999,
    )


def candidate(ctx, item="a", score=1.0):
    row = row_for(ctx.target, item=item, vector=[1.0, 0.0])
    return Candidate(
        tenant_id=ctx.tenant_id,
        source_id="source",
        item_id=item,
        incarnation=row["incarnation"],
        projection_revision=1,
        projection_hash=row["content_hash"],
        score=score,
        input_sha256=row["input_sha256"],
    )


def repository(ctx):
    async def verify(caller, request, captured, lexical, semantic):
        return Verification(
            lexical,
            semantic,
            {value.item_id: "Canonical " + value.item_id for value in (*lexical, *semantic)},
        )

    return SimpleNamespace(
        prepare=AsyncMock(return_value=ctx), verify=AsyncMock(side_effect=verify)
    )


def test_query_settings_default_off_and_deadline_and_weight_bounds():
    assert not QuerySettings().search_hybrid_query_enabled
    assert not QuerySettings().search_hybrid_exact_sku_prefixes
    assert QuerySettings().search_hybrid_semantic_min_score == 0
    with pytest.raises(ValidationError):
        QuerySettings(search_hybrid_query_enabled=True)
    for values in (
        {"search_hybrid_query_timeout_ms": 50},
        {"search_hybrid_semantic_weight": float("nan")},
        {"search_hybrid_semantic_min_score": float("inf")},
        {"search_hybrid_semantic_min_score": -0.01},
        {"search_hybrid_exact_sku_prefixes": ["PEN"]},
        {"search_hybrid_lexical_candidates": 1001},
        {"search_hybrid_query_concurrency": 0},
    ):
        with pytest.raises(ValidationError):
            settings(**values)


def test_score_floor_can_abstain_without_requiring_lexical_hits():
    async def scenario():
        ctx = context()
        repo = repository(ctx)
        distant = candidate(ctx, "unrelated", 0.79)
        near = candidate(ctx, "useful", 0.8)
        backend = SimpleNamespace(lexical=AsyncMock(return_value=()), semantic=AsyncMock())
        retriever = HybridRetriever(repo, backend, settings(search_hybrid_semantic_min_score=0.8))

        backend.semantic.return_value = (distant,)
        empty = await retriever.search(claims(ctx), ProfileSearchRequest(q="کنسول پلی استیشن ۶"))
        assert empty.items == () and empty.semantic_status == "below_score_floor"
        assert empty.diagnostics is None
        assert repo.verify.call_args.args[-1] == ()

        backend.semantic.return_value = (near, distant)
        result = await retriever.search(
            claims(ctx),
            ProfileSearchRequest(q="یه هندزفری واسه مکالمه تو مترو"),
            capture_diagnostics=True,
        )
        assert result.semantic_status == "used"
        assert [value.item_id for value in result.items] == ["useful"]
        assert result.items[0].lexical_rank is None and result.items[0].semantic_rank == 1
        assert repo.verify.call_args.args[-1] == (near,)
        trace = result.diagnostics
        assert [(hit.item_id, hit.score) for hit in trace.semantic_retrieved] == [
            ("useful", 0.8),
            ("unrelated", 0.79),
        ]
        assert trace.semantic_above_floor == trace.semantic_verified
        assert [hit.item_id for hit in trace.semantic_verified] == ["useful"]
        assert trace.lexical_retrieved == () and trace.space_id == ctx.target.manifest.space_id

    asyncio.run(scenario())


@pytest.mark.parametrize("stale", [False, True])
def test_guard_abstains_without_current_lexical_evidence(stale):
    async def scenario():
        ctx, config = context(), settings(search_hybrid_require_lexical_match=True)
        repo = repository(ctx)
        related = candidate(ctx, "related", 0.95)
        lexical = (candidate(ctx),) if stale else ()
        if stale:
            repo.verify.return_value = Verification((), (related,), {"related": "Product"})
            repo.verify.side_effect = None
        backend = SimpleNamespace(
            lexical=AsyncMock(return_value=lexical), semantic=AsyncMock(return_value=(related,))
        )
        result = await HybridRetriever(repo, backend, config).search(
            claims(ctx), ProfileSearchRequest(q="یخچال")
        )
        assert result.items == () and result.semantic_status == "no_lexical_match"
        assert backend.semantic.await_count == int(stale)

    asyncio.run(scenario())


def test_guarded_lexical_query_sets_a_minimum_only_for_analyzed_fields():
    async def scenario():
        ctx, config = context(), settings(search_hybrid_lexical_min_terms=2)

        def capture(req):
            should = json.loads(req.content)["query"]["bool"]["should"]
            title = next(clause["match"]["title"] for clause in should if "match" in clause)
            sku = next(clause["term"]["identifiers"] for clause in should if "term" in clause)
            assert title["minimum_should_match"] == "1<2"
            assert sku["value"] == "عطر مردانه بلک ارکید" and "minimum_should_match" not in sku
            return httpx.Response(200, json=payload(ctx, candidate(ctx), False))

        async with httpx.AsyncClient(
            base_url="http://search", transport=httpx.MockTransport(capture)
        ) as client:
            backend = QueryHTTP(application(), config, search_client=client)
            assert await backend.lexical(ctx, ProfileSearchRequest(q="عطر مردانه بلک ارکید"))

    asyncio.run(scenario())


def test_weighted_rrf_deduplicates_and_preserves_branch_ranks_without_adding_raw_scores():
    ctx = context()
    a, b, c = (
        candidate(ctx, item, score) for item, score in (("a", 10000.0), ("b", 9000.0), ("c", 0.2))
    )
    proof = Verification(
        (a, b), (b.model_copy(update={"score": 0.9}), c), {"a": "A", "b": "B", "c": "C"}
    )
    result = fuse(proof, settings())
    assert [value.item_id for value in result] == ["b", "a", "c"]
    assert result[0].score == pytest.approx(1 / 62 + 0.7 / 61)
    assert (result[0].lexical_rank, result[0].semantic_rank) == (2, 1)
    assert result[0].lexical_score == 9000.0 and result[0].semantic_score == 0.9
    assert len(fuse(proof, settings(search_hybrid_fused_candidates=2))) == 2


@pytest.mark.parametrize("mode", ["disabled", "protected", "missing", "zero_weight"])
def test_lexical_only_paths_never_start_semantic_work(mode):
    async def scenario():
        ctx, config = context(), settings()
        request = ProfileSearchRequest(q="test")
        if mode == "disabled":
            config.search_hybrid_query_enabled = False
        elif mode == "zero_weight":
            config.search_hybrid_semantic_weight = 0
        elif mode == "protected":
            request = ProfileSearchRequest(
                q="test", protected_identifiers=[{"field": "sku", "value": "A15"}]
            )
        else:
            ctx = replace(ctx, target=None, physical_uuid=None)
        left = (candidate(ctx, "z"), candidate(ctx, "a")) if ctx.target else ()
        back = SimpleNamespace(lexical=AsyncMock(return_value=left), semantic=AsyncMock())
        result = await HybridRetriever(repository(ctx), back, config).search(claims(ctx), request)
        assert [value.item_id for value in result.items] == [value.item_id for value in left]
        back.semantic.assert_not_called()
        back.lexical.assert_awaited_once()

    asyncio.run(scenario())


def test_branches_start_in_parallel_and_every_candidate_is_verified_before_fusion():
    async def scenario():
        ctx = context()
        left, right = candidate(ctx, "left"), candidate(ctx, "right")
        lexical_started, semantic_started = asyncio.Event(), asyncio.Event()

        async def lexical(*_):
            lexical_started.set()
            await semantic_started.wait()
            return (left,)

        async def semantic(*_):
            semantic_started.set()
            await lexical_started.wait()
            return (right,)

        repo = repository(ctx)
        result = await HybridRetriever(
            repo, SimpleNamespace(lexical=lexical, semantic=semantic), settings()
        ).search(claims(ctx), ProfileSearchRequest(q="test"))
        assert result.semantic_status == "used" and {v.item_id for v in result.items} == {
            "left",
            "right",
        }
        assert repo.verify.call_args.args[-2:] == ((left,), (right,))

    asyncio.run(scenario())


@pytest.mark.parametrize("failure", ["outage", "invalid_scope", "duplicate", "overflow", "timeout"])
def test_semantic_failures_preserve_lexical_result_without_second_lexical_request(failure):
    async def scenario():
        ctx, config = context(), settings(search_hybrid_semantic_timeout_ms=10)
        a = candidate(ctx)
        canceled = asyncio.Event()

        async def semantic(*_):
            if failure == "outage":
                raise RuntimeError("private error detail")
            if failure == "invalid_scope":
                return (a.model_copy(update={"tenant_id": "foreign"}),)
            if failure == "duplicate":
                return (a, a)
            if failure == "overflow":
                return (a, candidate(ctx, "b"))
            try:
                await asyncio.Event().wait()
            finally:
                canceled.set()

        if failure == "overflow":
            config.search_hybrid_ann_candidates = 1
        back = SimpleNamespace(lexical=AsyncMock(return_value=(a,)), semantic=semantic)
        result = await HybridRetriever(repository(ctx), back, config).search(
            claims(ctx), ProfileSearchRequest(q="test")
        )
        assert [v.item_id for v in result.items] == ["a"]
        assert result.semantic_status == ("timeout" if failure == "timeout" else "unavailable")
        assert "private error detail" not in repr(result)
        back.lexical.assert_awaited_once()
        if failure == "timeout":
            assert canceled.is_set()

    asyncio.run(scenario())


@pytest.mark.parametrize("phase", ["lexical", "verification"])
def test_total_deadline_never_returns_unverified_or_semantic_only_success(phase):
    async def scenario():
        ctx, repo = context(), repository(context())
        repo = repository(ctx)
        back = SimpleNamespace(
            lexical=AsyncMock(return_value=()), semantic=AsyncMock(return_value=())
        )

        async def never(*_):
            await asyncio.Event().wait()

        if phase == "lexical":
            back.lexical = never
        else:
            repo.verify.side_effect = never
        retriever = HybridRetriever(
            repo,
            back,
            settings(search_hybrid_query_timeout_ms=80, search_hybrid_verification_reserve_ms=20),
        )
        with pytest.raises(AcceptanceError) as error:
            await retriever.search(claims(ctx), ProfileSearchRequest(q="test"))
        assert error.value.error.code == "HYBRID_QUERY_DEADLINE"
        assert retriever._active == 0

    asyncio.run(scenario())


def test_cancellation_drains_branch_tasks_and_releases_capacity():
    async def scenario():
        ctx = context()
        started, canceled = asyncio.Event(), asyncio.Event()

        async def semantic(*_):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                canceled.set()

        repo = repository(ctx)
        retriever = HybridRetriever(
            repo, SimpleNamespace(lexical=AsyncMock(return_value=()), semantic=semantic), settings()
        )
        task = asyncio.create_task(retriever.search(claims(ctx), ProfileSearchRequest(q="test")))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert canceled.is_set() and retriever._active == 0
        repo.verify.assert_not_called()

    asyncio.run(scenario())


def test_concurrency_is_rejected_without_queued_backend_work():
    async def scenario():
        ctx = context()
        release, started = asyncio.Event(), asyncio.Event()

        async def lexical(*_):
            started.set()
            await release.wait()
            return ()

        retriever = HybridRetriever(
            repository(ctx),
            SimpleNamespace(lexical=lexical, semantic=AsyncMock()),
            settings(search_hybrid_query_enabled=False, search_hybrid_query_concurrency=1),
        )
        first = asyncio.create_task(retriever.search(claims(ctx), ProfileSearchRequest(q="test")))
        await started.wait()
        try:
            with pytest.raises(AcceptanceError) as error:
                await retriever.search(claims(ctx), ProfileSearchRequest(q="second"))
            assert error.value.status == 429
        finally:
            release.set()
            await first

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "case", ["revoked", "introduced", "paused", "witness_timeout", "killed", "budget"]
)
def test_verification_is_required_and_only_removes_submitted_candidates(case):
    async def scenario():
        ctx, config = context(), settings()
        a, b = candidate(ctx), candidate(ctx, "b")
        repo = repository(ctx)

        async def verify(caller, request, captured, left, right):
            if case == "revoked":
                raise AcceptanceError(401, "AUTHENTICATION_FAILED", "Revoked.")
            if case == "introduced":
                return Verification((candidate(ctx, "foreign"),), (), {"foreign": "unexpected"})
            if case == "paused":
                return Verification(left, (), {"a": "A"}, "stale")
            if case == "witness_timeout":
                return Verification(left, (), {"a": "A"}, "timeout")
            if case == "killed":
                config.search_hybrid_query_enabled = False
                return Verification(left, right, {"a": "A", "b": "B"})
            if right:
                raise AcceptanceError(429, "SEARCH_MEMORY_LIMIT", "Proof payload bound.")
            return Verification(left, (), {"a": "A"})

        repo.verify.side_effect = verify
        back = SimpleNamespace(
            lexical=AsyncMock(return_value=(a,)), semantic=AsyncMock(return_value=(b,))
        )
        retriever = HybridRetriever(repo, back, config)
        if case in ("revoked", "introduced"):
            with pytest.raises((AcceptanceError, ValueError)):
                await retriever.search(claims(ctx), ProfileSearchRequest(q="test"))
        else:
            result = await retriever.search(claims(ctx), ProfileSearchRequest(q="test"))
            assert [v.item_id for v in result.items] == ["a"]
            assert (
                result.semantic_status
                == {
                    "paused": "stale",
                    "witness_timeout": "timeout",
                    "killed": "disabled",
                    "budget": "unavailable",
                }[case]
            )
        back.lexical.assert_awaited_once()

    asyncio.run(scenario())


def test_mutating_original_request_does_not_change_admitted_query():
    async def scenario():
        ctx = context()
        request = ProfileSearchRequest(q="original")
        repo = repository(ctx)

        async def prepare(caller, captured):
            request.q = "changed"
            return ctx

        repo.prepare.side_effect = prepare
        back = SimpleNamespace(
            lexical=AsyncMock(return_value=()), semantic=AsyncMock(return_value=())
        )
        await HybridRetriever(repo, back, settings()).search(claims(ctx), request)
        assert back.lexical.call_args.args[1].q == "original"

    asyncio.run(scenario())


def payload(ctx, value, semantic=False):
    source = {
        "tenant_id": value.tenant_id,
        "item_id": value.item_id,
        "incarnation": str(value.incarnation),
        "projection_revision": value.projection_revision,
        "projection_hash": value.projection_hash,
        SOURCE_FIELD if semantic else "source_id": value.source_id,
    }
    if semantic:
        source[INPUT_FIELD] = value.input_sha256
    return {
        "timed_out": False,
        "_shards": {"total": 1, "successful": 1, "failed": 0},
        "hits": {
            "hits": [
                {
                    "_index": ctx.target.name if semantic else ctx.physical_index,
                    "_id": identity(ctx.tenant_id, value.item_id),
                    "_score": value.score,
                    "_source": source,
                }
            ]
        },
    }


def application():
    return Settings(
        database_url="postgresql+psycopg://unused",
        auth_signing_key="s" * 32,
        opensearch_url="http://search",
        opensearch_password="unused",
    )


def test_async_native_query_encoder_prefix_normalization_and_filtered_ann():
    async def scenario():
        ctx, a = context(), None
        a = candidate(ctx)
        protocol = ProtocolEngine()
        VectorEngine(protocol).ensure(ctx.target, None)
        protocol.resources[ctx.target.name]["settings"]["index"]["uuid"] = ctx.physical_uuid
        calls = []

        async def handle(request):
            calls.append(request)
            if request.url.host == "encoder":
                body = json.loads(request.content)
                assert body == {
                    "model": ctx.target.manifest.model_id,
                    "input": ["query: قلم"],
                    "encoding_format": "float",
                }
                return httpx.Response(
                    200,
                    json={
                        "model": ctx.target.manifest.model_id,
                        "data": [{"index": 0, "embedding": [3, 4]}],
                    },
                )
            if request.method == "GET":
                return httpx.Response(
                    200, json={ctx.target.name: protocol.resources[ctx.target.name]}
                )
            body = json.loads(request.content)
            if "knn" in body["query"]:
                field = body["query"]["knn"]["hybrid_vector"]
                assert field["vector"] == [0.6, 0.8] and "source" in json.dumps(field["filter"])
                return httpx.Response(200, json=payload(ctx, a, True))
            return httpx.Response(200, json=payload(ctx, a))

        async with httpx.AsyncClient(
            base_url="http://search", transport=httpx.MockTransport(handle)
        ) as client:
            backend = QueryHTTP(
                application(), settings(), search_client=client, embedding_client=client
            )
            result = await HybridRetriever(repository(ctx), backend, settings()).search(
                claims(ctx), ProfileSearchRequest(q=" قلم ")
            )
            assert result.semantic_status == "used" and [v.item_id for v in result.items] == ["a"]
            assert len(calls) == 4

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "failure",
    [
        "model",
        "zero",
        "dimension",
        "boolean",
        "nonfinite",
        "redirect",
        "bytes",
        "metadata",
        "ann_timeout",
    ],
)
def test_async_http_failures_fall_back_without_repeating_lexical(failure):
    async def scenario():
        ctx, config = context(), settings(search_hybrid_semantic_timeout_ms=20)
        a, counts = candidate(ctx), {"lexical": 0, "embedding": 0}
        protocol = ProtocolEngine()
        VectorEngine(protocol).ensure(ctx.target, None)
        protocol.resources[ctx.target.name]["settings"]["index"]["uuid"] = ctx.physical_uuid

        async def handle(request):
            if request.url.host == "encoder":
                counts["embedding"] += 1
                if failure == "redirect":
                    return httpx.Response(307, headers={"Location": "http://other/secret"})
                if failure == "bytes":
                    return httpx.Response(200, content=b"x" * 1025)
                model, vector = ctx.target.manifest.model_id, [1.0, 0.0]
                if failure == "model":
                    model = "mismatched"
                elif failure == "zero":
                    vector = [0.0, 0.0]
                elif failure == "dimension":
                    vector = [1.0, 0.0, 0.0]
                elif failure == "boolean":
                    vector = [True, 0.0]
                elif failure == "nonfinite":
                    return httpx.Response(200, content=b'{"data":[NaN]}')
                return httpx.Response(
                    200, json={"model": model, "data": [{"index": 0, "embedding": vector}]}
                )
            if request.method == "GET":
                resource = copy.deepcopy(protocol.resources[ctx.target.name])
                if failure == "metadata":
                    resource["aliases"] = {"public": {}}
                return httpx.Response(200, json={ctx.target.name: resource})
            if "knn" in json.loads(request.content)["query"]:
                if failure == "ann_timeout":
                    await asyncio.Event().wait()
                return httpx.Response(200, json=payload(ctx, a, True))
            counts["lexical"] += 1
            return httpx.Response(200, json=payload(ctx, a))

        if failure == "bytes":
            config.search_hybrid_embedding_response_bytes = 1024
        async with httpx.AsyncClient(
            base_url="http://search", transport=httpx.MockTransport(handle)
        ) as client:
            backend = QueryHTTP(
                application(), config, search_client=client, embedding_client=client
            )
            result = await HybridRetriever(repository(ctx), backend, config).search(
                claims(ctx), ProfileSearchRequest(q="private")
            )
            assert result.semantic_status in ("unavailable", "timeout") and [
                v.item_id for v in result.items
            ] == ["a"]
            assert counts == {"lexical": 1, "embedding": 1}

    asyncio.run(scenario())


@pytest.mark.parametrize("drift", ["uuid", "alias", "dimension", "method", "meta"])
def test_async_metadata_validator_matches_step3_strict_ownership(drift):
    ctx, protocol = context(), ProtocolEngine()
    uuid = VectorEngine(protocol).ensure(ctx.target, None)
    value = protocol.resources[ctx.target.name]
    if drift == "uuid":
        value["settings"]["index"]["uuid"] = "foreign"
    elif drift == "alias":
        value["aliases"]["exposed"] = {}
    elif drift == "dimension":
        value["mappings"]["properties"]["hybrid_vector"]["dimension"] = 3
    elif drift == "method":
        value["mappings"]["properties"]["hybrid_vector"]["method"]["engine"] = "faiss"
    else:
        value["mappings"]["_meta"]["tenant_id"] = "foreign"
    with pytest.raises(EngineFailure):
        VectorEngine(protocol).verify(ctx.target, uuid)
    with pytest.raises(EngineFailure):
        verify_metadata({ctx.target.name: value}, ctx.target, uuid)


def test_blocking_sql_retains_capacity_after_waiter_is_canceled_and_close_drains():
    async def scenario():
        runner = BoundedBlocking(1)
        entered, release = threading.Event(), threading.Event()

        def block():
            entered.set()
            release.wait(2)

        task = asyncio.create_task(runner.call(block))
        try:
            while not entered.is_set():
                await asyncio.sleep(0.001)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            with pytest.raises(AcceptanceError):
                await runner.call(lambda: None)
        finally:
            release.set()
            await runner.aclose()
        assert not runner._pending

    asyncio.run(scenario())


def test_hard_constraints_recheck_same_offer_and_attribute_selectors():
    ctx = context()
    until = (ctx.now + timedelta(days=1)).isoformat()

    def offer(amount, stock):
        return {
            "eligible": True,
            "price_amount": amount,
            "stock_state": stock,
            "currency": "IRR",
            "amount_scale": 0,
            "valid_until": until,
            "stock_verified_until": until,
            "commercial_verified_until": until,
        }

    catalog = {
        "offers": [offer(50, "out_of_stock"), offer(150, "in_stock")],
        "attributes": [{"key": "size", "kind": "categorical", "value_ids": ["M"]}],
    }
    request = ProfileSearchRequest(
        q="test",
        filters=[
            {"field": "price", "operator": "range", "value": {"lte": 100}},
            {"field": "stock", "operator": "equals", "value": "in_stock"},
        ],
        currency="IRR",
        amount_scale=0,
    )
    assert not hard_matches(catalog, "item", "Title", "source", ctx, request, ctx.now)
    catalog["offers"].append(offer(80, "in_stock"))
    assert hard_matches(catalog, "item", "Title", "source", ctx, request, ctx.now)
    value = request.model_dump(exclude_unset=True)
    value["filters"].append({"field": "size", "operator": "equals", "value": "L"})
    request = ProfileSearchRequest.model_validate(value)
    assert not hard_matches(catalog, "item", "Title", "source", ctx, request, ctx.now)


def test_snapshot_preserves_explicit_numeric_range_bounds():
    async def scenario():
        ctx = context()
        request = ProfileSearchRequest(
            q="test",
            filters=[{"field": "price", "operator": "range", "value": {"lte": 100}}],
            currency="IRR",
            amount_scale=0,
        )
        back = SimpleNamespace(
            lexical=AsyncMock(return_value=()), semantic=AsyncMock(return_value=())
        )
        await HybridRetriever(repository(ctx), back, settings()).search(claims(ctx), request)
        assert back.lexical.call_args.args[1].filters[0].value.model_fields_set == {"lte"}

    asyncio.run(scenario())


@pytest.fixture
def query_env(vector_env):
    env = vector_env
    with env["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.search_generation SET state='active',version=version+1 WHERE tenant_id=:tenant"
            ),
            {"tenant": env["tenant"]},
        )
        connection.execute(
            text(
                "UPDATE platform.canonical_item SET lifecycle='active',metadata=CAST(:body AS jsonb),projection_revision=1 WHERE tenant_id=:tenant"
            ),
            {"tenant": env["tenant"], "body": json.dumps({"title": "خودکار قرمز"})},
        )
        principal, version = connection.execute(
            text(
                "SELECT principal_id,credential_version FROM platform.source_registration WHERE tenant_id=:tenant AND source_id='source'"
            ),
            {"tenant": env["tenant"]},
        ).one()
    materialize(env, catalog={})
    ready_vector(env)
    target, _ = vector_store.allocate(env["worker"], env["tenant"], env["generation"])
    vector_store.pin_uuid(env["worker"], target, "query-test-uuid")
    app = create_engine(env["admin"].url)

    @event.listens_for(app, "begin")
    def role(connection):
        connection.exec_driver_sql("SET LOCAL ROLE search_app")

    caller = Claims(
        sub=principal,
        tenant_id=env["tenant"],
        source_id="source",
        credential_version=version,
        iat=0,
        nbf=0,
        exp=9999999999,
    )
    try:
        yield {**env, "app": app, "claims": caller, "target": target}
    finally:
        app.dispose()


def seed_visibility(env):
    # Privileged synthetic visibility witnesses; no live engine/activation is claimed.
    with env["admin"].begin() as c:
        row = dict(
            c.execute(
                text("SELECT * FROM platform.item_materialization WHERE tenant_id=:tenant"),
                {"tenant": env["tenant"]},
            )
            .mappings()
            .one()
        )
        params = {**row, "generation": env["generation"], "document_hash": "sha256:" + "d" * 64}
        c.execute(
            text("""INSERT INTO platform.index_progress
          (placement_bucket,tenant_id,generation_id,item_id,projection_revision,canonical_revision,incarnation,materialization_hash,indexed_at)
          VALUES(:placement_bucket,:tenant_id,:generation,:item_id,:projection_revision,:source_head_revision,:incarnation,:content_hash,clock_timestamp())"""),
            params,
        )
        c.execute(
            text("""INSERT INTO platform.visibility_progress
          (placement_bucket,tenant_id,generation_id,item_id,projection_revision,canonical_revision,incarnation,materialization_hash,document_hash,visible_at)
          VALUES(:placement_bucket,:tenant_id,:generation,:item_id,:projection_revision,:source_head_revision,:incarnation,:content_hash,:document_hash,clock_timestamp())"""),
            params,
        )


def actual_candidate(env):
    with env["admin"].connect() as c:
        row = (
            c.execute(
                text("""SELECT m.item_id,m.incarnation,m.projection_revision,m.content_hash,w.input_sha256
          FROM platform.item_materialization m JOIN platform.hybrid_embedding_work w USING(placement_bucket,tenant_id,item_id)
          WHERE m.tenant_id=:tenant"""),
                {"tenant": env["tenant"]},
            )
            .mappings()
            .one()
        )
    return Candidate(
        tenant_id=env["tenant"],
        source_id="source",
        item_id=row["item_id"],
        incarnation=row["incarnation"],
        projection_revision=row["projection_revision"],
        projection_hash=row["content_hash"],
        score=1.0,
        input_sha256=row["input_sha256"],
    )


def test_real_repository_requires_visibility_and_rechecks_canonical_updates(query_env):
    async def scenario():
        env, config = query_env, settings(search_hybrid_query_timeout_ms=3000)
        repo = PostgresRepository(env["app"], env["worker"], config)
        try:
            request = ProfileSearchRequest(q="test")
            ctx = await repo.prepare(env["claims"], request)
            assert ctx.target.name == env["target"].name and ctx.physical_uuid == "query-test-uuid"
            value = actual_candidate(env)
            proof = await repo.verify(env["claims"], request, ctx, (value,), (value,))
            assert proof.lexical == proof.semantic == ()
            seed_visibility(env)
            proof = await repo.verify(env["claims"], request, ctx, (value,), (value,))
            assert proof.lexical == proof.semantic == (value,)
            assert proof.titles == {value.item_id: "خودکار قرمز"}
            with env["admin"].begin() as c:
                c.execute(
                    text(
                        "UPDATE platform.canonical_item SET head_revision=2 WHERE tenant_id=:tenant"
                    ),
                    {"tenant": env["tenant"]},
                )
            proof = await repo.verify(env["claims"], request, ctx, (value,), (value,))
            assert proof.lexical == proof.semantic == ()
        finally:
            await repo.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "change", ["revoke", "pause", "generation", "input_hash", "foreign_claims"]
)
def test_real_repository_refuses_changed_authority_and_drops_stale_semantic_evidence(
    query_env, change
):
    async def scenario():
        env, config = query_env, settings(search_hybrid_query_timeout_ms=3000)
        seed_visibility(env)
        repo = PostgresRepository(env["app"], env["worker"], config)
        try:
            request = ProfileSearchRequest(q="test")
            ctx = await repo.prepare(env["claims"], request)
            value = actual_candidate(env)
            caller = env["claims"]
            if change == "revoke":
                with env["admin"].begin() as c:
                    c.execute(
                        text(
                            "UPDATE platform.source_registration SET active=false WHERE tenant_id=:tenant"
                        ),
                        {"tenant": env["tenant"]},
                    )
            elif change == "pause":
                store.set_enabled(env["worker"], env["tenant"], env["generation"], False)
            elif change == "generation":
                with env["admin"].begin() as c:
                    c.execute(
                        text(
                            "UPDATE platform.search_generation SET state='retained',version=version+1 WHERE tenant_id=:tenant"
                        ),
                        {"tenant": env["tenant"]},
                    )
            elif change == "foreign_claims":
                caller = caller.model_copy(update={"tenant_id": "foreign"})
            else:
                value = value.model_copy(update={"input_sha256": "sha256:" + "0" * 64})
            if change in ("revoke", "generation", "foreign_claims"):
                with pytest.raises(AcceptanceError):
                    await repo.verify(caller, request, ctx, (value,), (value,))
            else:
                proof = await repo.verify(caller, request, ctx, (value,), (value,))
                assert proof.lexical == (value,) and proof.semantic == ()
        finally:
            await repo.aclose()

    asyncio.run(scenario())


def test_real_repository_default_off_does_not_read_internal_vector_metadata(query_env):
    async def scenario():
        env, metadata = query_env, Mock()
        repo = PostgresRepository(env["app"], metadata, QuerySettings())
        try:
            request = ProfileSearchRequest(q="test")
            ctx = await repo.prepare(env["claims"], request)
            assert ctx.target is None and ctx.physical_uuid is None
            await repo.verify(env["claims"], request, ctx, (), ())
            assert not metadata.method_calls
        finally:
            await repo.aclose()

    asyncio.run(scenario())


def test_real_repository_rejects_candidate_with_forged_tenant_label(query_env):
    async def scenario():
        env, config = query_env, settings(search_hybrid_query_timeout_ms=3000)
        seed_visibility(env)
        repo = PostgresRepository(env["app"], env["worker"], config)
        try:
            request = ProfileSearchRequest(q="test")
            ctx = await repo.prepare(env["claims"], request)
            value = actual_candidate(env).model_copy(update={"tenant_id": "foreign"})
            proof = await repo.verify(env["claims"], request, ctx, (value,), (value,))
            assert proof.lexical == proof.semantic == ()
        finally:
            await repo.aclose()

    asyncio.run(scenario())


def test_real_proofs_and_native_async_http_execute_one_verified_fused_query(query_env):
    async def scenario():
        env, config = (
            query_env,
            settings(search_hybrid_query_timeout_ms=3000, search_hybrid_semantic_timeout_ms=1000),
        )
        seed_visibility(env)
        repo = PostgresRepository(env["app"], env["worker"], config)
        try:
            ctx = await repo.prepare(env["claims"], ProfileSearchRequest(q="test"))
            value = actual_candidate(env)
            protocol = ProtocolEngine()
            VectorEngine(protocol).ensure(ctx.target, None)
            protocol.resources[ctx.target.name]["settings"]["index"]["uuid"] = ctx.physical_uuid
            calls = []

            async def handle(request):
                calls.append(request.url.path)
                if request.url.host == "encoder":
                    return httpx.Response(
                        200,
                        json={
                            "model": ctx.target.manifest.model_id,
                            "data": [{"index": 0, "embedding": [3, 4]}],
                        },
                    )
                assert request.url.path in (
                    "/" + ctx.target.name,
                    "/" + ctx.target.name + "/_search",
                    "/" + ctx.physical_index + "/_search",
                )
                if request.method == "GET":
                    return httpx.Response(
                        200, json={ctx.target.name: protocol.resources[ctx.target.name]}
                    )
                return httpx.Response(
                    200, json=payload(ctx, value, "knn" in json.loads(request.content)["query"])
                )

            async with httpx.AsyncClient(
                base_url="http://search", transport=httpx.MockTransport(handle)
            ) as client:
                backend = QueryHTTP(
                    application(), config, search_client=client, embedding_client=client
                )
                result = await HybridRetriever(repo, backend, config).search(
                    env["claims"], ProfileSearchRequest(q="test")
                )
            assert result.semantic_status == "used" and [row.item_id for row in result.items] == [
                value.item_id
            ]
            assert result.items[0].title == "خودکار قرمز"
            assert result.items[0].score == pytest.approx(1 / 61 + 0.7 / 61)
            assert len(calls) == 4
        finally:
            await repo.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize("phase", ["prepare", "verify"])
def test_optional_metadata_timeout_cannot_exhaust_canonical_proof_capacity(
    query_env, monkeypatch, phase
):
    async def scenario():
        env, config = (
            query_env,
            settings(
                search_hybrid_query_timeout_ms=3000,
                search_hybrid_query_concurrency=1,
                search_hybrid_metadata_timeout_ms=5,
            ),
        )
        seed_visibility(env)
        repo = PostgresRepository(env["app"], env["worker"], config)
        entered, release = threading.Event(), threading.Event()
        loop = asyncio.get_running_loop()
        deadline = asyncio.timeout(5)

        def metadata_timeout(delay):
            assert delay == pytest.approx(0.005)
            return deadline

        def block(_):
            entered.set()
            # Fire the real asyncio deadline only after the metadata worker starts.
            loop.call_soon_threadsafe(deadline.reschedule, loop.time())
            release.wait()
            return None, None

        try:
            request = ProfileSearchRequest(q="test")
            value = actual_candidate(env)
            if phase == "verify":
                ctx = await repo.blocking.call(repo._prepare, env["claims"], request)
                ctx = replace(ctx, target=env["target"], physical_uuid="query-test-uuid")
            with monkeypatch.context() as patch:
                patch.setattr(asyncio, "timeout", metadata_timeout)
                patch.setattr(repo, "_binding", block)
                if phase == "prepare":
                    ctx = await repo.prepare(env["claims"], request)
                    assert ctx.target is None and ctx.physical_uuid is None
                proof = await repo.verify(
                    env["claims"], request, ctx, (value,), (value,) if phase == "verify" else ()
                )
            assert entered.is_set() and deadline.expired()
            assert proof.lexical == (value,) and proof.semantic == ()
            assert proof.semantic_witness == ("timeout" if phase == "verify" else "current")
            assert repo.metadata_blocking._pending
        finally:
            release.set()
            await repo.aclose()

    asyncio.run(scenario())


def test_serving_witness_statement_timeout_keeps_verified_lexical_results(query_env, monkeypatch):
    async def scenario():
        env = query_env
        seed_visibility(env)
        value = actual_candidate(env)
        repo = ServingRepository(env["app"], settings(search_hybrid_metadata_timeout_ms=20))

        def delayed_binding(connection, context):
            connection.execute(text("SELECT pg_sleep(0.2)"))
            pytest.fail("The witness should hit its statement timeout.")

        try:
            request = ProfileSearchRequest(q="test")
            ctx = await repo.blocking.call(repo._prepare, env["claims"], request)
            ctx = replace(ctx, target=env["target"], physical_uuid="query-test-uuid")
            monkeypatch.setattr(repo, "_binding_on", delayed_binding)
            proof = await repo.verify(env["claims"], request, ctx, (value,), (value,))
            assert proof.semantic_witness == "timeout"
            assert proof.lexical == (value,) and proof.semantic == ()
        finally:
            await repo.aclose()

    asyncio.run(scenario())
