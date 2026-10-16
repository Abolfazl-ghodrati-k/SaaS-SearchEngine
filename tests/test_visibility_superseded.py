"""Obsolete visibility retries need a newer search proof and a current lease."""

from uuid import uuid4

from test_acceptance import body, post
from test_acceptance import setup as setup
from test_indexing import indexing as indexing
from test_indexing import take
from test_projection import claim as projection_claim
from test_projection import finish
from test_projection import projection as projection
from test_visibility import due_now, index_without_refresh, rows, visibility_claim

from search_platform.indexing.document import index_name
from search_platform.indexing.store import process as process_index
from search_platform.indexing.visibility import _cancel_superseded, process


def test_obsolete_retry_is_cancelled_only_after_newer_search_proof(indexing, monkeypatch):
    f = indexing
    generation, accepted = index_without_refresh(f)
    old = visibility_claim(f)
    assert not process(f["worker"], f["adapter"], old)
    updated = post(
        f,
        body(
            event_id="newer-visible",
            operation="replace",
            incarnation=accepted["entity"]["incarnation"],
            ordering={
                "mode": "platform_cas",
                "expected_head_revision": accepted["result"]["head_revision"],
                "expected_domain_revision": 1,
            },
            payload={"title": "Newer title"},
        ),
    )
    assert updated.status_code == 202, updated.text
    while work := projection_claim(f):
        finish(f, work)
    assert process_index(f["worker"], f["adapter"], take(f))
    # An acknowledged newer write has not yet proved search visibility.
    assert not _cancel_superseded(f["worker"], old)
    f["adapter"].refresh(index_name(generation))
    newer = visibility_claim(f)
    assert newer["projection_revision"] > old["projection_revision"]
    assert process(f["worker"], f["adapter"], newer)
    progress = dict(rows(f, "visibility_progress")[0])
    due_now(f)
    old = visibility_claim(f)
    assert not _cancel_superseded(f["worker"], {**old, "lease_token": uuid4()})

    def forbidden():
        raise AssertionError("A newer durable search proof should avoid engine polling")

    monkeypatch.setattr(f["adapter"], "ready", forbidden)
    assert process(f["worker"], f["adapter"], old)
    states = {r["projection_revision"]: r for r in rows(f, "visibility_work")}
    assert states[old["projection_revision"]]["state"] == "cancelled"
    assert states[old["projection_revision"]]["last_error_code"] == "SUPERSEDED_VISIBILITY_PROOF"
    assert states[newer["projection_revision"]]["state"] == "completed"
    assert dict(rows(f, "visibility_progress")[0]) == progress
