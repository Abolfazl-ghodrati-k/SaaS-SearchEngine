from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import pytest
from generation_test_support import activate_legacy_fixture
from generation_test_support import prepare_legacy_fixture as prepare
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from test_acceptance import setup as setup_fixture
from test_generation_catchup import _baseline
from test_generation_catchup import indexing as indexing_fixture
from test_generation_rebuild import due_rebuild, managed_generation, take_rebuild
from test_generation_validation import _finish_validation
from test_generation_validation import _request as request_validation
from test_mutation_lifecycle import mutation
from test_projection import claim as projection_claim
from test_projection import finish
from test_projection import projection as projection_fixture

from search_platform.canonical_acceptance.service import accept_item
from search_platform.contracts.acceptance import ItemPatchMutation
from search_platform.contracts.errors import AcceptanceError
from search_platform.indexing import generations
from search_platform.indexing.activation import activate
from search_platform.indexing.catchup import claim as claim_catchup
from search_platform.indexing.catchup import process as process_catchup
from search_platform.indexing.document import index_name
from search_platform.indexing.generations import create
from search_platform.indexing.rebuild import process as process_rebuild
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.search.service import resolve_active_generation
from search_platform.tenancy.authentication import verify_bearer

setup = setup_fixture
projection = projection_fixture
indexing = indexing_fixture


def _headers(fixture, request_id=None, index=0):
    return {
        "Authorization": f"Bearer {fixture['tokens'][index]}",
        "Idempotency-Key": str(request_id or uuid4()),
    }


def _validated(fixture):
    with fixture["admin"].connect() as connection:
        existing = connection.execute(
            text("SELECT count(*) FROM platform.canonical_item WHERE tenant_id=:tenant"),
            {"tenant": fixture["tenants"][0]},
        ).scalar_one()
    if existing:
        generation, _ = managed_generation(fixture)
        assert process_rebuild(fixture["worker"], take_rebuild(fixture)) == "pending"
        due_rebuild(fixture)
        assert process_rebuild(fixture["worker"], take_rebuild(fixture)) == "pending"
        work = claim_index(fixture["worker"], fixture["tenants"][0], "activation-index")
        assert work is not None and process_index(fixture["worker"], fixture["adapter"], work)
        due_rebuild(fixture)
        assert process_rebuild(fixture["worker"], take_rebuild(fixture)) == "rebuilt"
        with fixture["admin"].connect() as connection:
            canonical = (
                connection.execute(
                    text("""SELECT item_id,incarnation,head_revision,domain_revision
                      FROM platform.canonical_item WHERE tenant_id=:tenant LIMIT 1"""),
                    {"tenant": fixture["tenants"][0]},
                )
                .mappings()
                .one()
            )
        accepted = {
            "entity": {"incarnation": str(canonical["incarnation"])},
            "result": {
                "head_revision": canonical["head_revision"],
                "domain_revision": canonical["domain_revision"],
            },
        }
    else:
        generation, accepted = _baseline(fixture)
    requested = fixture["client"].post(
        f"/v1/generations/{generation}/catch-up",
        headers={"Authorization": f"Bearer {fixture['tokens'][0]}"},
    )
    assert requested.status_code == 202
    work = claim_catchup(fixture["worker"], fixture["tenants"][0], "activation-catchup")
    assert work is not None and process_catchup(fixture["worker"], work) == "caught_up"
    fixture["adapter"].request("POST", f"/{index_name(generation)}/_refresh").raise_for_status()
    assert request_validation(fixture, generation).status_code == 202
    assert _finish_validation(fixture, generation)["status"] == "validated"
    return generation, accepted


def _activate(fixture, generation, request_id=None):
    return fixture["client"].post(
        f"/v1/generations/{generation}/activate",
        headers=_headers(fixture, request_id),
    )


def _states(fixture):
    with fixture["admin"].connect() as connection:
        return dict(
            connection.execute(
                text("""SELECT generation_id,state FROM platform.search_generation
                  WHERE tenant_id=:tenant"""),
                {"tenant": fixture["tenants"][0]},
            ).all()
        )


def test_first_activation_is_serving_and_persists_audit(indexing):
    generation, _ = _validated(indexing)
    request_id = uuid4()
    response = _activate(indexing, generation, request_id)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "generation_id": str(generation),
        "state": "active",
        "activated_at": response.json()["activated_at"],
        "previous_generation_id": None,
        "activation_request_id": str(request_id),
        "status": "activated",
        "duplicate": False,
    }
    claims = verify_bearer(f"Bearer {indexing['tokens'][0]}", indexing["settings"])
    assert resolve_active_generation(indexing["runtime"], claims).generation_id == generation
    with indexing["admin"].connect() as connection:
        audit = connection.execute(
            text("""SELECT validation_boundary_hash,requested_by_source_id
              FROM platform.generation_activation WHERE tenant_id=:tenant"""),
            {"tenant": indexing["tenants"][0]},
        ).one()
    assert audit.validation_boundary_hash.startswith("sha256:")
    assert audit.requested_by_source_id == "source"


