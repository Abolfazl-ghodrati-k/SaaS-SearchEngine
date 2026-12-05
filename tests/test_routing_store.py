"""Durable policy, paid-key pinning, native ownership and privacy integration.

Gemini runs these against an isolated migrated PostgreSQL environment.
"""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup as setup

from search_platform.contracts.contextual_facets import ContextualCursor, ContextualFirst
from search_platform.contracts.errors import AcceptanceError
from search_platform.measurement import store as measurement
from search_platform.measurement.references import request_digest, verify
from search_platform.routing import control, store
from search_platform.routing.contracts import AdapterResponse, Policy, RouteInput
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer

KEY = "routing-assignment-test-key-at-least-32-bytes"
SIGNING_KEY = "routing-measurement-signing-key-at-least-32-bytes"


def request(session=None, **changes):
    values = {
        "request_id": uuid4(),
        "session_id": session or uuid4(),
        "idempotency_key": SecretStr(str(uuid4())),
        "search": ContextualFirst(q="private-query"),
    }
    return RouteInput.model_validate(values | changes)


@pytest.fixture
def routed(setup):
    settings = setup["settings"].model_copy(
        update={
            "routing_enabled": True,
            "routing_assignment_key": SecretStr(KEY),
            "measurement_enabled": True,
            "measurement_pilot_id": "routing-test",
            "measurement_sources": [tenant + "/source" for tenant in setup["tenants"]],
            "measurement_signing_keys": SecretStr(json.dumps({"v1": SIGNING_KEY})),
            "measurement_active_key_id": "v1",
        }
    )
    claims = verify_bearer("Bearer " + setup["tokens"][0], settings)
    foreign = verify_bearer("Bearer " + setup["tokens"][1], settings)
    with setup["admin"].begin() as connection:
        for tenant in setup["tenants"]:
            connection.execute(
                text("""INSERT INTO platform.source_search_policy(tenant_id,source_id,admitted,reason)
                  VALUES(:tenant,'source',true,'routing synthetic test')
                  ON CONFLICT(tenant_id,source_id) DO UPDATE SET admitted=true"""),
                {"tenant": tenant},
            )
    repository = store.PostgresRoutingRepository(setup["runtime"], settings)
    return setup | {
        "settings": settings,
        "claims": claims,
        "foreign": foreign,
        "repository": repository,
    }


def publish(env, revision=1, **changes):
    policy = Policy.model_validate(
        {
            "revision": revision,
            "experiment_id": "routing-test",
            "enabled": True,
            "mode": "candidate",
            "candidate_bps": 10000,
        }
        | changes
    )
    with env["admin"].begin() as connection:
        result = control.publish(
            connection,
            env["claims"],
            policy,
            expected_revision=revision - 1,
            reason="synthetic policy",
        )
    return result


def resolve(env, value, enabled=True, claims=None, repository=None):
    return asyncio.run(
        (repository or env["repository"]).resolve(
            claims or env["claims"],
            value,
            enabled=enabled,
        )
    )


def finish(env, value, decision, response):
    asyncio.run(env["repository"].finish(env["claims"], value, decision, response))


