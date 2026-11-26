"""Verify customer rollout policy publication and index validation."""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from search_platform.indexing import automatic, document, validation


@pytest.mark.parametrize("customer_rollout", [False, True])
def test_compilation_preserves_customer_facet_schema_and_defaults_bootstrap(
    monkeypatch, customer_rollout
):
    connection = Mock()
    connection.execute.return_value.scalar_one_or_none.return_value = None

    @contextmanager
    def transaction(*args):
        yield connection, None

    digest = "sha256:" + "a" * 64
    publish = Mock()
    monkeypatch.setattr(automatic, "authenticated_transaction", transaction)
    monkeypatch.setattr(automatic.rebuild, "_require_controller", Mock())
    monkeypatch.setattr(
        automatic.lexical_registry_compilation_store,
        "create",
        Mock(return_value=SimpleNamespace(compiled_semantic_digest=digest)),
    )
    monkeypatch.setattr(automatic.contextual_facets_store, "publish", publish)
    work = {
        "phase": "compilation",
        "setup_id": uuid4(),
        "registry_id": "products",
        "registry_revision": 1,
    }
    aliases = [{"id": "headphones", "source": "headphones", "alternatives": ["headset"]}]
    if customer_rollout:
        work["facet_policy"] = {"schema_version": "1.1", "query_aliases": aliases}

    automatic.advance(None, SimpleNamespace(tenant_id="owner", source_id="catalog"), work)

    candidate = publish.call_args.args[2].candidate
    assert candidate.schema_version == ("1.1" if customer_rollout else "1.0")
    assert [rule.model_dump() for rule in candidate.query_aliases] == (
        aliases if customer_rollout else []
    )
    assert candidate.compiled_semantic_digest == digest
    assert work["phase"] == "planning"


@pytest.mark.parametrize("unexpected", [False, True])
def test_empty_customer_index_validation_preserves_isolation(monkeypatch, unexpected):
    @contextmanager
    def transaction(*args):
        yield None

    monkeypatch.setattr(validation, "worker_transaction", transaction)
    monkeypatch.setattr(document, "generation_catalog_schema", lambda *a: "catalog-v2")
    monkeypatch.setattr(validation, "_release", lambda *a, **kw: kw["phase"])
    monkeypatch.setattr(validation, "_close", lambda c, w, status, code, **kw: code)
    monkeypatch.setattr(validation, "_record", lambda *a, **kw: None)

    class Adapter:
        def validation_counts(self, generation):
            return {
                "total": 1 if unexpected else 0,
                "lifecycles": {},
                "schemas": {},
                "tenants": {"foreign": 1} if unexpected else {},
                "searchable": 0,
            }

    job = {
        "tenant_id": "owner",
        "generation_id": uuid4(),
        "expected_documents": 0,
        "expected_active": 0,
        "expected_unpublished": 0,
        "expected_tombstoned": 0,
    }
    result = validation._process_aggregate(None, Adapter(), {"tenant_id": "owner"}, job)
    assert result == ("TENANT_LEAKAGE" if unexpected else "query_checks")
