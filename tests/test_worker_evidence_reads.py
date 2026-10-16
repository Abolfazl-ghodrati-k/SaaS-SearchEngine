"""Bundled visibility evidence remains immutable, hash-bound and tenant-scoped."""

import pytest
from sqlalchemy.exc import NoResultFound
from test_acceptance import body, post
from test_acceptance import setup as setup
from test_indexing import indexing as indexing
from test_mutation_lifecycle import canonical
from test_projection import claim, finish
from test_projection import projection as projection
from test_visibility import index_without_refresh, visibility_claim

from search_platform.indexing.visibility import expected_document
from search_platform.infrastructure.performance import measuring


def test_bundled_visibility_reads_keep_immutable_work_and_forced_rls(indexing):
    f = indexing
    index_without_refresh(f)
    work = visibility_claim(f)
    with measuring(True) as phases:
        original = expected_document(f["worker"], work)
    # One tenant-context statement and one bounded evidence read.
    assert phases["sql_count"] == 2
    state = canonical(f)
    updated = post(
        f,
        body(
            event_id="visibility-newer-title",
            operation="replace",
            incarnation=str(state["incarnation"]),
            ordering={
                "mode": "platform_cas",
                "expected_head_revision": state["head_revision"],
                "expected_domain_revision": state["domain_revision"],
            },
            payload={"title": "New canonical title"},
        ),
    )
    assert updated.status_code == 202, updated.text
    while pending := claim(f):
        finish(f, pending)
    assert expected_document(f["worker"], work) == original
    with pytest.raises(NoResultFound):
        expected_document(f["worker"], {**work, "tenant_id": f["tenants"][1]})