def native_response(cursor="native-cursor", context="native-context", expiry=None):
    payload = {
        "generation_id": str(uuid4()),
        "next_cursor": cursor,
        "context": {
            "token": context,
            "expires_at": (expiry or datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat(),
        },
        "items": [{"item_id": "item-a"}],
    }
    return AdapterResponse(status_code=200, body=json.dumps(payload).encode())


def test_unseeded_and_independent_sdk_switch_are_default_off(routed):
    first = resolve(routed, request())
    assert first.target == "incumbent" and not first.eligible and first.revision == 0
    publish(routed)
    for enabled, configured in ((False, True), (True, False)):
        routed["settings"].routing_enabled = configured
        decision = resolve(routed, request(), enabled=enabled)
        assert decision.target == "incumbent" and decision.arm == "excluded"


def test_eligible_attempt_registered_atomically_before_outcome(routed):
    publish(routed)
    value = request()
    decision = resolve(routed, value)
    reference = verify(
        decision.measurement_reference, "search", routed["claims"], routed["settings"]
    )
    assert reference.search_id == decision.request_id == value.request_id
    assert reference.variant == decision.arm == "treatment" and decision.target == "candidate"
    with authenticated_transaction(routed["runtime"], routed["claims"]) as (connection, _):
        row = (
            connection.execute(
                text("SELECT * FROM platform.measurement_search WHERE search_id=:search"),
                {"search": decision.request_id},
            )
            .mappings()
            .one()
        )
        assert row["response_status"] is None and row["request_digest"] == request_digest(
            value.search
        )


def test_same_paid_key_new_uuid_uses_canonical_decision_and_conflict_fails(routed):
    publish(routed)
    value = request()
    first = resolve(routed, value)
    retry = resolve(routed, value.model_copy(update={"request_id": uuid4()}), enabled=False)
    assert retry.request_id == first.request_id and retry.duplicate and retry.target == "candidate"
    reclassified = resolve(routed, value.model_copy(update={"eligible": False, "bot": True}))
    assert reclassified.request_id == first.request_id and reclassified.eligible
    for changed in (
        value.model_copy(update={"search": ContextualFirst(q="different")}),
        value.model_copy(update={"session_id": uuid4()}),
        value.model_copy(update={"idempotency_key": SecretStr("different-paid-key")}),
    ):
        with pytest.raises(AcceptanceError) as error:
            resolve(routed, changed)
        assert error.value.status == 409


def test_concurrent_paid_key_resolution_has_one_canonical_attempt(routed):
    publish(routed)
    value = request()
    with ThreadPoolExecutor(max_workers=4) as executor:
        decisions = list(
            executor.map(
                lambda _: resolve(routed, value.model_copy(update={"request_id": uuid4()})),
                range(4),
            )
        )
    assert len({item.request_id for item in decisions}) == 1
    assert sum(not item.duplicate for item in decisions) == 1


def test_retained_assignment_survives_allocation_revision_and_key_rotation(routed):
    publish(routed)
    first = request()
    initial = resolve(routed, first)
    publish(routed, 2, candidate_bps=0)
    rotated = store.PostgresRoutingRepository(
        routed["runtime"], routed["settings"], SecretStr("x" * 32)
    )
    second = resolve(routed, request(first.session_id), repository=rotated)
    assert (second.arm, second.target, second.bucket, second.expires_at) == (
        initial.arm,
        initial.target,
        initial.bucket,
        initial.expires_at,
    )
    rotated.secret = None
    assert resolve(routed, request(first.session_id), repository=rotated).target == "candidate"
    assert resolve(routed, request()).target == "incumbent"


def test_aa_arms_always_serve_incumbent(routed):
    publish(routed, mode="aa")
    assert resolve(routed, request()).arm == "treatment"
    assert resolve(routed, request()).target == "incumbent"
    publish(routed, 2, mode="aa", candidate_bps=0)
    assert resolve(routed, request()).arm == "control"


@pytest.mark.parametrize(
    "change", [{"bot": True}, {"eligible": False}, {"admitted": False}, {"admitted": None}]
)
def test_bot_eligibility_and_explicit_source_admission(routed, change):
    publish(routed)
    if "admitted" in change:
        with routed["admin"].begin() as connection:
            connection.execute(
                text("DELETE FROM platform.source_search_policy WHERE tenant_id=:tenant"),
                {"tenant": routed["claims"].tenant_id},
            )
            if change["admitted"] is not None:
                connection.execute(
                    text("""INSERT INTO platform.source_search_policy VALUES
                      (:tenant,'source',false,'not admitted',clock_timestamp())"""),
                    {"tenant": routed["claims"].tenant_id},
                )
        change = {}
    decision = resolve(routed, request(**change))
    assert not decision.eligible and decision.target == "incumbent"
    assert decision.measurement_reference is None


def test_measurement_variant_or_experiment_conflict_rolls_back_routing(routed):
    publish(routed)
    value = request()
    with authenticated_transaction(routed["runtime"], routed["claims"]) as (connection, _):
        measurement.register(
            connection,
            routed["claims"],
            search_id=uuid4(),
            session_id=value.session_id,
            pilot="routing-test",
            variant="control",
            request_digest="a" * 64,
            retention_days=7,
            reference_expires_at=datetime.now(timezone.utc) + timedelta(days=7),
        )
    with pytest.raises(AcceptanceError) as conflict:
        resolve(routed, value)
    assert conflict.value.error.code == "ROUTING_MEASUREMENT_ASSIGNMENT_CONFLICT"
    publish(routed, 2, experiment_id="different-pilot")
    with pytest.raises(AcceptanceError) as experiment:
        resolve(routed, request())
    assert experiment.value.error.code == "ROUTING_MEASUREMENT_POLICY_CONFLICT"
    with routed["admin"].connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.routing_request WHERE tenant_id=:tenant"),
                {"tenant": routed["claims"].tenant_id},
            ).scalar_one()
            == 0
        )


