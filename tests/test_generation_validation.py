import time
from uuid import uuid4

import pytest
from sqlalchemy import text
from test_acceptance import body, post
from test_acceptance import setup as setup_fixture
from test_generation_catchup import _baseline, _finish_catchup
from test_generation_catchup import _take as take_catchup
from test_generation_catchup import indexing as indexing_fixture
from test_mutation_lifecycle import mutation
from test_projection import claim as projection_claim
from test_projection import finish
from test_projection import projection as projection_fixture

from search_platform.indexing.catchup import process as process_catchup
from search_platform.indexing.document import identity, index_name
from search_platform.indexing.validation import claim as claim_validation
from search_platform.indexing.validation import process as process_validation
from search_platform.indexing.validation import retry as retry_validation
from search_platform.infrastructure.opensearch import EngineFailure
from search_platform.projection.store import LeaseLost

setup = setup_fixture
projection = projection_fixture
indexing = indexing_fixture


def _headers(fixture, index=0):
    return {"Authorization": f"Bearer {fixture['tokens'][index]}"}


def _caught(fixture):
    generation, accepted = _baseline(fixture)
    response = fixture["client"].post(
        f"/v1/generations/{generation}/catch-up", headers=_headers(fixture)
    )
    assert response.status_code == 202
    assert process_catchup(fixture["worker"], take_catchup(fixture)) == "caught_up"
    fixture["adapter"].request("POST", f"/{index_name(generation)}/_refresh").raise_for_status()
    return generation, accepted


def _request(fixture, generation):
    return fixture["client"].post(
        f"/v1/generations/{generation}/validate", headers=_headers(fixture)
    )


def _due(fixture):
    with fixture["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.generation_validation
              SET next_attempt_at=clock_timestamp() WHERE tenant_id=:tenant AND status IN ('pending','retry_wait')"""),
            {"tenant": fixture["tenants"][0]},
        )


def _take(fixture, worker="validation-test", lease=30):
    result = claim_validation(fixture["worker"], fixture["tenants"][0], worker, lease)
    assert result is not None
    return result


def _row(fixture, generation):
    with fixture["admin"].connect() as connection:
        return (
            connection.execute(
                text("""SELECT * FROM platform.generation_validation
                  WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": fixture["tenants"][0], "generation": generation},
            )
            .mappings()
            .one()
        )


def _step(fixture):
    work = _take(fixture)
    try:
        return process_validation(fixture["worker"], fixture["adapter"], work)
    except EngineFailure as error:
        retry_validation(fixture["worker"], work, error.code, terminal=error.terminal)
        return "failed" if error.terminal else "retry_wait"


def _finish_validation(fixture, generation, limit=20):
    for _ in range(limit):
        row = _row(fixture, generation)
        if row["status"] in ("validated", "stale", "superseded", "failed"):
            return row
        _due(fixture)
        _step(fixture)
    raise AssertionError("validation did not terminate")


def _replace_document(fixture, generation, change):
    tenant = fixture["tenants"][0]
    stored = fixture["adapter"].get(generation, tenant, "same-item")
    assert stored is not None
    document = dict(stored["_source"])
    change(document)
    response = fixture["adapter"].request(
        "PUT",
        f"/{index_name(generation)}/_doc/{identity(tenant, 'same-item')}",
        params={
            "version": int(stored["_version"]) + 100,
            "version_type": "external",
            "refresh": "wait_for",
        },
        json=document,
    )
    response.raise_for_status()


def _reach_phase(fixture, generation, phase):
    for _ in range(12):
        row = _row(fixture, generation)
        if row["phase"] == phase:
            return row
        assert row["status"] not in ("failed", "stale", "superseded", "validated")
        _due(fixture)
        _step(fixture)
    raise AssertionError(f"validation did not reach {phase}")


def test_successful_validation_is_idempotent_and_safe_activation_succeeds(indexing):
    generation, _ = _caught(indexing)
    response = _request(indexing, generation)
    assert response.status_code == 202, response.text
    duplicate = _request(indexing, generation)
    assert duplicate.status_code == 200 and duplicate.json()["duplicate"] is True
    result = _finish_validation(indexing, generation)
    assert result["status"] == "validated"
    assert result["expected_documents"] == result["verified_documents"] == 1
    assert result["query_checks_passed"] >= 3
    status = indexing["client"].get(
        f"/v1/generations/{generation}/validation", headers=_headers(indexing)
    )
    assert status.status_code == 200 and status.json()["status"] == "validated"
    activation = indexing["client"].post(
        f"/v1/generations/{generation}/activate",
        headers={**_headers(indexing), "Idempotency-Key": str(uuid4())},
    )
    assert activation.status_code == 200
    assert activation.json()["state"] == "active"


