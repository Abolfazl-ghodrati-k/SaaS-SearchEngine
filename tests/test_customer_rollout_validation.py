"""Empty customer indexes are valid; unexpected or foreign documents still fail closed."""

from contextlib import contextmanager
from uuid import uuid4

import pytest

from search_platform.indexing import document, validation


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