def test_rollback_excludes_new_firsts_but_retries_and_pages_stay_pinned(routed):
    publish(routed)
    value = request()
    first = resolve(routed, value)
    finish(routed, value, first, native_response())
    with routed["admin"].begin() as connection:
        control.rollback(
            connection, routed["claims"], expected_revision=1, reason="injected guardrail"
        )
    assert resolve(routed, request(value.session_id)).target == "incumbent"
    assert resolve(routed, value.model_copy(update={"request_id": uuid4()})).target == "candidate"
    page = request(
        value.session_id,
        search=ContextualCursor(cursor="native-cursor"),
        journey_id=first.journey_id,
    )
    continued = resolve(routed, page, enabled=False)
    assert continued.target == "candidate" and continued.reason == "continuation"
    assert (
        asyncio.run(
            routed["repository"].release_target(
                routed["claims"], first.journey_id, "native-context"
            )
        )
        == "candidate"
    )


def test_cursor_binding_rejects_foreign_journey_session_scope_and_token(routed):
    publish(routed)
    value = request()
    first = resolve(routed, value)
    finish(routed, value, first, native_response())
    for session, journey, cursor, claims in (
        (value.session_id, uuid4(), "native-cursor", None),
        (uuid4(), first.journey_id, "native-cursor", None),
        (value.session_id, first.journey_id, "forged", None),
        (value.session_id, first.journey_id, "native-cursor", routed["foreign"]),
        (
            value.session_id,
            first.journey_id,
            "native-cursor",
            verify_bearer("Bearer " + routed["other"], routed["settings"]),
        ),
    ):
        with pytest.raises(AcceptanceError) as error:
            resolve(
                routed,
                request(session, search=ContextualCursor(cursor=cursor), journey_id=journey),
                claims=claims,
            )
        assert error.value.status == 404


def test_native_cursor_deadline_is_never_extended_by_next_page(routed):
    publish(routed)
    value = request()
    first = resolve(routed, value)
    deadline = datetime.now(timezone.utc) + timedelta(seconds=40)
    finish(routed, value, first, native_response(expiry=deadline))
    page = request(
        value.session_id,
        search=ContextualCursor(cursor="native-cursor"),
        journey_id=first.journey_id,
    )
    next_decision = resolve(routed, page)
    assert next_decision.expires_at <= deadline
    finish(
        routed,
        page,
        next_decision,
        native_response(cursor="second-cursor", expiry=deadline + timedelta(hours=1)),
    )
    with routed["admin"].connect() as connection:
        deadlines = (
            connection.execute(
                text("""SELECT expires_at FROM platform.routing_token
          WHERE tenant_id=:tenant AND journey_id=:journey"""),
                {"tenant": routed["claims"].tenant_id, "journey": first.journey_id},
            )
            .scalars()
            .all()
        )
    assert all(expiry <= deadline for expiry in deadlines)