def test_validation_requires_current_catchup_and_authority(indexing):
    generation, _ = _baseline(indexing)
    assert _request(indexing, generation).status_code == 409
    assert indexing["client"].get(f"/v1/generations/{generation}/validation").status_code == 401
    assert (
        indexing["client"]
        .post(
            f"/v1/generations/{generation}/validate",
            headers={"Authorization": f"Bearer {indexing['other']}"},
        )
        .status_code
        == 403
    )


def test_mapping_mismatch_fails_preflight(indexing):
    generation, _ = _caught(indexing)
    assert _request(indexing, generation).status_code == 202
    response = indexing["adapter"].request(
        "PUT",
        f"/{index_name(generation)}/_mapping",
        json={"properties": {"unexpected": {"type": "keyword"}}},
    )
    response.raise_for_status()
    assert _step(indexing) == "failed"
    row = _row(indexing, generation)
    assert row["status"] == "failed"
    assert row["last_error_code"] == "GENERATION_MAPPING_MISMATCH"


@pytest.mark.parametrize(
    ("kind", "change", "code", "counter"),
    [
        (
            "revision",
            lambda document: document.update(canonical_revision=999),
            "STALE_DOCUMENT_REVISION",
            "stale_revision_count",
        ),
        (
            "incarnation",
            lambda document: document.update(incarnation=str(uuid4())),
            "STALE_DOCUMENT_REVISION",
            "stale_revision_count",
        ),
        (
            "hash",
            lambda document: document.update(projection_hash="sha256:corrupt"),
            "CONTENT_HASH_MISMATCH",
            "hash_mismatch_count",
        ),
        (
            "lifecycle",
            lambda document: document.update(lifecycle="active", searchable=True),
            "LIFECYCLE_MISMATCH",
            "lifecycle_mismatch_count",
        ),
        (
            "tenant",
            lambda document: document.update(tenant_id="foreign-tenant"),
            "TENANT_MISMATCH",
            "tenant_mismatch_count",
        ),
    ],
    ids=lambda value: value if isinstance(value, str) else None,
)
def test_document_corruption_is_deterministically_rejected(indexing, kind, change, code, counter):
    generation, _ = _caught(indexing)
    _replace_document(indexing, generation, change)
    assert _request(indexing, generation).status_code == 202
    assert _step(indexing) == "pending"
    assert _step(indexing) == "failed"
    row = _row(indexing, generation)
    assert row["last_error_code"] == code
    assert row[counter] == 1
    assert len(row["failure_samples"]) == 1
    assert "_source" not in row["failure_samples"][0]


def test_missing_document_is_rejected_without_advancing_cursor(indexing):
    generation, _ = _caught(indexing)
    tenant = indexing["tenants"][0]
    response = indexing["adapter"].request(
        "DELETE",
        f"/{index_name(generation)}/_doc/{identity(tenant, 'same-item')}",
        params={"refresh": "wait_for"},
    )
    response.raise_for_status()
    assert _request(indexing, generation).status_code == 202
    assert _step(indexing) == "pending"
    assert _step(indexing) == "failed"
    row = _row(indexing, generation)
    assert row["last_error_code"] == "MISSING_DOCUMENT"
    assert row["missing_documents"] == 1 and row["cursor_item_id"] == ""


@pytest.mark.parametrize("leak", [False, True], ids=["extra", "foreign-tenant"])
def test_extra_document_and_tenant_leakage_fail_aggregate_reconciliation(indexing, leak):
    generation, _ = _caught(indexing)
    tenant = indexing["tenants"][0]
    stored = indexing["adapter"].get(generation, tenant, "same-item")
    assert stored is not None
    document = dict(stored["_source"])
    document["item_id"] = "unexpected-item"
    if leak:
        document["tenant_id"] = indexing["tenants"][1]
    response = indexing["adapter"].request(
        "PUT",
        f"/{index_name(generation)}/_doc/{identity(document['tenant_id'], 'unexpected-item')}",
        params={"version": 1, "version_type": "external", "refresh": "wait_for"},
        json=document,
    )
    response.raise_for_status()
    assert _request(indexing, generation).status_code == 202
    _reach_phase(indexing, generation, "aggregate")
    assert _step(indexing) == "failed"
    row = _row(indexing, generation)
    assert row["last_error_code"] == ("TENANT_LEAKAGE" if leak else "UNEXPECTED_DOCUMENTS")
    assert row["unexpected_documents"] == 1
    assert row["tenant_mismatch_count"] == (1 if leak else 0)