def test_replacement_retains_previous_physical_generation(indexing):
    old, _ = _validated(indexing)
    assert _activate(indexing, old).status_code == 200
    candidate, _ = _validated(indexing)
    claims = verify_bearer(f"Bearer {indexing['tokens'][0]}", indexing["settings"])
    assert resolve_active_generation(indexing["runtime"], claims).generation_id == old
    response = _activate(indexing, candidate)
    assert response.status_code == 200
    assert response.json()["previous_generation_id"] == str(old)
    assert _states(indexing) == {old: "retained", candidate: "active"}
    assert resolve_active_generation(indexing["runtime"], claims).generation_id == candidate
    assert indexing["adapter"].request("HEAD", f"/sp-title-v1-{old.hex}").status_code == 200


def test_not_ready_failed_and_stale_validation_preserve_serving(indexing):
    candidate, accepted = _validated(indexing)
    first = _activate(indexing, candidate)
    assert first.status_code == 200
    other = create(indexing["admin"], indexing["tenants"][0])
    prepare(indexing["worker"], indexing["adapter"], indexing["tenants"][0], other)
    assert _activate(indexing, other).json()["error"]["code"] == "NOT_READY"

    stale, _ = _validated(indexing)
    changed = indexing["client"].post(
        "/v1/canonical/mutations",
        json=mutation(
            "patch", accepted, event="activation-stale", title="Changed after validation"
        ),
        headers={"Authorization": f"Bearer {indexing['tokens'][0]}"},
    )
    assert changed.status_code == 202
    response = _activate(indexing, stale)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "STALE_VALIDATION"
    assert _states(indexing)[candidate] == "active"


@pytest.mark.parametrize("gate", ("rebuild", "catchup", "validation"))
def test_not_ready_classifies_rebuild_catchup_and_validation_gates(indexing, gate):
    tenant = indexing["tenants"][0]
    if gate == "rebuild":
        generation = create(indexing["admin"], tenant)
        prepare(indexing["worker"], indexing["adapter"], tenant, generation)
    else:
        generation, _ = _baseline(indexing)
        if gate == "validation":
            requested = indexing["client"].post(
                f"/v1/generations/{generation}/catch-up",
                headers={"Authorization": f"Bearer {indexing['tokens'][0]}"},
            )
            assert requested.status_code == 202
            work = claim_catchup(indexing["worker"], tenant, "not-ready-catchup")
            assert work is not None
            assert process_catchup(indexing["worker"], work) == "caught_up"
    response = _activate(indexing, generation)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "NOT_READY"
    assert _states(indexing)[generation] == "building"


def test_authority_and_placement_fences_supersede_and_forbidden_source(indexing):
    generation, _ = _validated(indexing)
    forbidden = indexing["client"].post(
        f"/v1/generations/{generation}/activate",
        headers={
            "Authorization": f"Bearer {indexing['other']}",
            "Idempotency-Key": str(uuid4()),
        },
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["code"] == "GENERATION_CONTROL_FORBIDDEN"
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.ownership_scope SET scope_epoch=scope_epoch+1
              WHERE tenant_id=:tenant"""),
            {"tenant": indexing["tenants"][0]},
        )
    superseded = _activate(indexing, generation)
    assert superseded.status_code == 409
    assert superseded.json()["error"]["code"] == "SUPERSEDED"


def test_exact_retry_and_concurrent_same_candidate_are_one_activation(indexing):
    old, _ = _validated(indexing)
    assert _activate(indexing, old).status_code == 200
    generation, _ = _validated(indexing)
    request_id = uuid4()
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: _activate(indexing, generation, request_id), range(2)))
    assert [response.status_code for response in responses] == [200, 200]
    assert sorted(response.json()["duplicate"] for response in responses) == [False, True]
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text("""SELECT count(*) FROM platform.generation_activation
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": indexing["tenants"][0], "generation": generation},
            ).scalar_one()
            == 1
        )
        assert (
            connection.execute(
                text("""SELECT count(*) FROM platform.generation_transition
              WHERE tenant_id=:tenant AND generation_id=:generation AND state='retained'"""),
                {"tenant": indexing["tenants"][0], "generation": old},
            ).scalar_one()
            == 1
        )
    assert _states(indexing) == {old: "retained", generation: "active"}