def test_first_receipt_is_immutable_and_failure_stays_in_denominator(routed):
    publish(routed)
    value = request()
    decision = resolve(routed, value)
    finish(routed, value, decision, AdapterResponse(status_code=503, body=b""))
    finish(routed, value, decision, native_response())
    with routed["admin"].begin() as connection:
        report = control.report(connection, routed["claims"])
        assert report["first_searches"][0]["failed"] == 1
        assert report["first_searches"][0]["first_searches"] == 1
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.routing_token WHERE tenant_id=:tenant"),
                {"tenant": routed["claims"].tenant_id},
            ).scalar_one()
            == 2
        )
    page = request(
        value.session_id,
        search=ContextualCursor(cursor="native-cursor"),
        journey_id=decision.journey_id,
    )
    assert resolve(routed, page).target == "candidate"


def test_success_receipt_preserves_result_metadata_without_queue(routed):
    publish(routed)
    value = request()
    decision = resolve(routed, value)
    finish(routed, value, decision, native_response())
    with routed["admin"].connect() as connection:
        result = connection.execute(
            text("""SELECT response_status,result_count,result_digest
          FROM platform.measurement_search WHERE tenant_id=:tenant AND search_id=:search"""),
            {"tenant": routed["claims"].tenant_id, "search": decision.request_id},
        ).one()
    assert result == (200, 1, request_digest({"items": [{"item_id": "item-a", "position": 1}]}))


@pytest.mark.parametrize(
    "setting,value",
    [
        ("measurement_enabled", False),
        ("measurement_pilot_id", "next-pilot"),
        ("measurement_signing_keys", None),
    ],
)
def test_observer_configuration_change_cannot_block_paid_retry(routed, setting, value):
    publish(routed)
    first = request()
    initial = resolve(routed, first)
    setattr(routed["settings"], setting, value)
    retry = resolve(routed, first.model_copy(update={"request_id": uuid4()}))
    assert (
        retry.duplicate and retry.target == initial.target and retry.measurement_reference is None
    )


def test_expired_reference_does_not_expire_valid_billing_retry(routed):
    publish(routed)
    value = request()
    first = resolve(routed, value)
    with routed["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.measurement_search
          SET registered_at=clock_timestamp()-interval '16 minutes'
          WHERE tenant_id=:tenant AND search_id=:search"""),
            {"tenant": routed["claims"].tenant_id, "search": first.request_id},
        )
    replay = resolve(routed, value)
    assert replay.target == "candidate" and replay.measurement_reference is None


def test_fixed_session_expiry_requires_new_uuid_and_cannot_renew_across_experiments(routed):
    publish(routed)
    value = request()
    resolve(routed, value)
    with routed["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.routing_assignment SET created_at=clock_timestamp()-interval '2 hours',
          expires_at=clock_timestamp()-interval '1 hour'
          WHERE tenant_id=:tenant AND session_id=:session"""),
            {"tenant": routed["claims"].tenant_id, "session": value.session_id},
        )
    publish(routed, 2, experiment_id="other-experiment")
    with pytest.raises(AcceptanceError) as error:
        resolve(routed, request(value.session_id))
    assert error.value.status == 410


def test_paid_retry_outlives_session_expiry_within_fixed_retention(routed):
    publish(routed)
    value = request()
    first = resolve(routed, value)
    with routed["admin"].begin() as connection:
        for table in ("routing_assignment", "routing_request"):
            connection.execute(
                text(f"""UPDATE platform.{table}
              SET created_at=statement_timestamp()-interval '2 hours',
                  expires_at=statement_timestamp()-interval '1 hour'
              WHERE tenant_id=:tenant AND session_id=:session"""),
                {"tenant": routed["claims"].tenant_id, "session": value.session_id},
            )
    retry = resolve(routed, value.model_copy(update={"request_id": uuid4()}), enabled=False)
    assert retry.duplicate and retry.request_id == first.request_id and retry.target == "candidate"
    with pytest.raises(AcceptanceError) as fresh:
        resolve(routed, request(value.session_id))
    assert fresh.value.status == 410
    with pytest.raises(AcceptanceError) as conflict:
        resolve(routed, value.model_copy(update={"search": ContextualFirst(q="changed")}))
    assert conflict.value.status == 409


