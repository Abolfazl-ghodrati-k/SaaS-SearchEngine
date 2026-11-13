"""Pinned taxonomy identity across pages, metadata changes and immutable replay."""

import os
from copy import deepcopy

import pytest
from test_acceptance import setup as setup
from test_contextual_facet_journeys import call
from test_contextual_facet_journeys import contextual_fixture as contextual_fixture
from test_indexing import indexing as indexing
from test_projection import projection as projection

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real dependencies required"
)


@pytest.mark.parametrize("taxonomy_revision", [None, "original-taxonomy"])
def test_pinned_policy_identity_and_replays(contextual_fixture, taxonomy_revision):
    f = contextual_fixture
    candidate = deepcopy(f["contextual_candidate"])
    candidate["revision"] = 2
    if taxonomy_revision is not None:
        candidate["taxonomy"] = {
            "id": "catalog",
            "revision": taxonomy_revision,
            "nodes": [{"id": "root", "parent": None, "priority": 1}],
        }
    response = call(
        f,
        "/v1/contextual-facet-policies/revisions",
        {
            "publication_id": "pinned",
            "expected_head_revision": 1,
            "candidate": candidate,
        },
    )
    assert response.status_code == 201, response.text
    first = call(f, "/v2/search", {"q": "shared", "size": 1, "explore_facets": True})
    assert first.status_code == 200, first.text
    original = first.json()
    assert original["policy"]["taxonomy_revision"] == taxonomy_revision
    candidate["revision"] = 3
    candidate["taxonomy"] = {
        "id": "catalog",
        "revision": "new-head",
        "nodes": [{"id": "root", "parent": None, "priority": 1}],
    }
    response = call(
        f,
        "/v1/contextual-facet-policies/revisions",
        {
            "publication_id": "new-head",
            "expected_head_revision": 2,
            "candidate": candidate,
        },
    )
    assert response.status_code == 201, response.text
    for path, cursor in [
        ("/v2/search", original["next_cursor"]),
        ("/v2/search/facets/more", original["facets"][0]["more_cursor"]),
    ]:
        one = call(f, path, {"cursor": cursor})
        assert one.status_code == 200, one.text
        assert one.json()["policy"] == original["policy"]
        replay = call(f, path, {"cursor": cursor})
        assert replay.content == one.content
    assert (
        call(
            f, "/v2/search/contexts/release", {"context": original["context"]["token"]}
        ).status_code
        == 204
    )