def test_concurrent_different_candidates_have_one_serving_winner(indexing):
    old, _ = _validated(indexing)
    assert _activate(indexing, old).status_code == 200
    first, _ = _validated(indexing)
    second, _ = _validated(indexing)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(
            pool.map(lambda generation: _activate(indexing, generation), (first, second))
        )
    assert sorted(response.status_code for response in responses) == [200, 409]
    loser = next(response for response in responses if response.status_code == 409)
    assert loser.json()["error"]["code"] == "CONFLICT"
    states = _states(indexing)
    assert list(states.values()).count("active") == 1
    assert list(states.values()).count("building") == 1
    assert states[old] == "retained"


def test_activation_does_not_call_opensearch(indexing, monkeypatch):
    generation, _ = _validated(indexing)

    def forbidden(*_args, **_kwargs):
        raise AssertionError("activation attempted OpenSearch I/O")

    monkeypatch.setattr(indexing["adapter"], "request", forbidden)
    monkeypatch.setattr(indexing["adapter"], "ready", forbidden)
    assert _activate(indexing, generation).status_code == 200


def test_legacy_fixture_helper_rejects_managed_generation(indexing):
    generation, _ = _validated(indexing)
    with pytest.raises(ValueError, match="safe activation API"):
        activate_legacy_fixture(indexing["admin"], indexing["tenants"][0], generation)
    assert _states(indexing)[generation] == "building"
    assert not hasattr(generations, "activate")


def test_conflicting_idempotency_key_reuse_is_controlled(indexing):
    first, _ = _validated(indexing)
    request_id = uuid4()
    assert _activate(indexing, first, request_id).status_code == 200
    second, _ = _validated(indexing)
    conflict = _activate(indexing, second, request_id)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "CONFLICT"
    assert _states(indexing) == {first: "active", second: "building"}


def test_database_rejects_two_active_generations(indexing):
    first, _ = _validated(indexing)
    assert _activate(indexing, first).status_code == 200
    second, _ = _validated(indexing)
    with pytest.raises(IntegrityError):
        with indexing["admin"].begin() as connection:
            connection.execute(
                text("""UPDATE platform.search_generation
                  SET state='active',version=version+1,activated_at=clock_timestamp()
                  WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": indexing["tenants"][0], "generation": second},
            )
    assert _states(indexing) == {first: "active", second: "building"}


@pytest.mark.parametrize(
    "change",
    ("authority", "scope", "placement", "generation_epoch", "schema"),
)
def test_incompatible_activation_fences_are_superseded(indexing, change):
    generation, _ = _validated(indexing)
    with indexing["admin"].begin() as connection:
        if change == "authority":
            statement = """UPDATE platform.ownership_scope
              SET authority_generation=authority_generation+1 WHERE tenant_id=:tenant"""
        elif change == "scope":
            statement = """UPDATE platform.ownership_scope
              SET scope_epoch=scope_epoch+1 WHERE tenant_id=:tenant"""
        elif change == "placement":
            statement = """UPDATE platform.tenant
              SET placement_epoch=placement_epoch+1 WHERE tenant_id=:tenant"""
        elif change == "generation_epoch":
            statement = """UPDATE platform.generation_validation
              SET generation_epoch=generation_epoch+1 WHERE tenant_id=:tenant"""
        else:
            statement = """UPDATE platform.generation_validation
              SET schema_version='incompatible' WHERE tenant_id=:tenant"""
        connection.execute(text(statement), {"tenant": indexing["tenants"][0]})
    response = _activate(indexing, generation)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "SUPERSEDED"
    assert _states(indexing)[generation] == "building"


def test_mutation_first_race_rejects_stale_activation(indexing):
    old, _ = _validated(indexing)
    assert _activate(indexing, old).status_code == 200
    candidate, accepted = _validated(indexing)
    claims = verify_bearer(f"Bearer {indexing['tokens'][0]}", indexing["settings"])
    patch = ItemPatchMutation.model_validate(
        mutation("patch", accepted, event="mutation-first", title="Mutation wins")
    )
    mutation_locked = Event()
    release_mutation = Event()
    activation_reached_scope = Event()

    def mutation_checkpoint(stage):
        if stage == "before_commit":
            mutation_locked.set()
            assert release_mutation.wait(10)

    def activation_checkpoint(stage):
        if stage == "before_scope_lock":
            activation_reached_scope.set()

    with ThreadPoolExecutor(max_workers=2) as pool:
        mutation_future = pool.submit(
            accept_item,
            indexing["runtime"],
            claims,
            patch,
            str(uuid4()),
            checkpoint=mutation_checkpoint,
        )
        assert mutation_locked.wait(10)
        activation_future = pool.submit(
            activate,
            indexing["runtime"],
            claims,
            candidate,
            uuid4(),
            checkpoint=activation_checkpoint,
        )
        assert activation_reached_scope.wait(10)
        assert not activation_future.done()
        release_mutation.set()
        mutation_future.result(timeout=10)
        with pytest.raises(AcceptanceError, match="STALE_VALIDATION"):
            activation_future.result(timeout=10)

    states = _states(indexing)
    assert states[old] == "active"
    assert states[candidate] == "building"
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text("""SELECT count(*) FROM platform.generation_activation
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": indexing["tenants"][0], "generation": candidate},
            ).scalar_one()
            == 0
        )