def test_existing_measurement_privacy_delete_cleans_all_routing_and_blocks_resurrection(routed):
    publish(routed)
    value = request()
    first = resolve(routed, value)
    finish(routed, value, first, native_response())
    with authenticated_transaction(routed["runtime"], routed["claims"]) as (connection, _):
        measurement.delete_session(connection, routed["claims"], value.session_id)
        for table in ("routing_assignment", "routing_request", "routing_token"):
            assert (
                connection.execute(text(f"SELECT count(*) FROM platform.{table}")).scalar_one() == 0
            )
    finish(routed, value, first, native_response(cursor="after-deletion"))
    for changed in (
        value,
        request(value.session_id, bot=True),
        request(value.session_id, eligible=False),
    ):
        with pytest.raises(AcceptanceError) as error:
            resolve(routed, changed)
        assert error.value.status == 410


def test_policy_cas_and_append_only_audit_are_privileged(routed):
    publish(routed)
    with routed["admin"].begin() as connection:
        with pytest.raises(AcceptanceError) as error:
            control.publish(
                connection,
                routed["claims"],
                Policy(revision=1, experiment_id="routing-test"),
                expected_revision=0,
                reason="stale",
            )
        assert error.value.status == 409
    for table in ("routing_policy_revision", "routing_policy_audit", "routing_policy_current"):
        with pytest.raises(DBAPIError):
            with authenticated_transaction(routed["runtime"], routed["claims"]) as (connection, _):
                connection.execute(text(f"DELETE FROM platform.{table}"))
    with pytest.raises(DBAPIError):
        with routed["admin"].begin() as connection:
            connection.execute(
                text(
                    "UPDATE platform.routing_policy_audit SET reason='rewrite' WHERE tenant_id=:tenant"
                ),
                {"tenant": routed["claims"].tenant_id},
            )