def test_supported_total_gate_and_query_correctness_failure_are_blocking(indexing, monkeypatch):
    generation, _ = _caught(indexing)
    assert _request(indexing, generation).status_code == 202
    _reach_phase(indexing, generation, "aggregate")
    original_counts = indexing["adapter"].validation_counts

    def wrong_counts(candidate):
        result = original_counts(candidate)
        result["searchable"] += 1
        return result

    monkeypatch.setattr(indexing["adapter"], "validation_counts", wrong_counts)
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.generation_validation SET visibility_retry_count=5
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": indexing["tenants"][0], "generation": generation},
        )
    assert _step(indexing) == "failed"
    assert _row(indexing, generation)["last_error_code"] == "GENERATION_COUNT_MISMATCH"


def test_query_runtime_is_reused_and_tenant_gate_failure_is_blocking(indexing, monkeypatch):
    generation, _ = _caught(indexing)
    assert _request(indexing, generation).status_code == 202
    _reach_phase(indexing, generation, "query_checks")
    original = indexing["adapter"].lexical_search

    def leaking(candidate, tenant, query, *, size=20):
        if tenant.endswith("-validation-other"):
            return [{"item_id": "leak"}]
        return original(candidate, tenant, query, size=size)

    monkeypatch.setattr(indexing["adapter"], "lexical_search", leaking)
    assert _step(indexing) == "failed"
    row = _row(indexing, generation)
    assert row["last_error_code"] == "QUERY_CORRECTNESS_FAILED"
    assert row["query_checks_failed"] == 1


@pytest.mark.parametrize("phase", ["reconcile", "query_checks"])
def test_mutation_during_validation_makes_result_stale_and_requires_catchup(
    indexing, monkeypatch, phase
):
    generation, _ = _caught(indexing)
    assert _request(indexing, generation).status_code == 202
    _reach_phase(indexing, generation, phase)
    method_name = "search_documents" if phase == "reconcile" else "lexical_search"
    original = getattr(indexing["adapter"], method_name)
    changed = False

    def mutate_boundary(*args, **kwargs):
        nonlocal changed
        if not changed:
            with indexing["admin"].begin() as connection:
                connection.execute(
                    text("""UPDATE platform.ownership_scope
                      SET mutation_revision=mutation_revision+1 WHERE tenant_id=:tenant"""),
                    {"tenant": indexing["tenants"][0]},
                )
            changed = True
        return original(*args, **kwargs)

    monkeypatch.setattr(indexing["adapter"], method_name, mutate_boundary)
    assert _step(indexing) == "pending"
    assert _step(indexing) == "stale"
    row = _row(indexing, generation)
    assert row["last_error_code"] == "VALIDATION_BOUNDARY_STALE"
    assert _request(indexing, generation).status_code == 409


@pytest.mark.parametrize(
    "change",
    ["authority", "scope", "placement", "generation_epoch", "schema", "topology"],
)
def test_incompatible_fence_change_supersedes_validation(indexing, change):
    generation, _ = _caught(indexing)
    assert _request(indexing, generation).status_code == 202
    with indexing["admin"].begin() as connection:
        params = {"tenant": indexing["tenants"][0], "generation": generation}
        if change == "authority":
            connection.execute(
                text(
                    "UPDATE platform.ownership_scope SET authority_generation=2 WHERE tenant_id=:tenant"
                ),
                params,
            )
        elif change == "scope":
            connection.execute(
                text("UPDATE platform.ownership_scope SET scope_epoch=2 WHERE tenant_id=:tenant"),
                params,
            )
        elif change == "placement":
            connection.execute(
                text("UPDATE platform.tenant SET placement_epoch=2 WHERE tenant_id=:tenant"),
                params,
            )
        elif change == "generation_epoch":
            connection.execute(
                text("""UPDATE platform.generation_validation SET generation_epoch=generation_epoch+1
                  WHERE tenant_id=:tenant AND generation_id=:generation"""),
                params,
            )
        elif change == "schema":
            connection.execute(
                text("""UPDATE platform.generation_validation SET schema_version='incompatible'
                  WHERE tenant_id=:tenant AND generation_id=:generation"""),
                params,
            )
        else:
            connection.execute(
                text("""UPDATE platform.generation_validation SET validation_boundary='[]'::jsonb
                  WHERE tenant_id=:tenant AND generation_id=:generation"""),
                params,
            )
    assert _step(indexing) == "superseded"
    assert _row(indexing, generation)["status"] == "superseded"