def test_activation_first_race_routes_later_mutation_to_winner(indexing):
    old, _ = _validated(indexing)
    assert _activate(indexing, old).status_code == 200
    candidate, accepted = _validated(indexing)
    claims = verify_bearer(f"Bearer {indexing['tokens'][0]}", indexing["settings"])
    patch = ItemPatchMutation.model_validate(
        mutation("patch", accepted, event="activation-first", title="Activation wins")
    )
    activation_locked = Event()
    release_activation = Event()
    mutation_started = Event()
    mutation_acquired_scope = Event()

    def activation_checkpoint(stage):
        if stage == "after_scope_lock":
            activation_locked.set()
            assert release_activation.wait(10)

    def mutation_checkpoint(stage):
        if stage == "canonical":
            mutation_acquired_scope.set()

    def mutate():
        mutation_started.set()
        return accept_item(
            indexing["runtime"],
            claims,
            patch,
            str(uuid4()),
            checkpoint=mutation_checkpoint,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        activation_future = pool.submit(
            activate,
            indexing["runtime"],
            claims,
            candidate,
            uuid4(),
            checkpoint=activation_checkpoint,
        )
        assert activation_locked.wait(10)
        mutation_future = pool.submit(mutate)
        assert mutation_started.wait(10)
        assert not mutation_acquired_scope.is_set()
        release_activation.set()
        activation_result = activation_future.result(timeout=10)
        mutation_result = mutation_future.result(timeout=10)

    assert activation_result.generation_id == str(candidate)
    assert mutation_result.result.head_revision == 2
    assert mutation_acquired_scope.is_set()
    assert _states(indexing) == {old: "retained", candidate: "active"}
    finish(indexing, projection_claim(indexing))
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text("""SELECT count(*) FROM platform.index_work
              WHERE tenant_id=:tenant AND generation_id=:generation
                AND projection_revision=2"""),
                {"tenant": indexing["tenants"][0], "generation": candidate},
            ).scalar_one()
            == 1
        )


def test_transaction_failure_rolls_back_state_and_audit(indexing):
    old, _ = _validated(indexing)
    assert _activate(indexing, old).status_code == 200
    generation, _ = _validated(indexing)
    claims = verify_bearer(f"Bearer {indexing['tokens'][0]}", indexing["settings"])

    def crash(stage: str) -> None:
        if stage == "before_commit":
            raise RuntimeError("simulated crash")

    with pytest.raises(RuntimeError, match="simulated crash"):
        activate(indexing["runtime"], claims, generation, uuid4(), checkpoint=crash)
    states = _states(indexing)
    assert states[old] == "active"
    assert states[generation] == "building"
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.generation_activation WHERE tenant_id=:tenant"),
                {"tenant": indexing["tenants"][0]},
            ).scalar_one()
            == 1
        )
        assert connection.execute(
            text("""SELECT retained_at IS NULL FROM platform.search_generation
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": indexing["tenants"][0], "generation": old},
        ).scalar_one()


def test_post_activation_mutation_targets_new_active_generation(indexing):
    generation, accepted = _validated(indexing)
    assert _activate(indexing, generation).status_code == 200
    response = indexing["client"].post(
        "/v1/canonical/mutations",
        json=mutation("patch", accepted, event="after-activation", title="After activation"),
        headers={"Authorization": f"Bearer {indexing['tokens'][0]}"},
    )
    assert response.status_code == 202
    finish(indexing, projection_claim(indexing))
    with indexing["admin"].connect() as connection:
        targeted = connection.execute(
            text("""SELECT count(*) FROM platform.index_work
              WHERE tenant_id=:tenant AND generation_id=:generation
                AND projection_revision=2"""),
            {"tenant": indexing["tenants"][0], "generation": generation},
        ).scalar_one()
    assert targeted == 1
    work = claim_index(indexing["worker"], indexing["tenants"][0], "post-activation-index")
    assert work is not None and process_index(indexing["worker"], indexing["adapter"], work)
    stored = indexing["adapter"].get(generation, indexing["tenants"][0], "same-item")
    assert stored is not None and stored["_version"] == 2