def test_measurement_retention_does_not_remove_routing_denominator(routed):
    publish(routed)
    value = request()
    decision = resolve(routed, value)
    finish(routed, value, decision, AdapterResponse(status_code=503, body=b""))
    with routed["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.measurement_search
          SET registered_at=statement_timestamp()-interval '2 days',
              expires_at=statement_timestamp()-interval '1 day',
              reference_expires_at=statement_timestamp()-interval '1 day'
          WHERE tenant_id=:tenant"""),
            {"tenant": routed["claims"].tenant_id},
        )
    with authenticated_transaction(routed["runtime"], routed["claims"]) as (connection, _):
        assert measurement.purge(connection, routed["claims"])["measurement_search"] == 1
        assert (
            connection.execute(
                text("SELECT response_status FROM platform.routing_request")
            ).scalar_one()
            == 503
        )
        measurement.delete_session(connection, routed["claims"], value.session_id)
        assert (
            connection.execute(text("SELECT count(*) FROM platform.routing_request")).scalar_one()
            == 0
        )


def test_backend_mapping_change_requires_new_experiment(routed):
    publish(routed)
    with pytest.raises(AcceptanceError) as error:
        publish(routed, 2, mode="aa")
    assert error.value.error.code == "ROUTING_EXPERIMENT_MODE_CONFLICT"
    publish(routed, 2, experiment_id="temporary-experiment")
    with pytest.raises(AcceptanceError) as resurrected:
        publish(routed, 3, mode="aa")
    assert resurrected.value.error.code == "ROUTING_EXPERIMENT_MODE_CONFLICT"


def test_parallel_operator_cas_has_one_winner(routed):
    publish(routed)

    def change(_):
        try:
            return publish(routed, 2)["revision"]
        except AcceptanceError as error:
            return error.error.code

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(change, range(2)))
    assert results.count(2) == 1 and results.count("ROUTING_REVISION_CONFLICT") == 1


@pytest.mark.parametrize("fields", [{"reason": " " * 300 + "x"}, {"actor": " " * 300 + "x"}])
def test_oversized_audit_text_fails_before_persistence(routed, fields):
    policy = Policy(revision=1, experiment_id="routing-test")
    with routed["admin"].begin() as connection:
        with pytest.raises(ValueError):
            control.publish(
                connection,
                routed["claims"],
                policy,
                expected_revision=0,
                **({"reason": "synthetic"} | fields),
            )


def test_pinned_continuation_survives_unavailable_observer_signing_key(routed):
    publish(routed)
    value = request()
    decision = resolve(routed, value)
    finish(routed, value, decision, native_response())
    routed["settings"].measurement_active_key_id = "removed-key"
    page = request(
        value.session_id,
        search=ContextualCursor(cursor="native-cursor"),
        journey_id=decision.journey_id,
    )
    continued = resolve(routed, page)
    assert continued.target == "candidate" and continued.measurement_reference is None


def test_revoked_source_cannot_replay_or_release(routed):
    publish(routed)
    value = request()
    decision = resolve(routed, value)
    finish(routed, value, decision, native_response())
    with routed["admin"].begin() as connection:
        connection.execute(
            text("UPDATE platform.source_registration SET active=false WHERE tenant_id=:tenant"),
            {"tenant": routed["claims"].tenant_id},
        )
    with pytest.raises(AcceptanceError) as replay:
        resolve(routed, value)
    assert replay.value.status == 401
    with pytest.raises(AcceptanceError) as release:
        asyncio.run(
            routed["repository"].release_target(
                routed["claims"], decision.journey_id, "native-context"
            )
        )
    assert release.value.status == 401


def test_forced_rls_hides_other_source_and_worker_has_no_grants(routed):
    publish(routed)
    first = resolve(routed, request())
    with authenticated_transaction(routed["runtime"], routed["foreign"]) as (connection, _):
        assert (
            connection.execute(text("SELECT count(*) FROM platform.routing_request")).scalar_one()
            == 0
        )
    with routed["admin"].begin() as connection:
        for table in (
            "routing_policy_revision",
            "routing_policy_audit",
            "routing_policy_current",
            "routing_assignment",
            "routing_request",
            "routing_token",
        ):
            flags = connection.execute(
                text("""SELECT relrowsecurity,relforcerowsecurity FROM pg_class
              WHERE oid=CAST(:name AS regclass)"""),
                {"name": "platform." + table},
            ).one()
            assert flags == (True, True)
            assert not connection.execute(
                text("SELECT has_table_privilege('search_worker',:name,'SELECT')"),
                {"name": "platform." + table},
            ).scalar_one()
        assert (
            connection.execute(
                text("SELECT request_id FROM platform.routing_request WHERE tenant_id=:tenant"),
                {"tenant": routed["claims"].tenant_id},
            ).scalar_one()
            == first.request_id
        )


def test_capacity_is_per_source_and_purge_physically_removes_expired_history(routed, monkeypatch):
    publish(routed)
    value = request()
    resolve(routed, value)
    monkeypatch.setattr(store, "MAX_SOURCE_ROWS", 1)
    with pytest.raises(AcceptanceError) as error:
        resolve(routed, request())
    assert error.value.status == 429
    monkeypatch.setattr(store, "MAX_SOURCE_ROWS", 100000)
    with routed["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.routing_assignment SET created_at=statement_timestamp()-interval '8 days',
          expires_at=statement_timestamp()-interval '7 days',retain_until=statement_timestamp()-interval '1 day'
          WHERE tenant_id=:tenant"""),
            {"tenant": routed["claims"].tenant_id},
        )
        result = control.purge(connection, routed["claims"], 1000)
        assert result["routing_assignment"] == 1
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.routing_request WHERE tenant_id=:tenant"),
                {"tenant": routed["claims"].tenant_id},
            ).scalar_one()
            == 0
        )