def test_transient_engine_outage_retries_and_recovers(indexing, monkeypatch):
    generation, _ = _caught(indexing)
    assert _request(indexing, generation).status_code == 202
    original = indexing["adapter"].verify_validation_structure

    def unavailable(_generation, _analyzer_version="1.0"):
        raise EngineFailure("ENGINE_UNAVAILABLE")

    monkeypatch.setattr(indexing["adapter"], "verify_validation_structure", unavailable)
    assert _step(indexing) == "retry_wait"
    row = _row(indexing, generation)
    assert row["status"] == "retry_wait" and row["completed_at"] is None
    monkeypatch.setattr(indexing["adapter"], "verify_validation_structure", original)
    assert _finish_validation(indexing, generation)["status"] == "validated"


def test_natural_refresh_lag_retries_without_forced_refresh(indexing):
    generation, accepted = _caught(indexing)
    settings = indexing["adapter"].request(
        "PUT",
        f"/{index_name(generation)}/_settings",
        json={"index": {"refresh_interval": "-1"}},
    )
    settings.raise_for_status()
    changed = post(
        indexing,
        mutation("patch", accepted, event="validation-refresh", title="Naturally visible"),
    )
    assert changed.status_code == 202
    finish(indexing, projection_claim(indexing))
    catchup = indexing["client"].post(
        f"/v1/generations/{generation}/catch-up", headers=_headers(indexing)
    )
    assert catchup.status_code == 200
    assert _finish_catchup(indexing, generation)["status"] == "caught_up"
    assert _request(indexing, generation).status_code == 202
    assert _step(indexing) == "pending"
    assert _step(indexing) == "retry_wait"
    assert _row(indexing, generation)["last_error_code"] == "VALIDATION_VISIBILITY_PENDING"
    settings = indexing["adapter"].request(
        "PUT",
        f"/{index_name(generation)}/_settings",
        json={"index": {"refresh_interval": "100ms"}},
    )
    settings.raise_for_status()
    time.sleep(0.5)
    assert _finish_validation(indexing, generation)["status"] == "validated"


def test_cursor_restart_lease_reclaim_and_stale_worker_fencing(indexing):
    generation, _ = _caught(indexing)
    for number in range(2):
        accepted = post(
            indexing,
            body(
                event_id=f"validation-extra-{number}",
                entity={"type": "item", "id": f"validation-item-{number}"},
                payload={"title": f"Validation {number}"},
            ),
        )
        assert accepted.status_code == 202
        finish(indexing, projection_claim(indexing))
    catchup = indexing["client"].post(
        f"/v1/generations/{generation}/catch-up", headers=_headers(indexing)
    )
    assert catchup.status_code == 200
    assert _finish_catchup(indexing, generation)["status"] == "caught_up"
    indexing["adapter"].request("POST", f"/{index_name(generation)}/_refresh").raise_for_status()
    assert _request(indexing, generation).status_code == 202
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.generation_validation SET batch_size=1
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": indexing["tenants"][0], "generation": generation},
        )
    assert _step(indexing) == "pending"
    assert _step(indexing) == "pending"
    checkpoint = _row(indexing, generation)
    assert checkpoint["verified_documents"] == 1 and checkpoint["cursor_item_id"]
    stale = _take(indexing, worker="crashed", lease=1)
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.generation_validation
              SET lease_until=clock_timestamp()-interval '1 second'
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": indexing["tenants"][0], "generation": generation},
        )
    current = _take(indexing, worker="restarted")
    with pytest.raises(LeaseLost):
        process_validation(indexing["worker"], indexing["adapter"], stale)
    assert process_validation(indexing["worker"], indexing["adapter"], current) == "pending"
    resumed = _row(indexing, generation)
    assert resumed["verified_documents"] == 2
    assert resumed["cursor_item_id"] > checkpoint["cursor_item_id"]
