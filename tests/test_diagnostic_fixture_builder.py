"""Guard the diagnostic fixture's ownership, real API payloads and content gate."""

import importlib.util
import json
import time
from argparse import Namespace
from pathlib import Path
from uuid import uuid4

import httpx
import jwt
import pytest

from search_platform.configuration.settings import Settings
from search_platform.contracts.acceptance import ItemCreate
from search_platform.contracts.catalog import CatalogMutation
from search_platform.contracts.lexical_registry import LexicalRegistryCandidate
from search_platform.contracts.publication import PublicationRequest

spec = importlib.util.spec_from_file_location(
    "diagnostic_fixture_builder",
    Path(__file__).resolve().parents[1] / "scripts/build_experiment_fixture.py",
)
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


def options(tmp_path, **changes):
    return Namespace(
        **{
            "run_id": "fixture-test",
            "owned_database": "diag_fixture_test",
            "setup_url": "http://setup:8000",
            "output": tmp_path / "evidence" / "fixture.json",
            "private": tmp_path / "private" / "credentials.json",
            "products": 3,
            "offers": 8,
            "tenants_per_cohort": 1,
            "deadline_seconds": 60,
            **changes,
        }
    )


def test_public_credentials_paths_and_original_files_are_protected(tmp_path):
    args = options(tmp_path)
    builder.validate_options(args)
    with pytest.raises(ValueError, match="outside"):
        builder.validate_options(options(tmp_path, private=args.output.parent / "secrets.json"))
    with pytest.raises(ValueError, match="disposable"):
        builder.validate_options(options(tmp_path, owned_database="shared_production"))
    with pytest.raises(ValueError, match="origin"):
        builder.validate_options(options(tmp_path, setup_url="https://user:password@example.test"))
    builder.write_json(args.output, {"retained": True}, private=False, initial=True)
    with pytest.raises(ValueError, match="overwritten"):
        builder.validate_options(args)
    assert json.loads(args.output.read_text()) == {"retained": True}


def test_credentials_are_private_from_creation_and_parent_is_not_chmodded(tmp_path):
    path = tmp_path / "dedicated" / "credentials.json"
    builder.write_json(path, {"access_token": "private-test-token"}, private=True, initial=True)
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700
    builder.write_json(path, {"refresh_token": "replacement"}, private=True)
    assert path.stat().st_mode & 0o777 == 0o600
    shared = tmp_path / "shared"
    shared.mkdir(mode=0o755)
    with pytest.raises(ValueError, match="dedicated"):
        builder.write_json(shared / "secrets.json", {}, private=True, initial=True)
    assert shared.stat().st_mode & 0o777 == 0o755


def test_tiny_fixture_has_real_continuations_and_same_shape_across_cohorts():
    products = builder.fixture_products("fixture-test", 3)
    assert products == builder.fixture_products("fixture-test", 3)
    shared = [p for p in products if "MODEL-FIXTURE-TEST-SHARED" in p["identifiers"]]
    assert len(shared) == 2 and len({p["brand"] for p in shared}) == 2
    candidate = LexicalRegistryCandidate.model_validate(
        {
            "schema_version": "1.0",
            "registry_id": "fixture-test",
            "revision": 1,
            "surface": "catalog",
            "fields": builder.registry_fields(),
            "replicas": 0,
        }
    )
    assert next(f for f in candidate.fields if f.name == "sku").path == "identifiers"


class SubmissionApi:
    def __init__(self):
        self.calls = []
        self.incarnations = {}

    def request(self, method, path, payload, credential):
        assert method == "POST"
        self.calls.append((path, payload))
        if path == "/v1/catalog/mutations":
            CatalogMutation.model_validate(payload)
            incarnation = self.incarnations.setdefault(payload["entity_id"], str(uuid4()))
            return {"incarnation": incarnation, "head_revision": 1}
        if path == "/v1/canonical/mutations":
            ItemCreate.model_validate(payload)
            return {"entity": {"id": payload["entity"]["id"], "incarnation": str(uuid4())}}
        assert path == "/v1/publications"
        PublicationRequest.model_validate(payload)
        return {}


def test_products_and_all_offers_submit_typed_canonical_http_mutations():
    api = SubmissionApi()
    builder.ingest(
        api,
        {"source_id": "primary"},
        "fixture-test",
        builder.fixture_products("fixture-test", 3),
        8,
    )
    assert len([p for path, p in api.calls if path == "/v1/canonical/mutations"]) == 3
    offers = [
        p
        for path, p in api.calls
        if path == "/v1/catalog/mutations" and p["entity_type"] == "offer"
    ]
    assert len([p for p in offers if p["operation"] == "create"]) == 24
    assert len([p for p in offers if p["operation"] == "set_visibility"]) == 24
    assert api.calls[-1][0] == "/v1/publications"


def test_prepared_references_preserve_catalog_evidence_without_recreating_brands():
    api = SubmissionApi()
    products = builder.fixture_products("fixture-test", 3)
    brands = {p["brand"]: {"id": p["brand"], "incarnation": str(uuid4())} for p in products}
    category = {"id": "source-category", "incarnation": str(uuid4())}
    attributes = [{"key": "source_category", "kind": "text", "text": "کفش"}]
    catalogs = {
        p["item_id"]: {"categories": [category], "attributes": attributes} for p in products
    }
    builder.ingest(
        api, {"source_id": "primary"}, "fixture-test", products, 0, catalogs=catalogs, brands=brands
    )
    assert not any(path == "/v1/catalog/mutations" for path, _ in api.calls)
    for path, payload in api.calls:
        if path == "/v1/canonical/mutations":
            catalog = payload["payload"]["catalog"]
            assert catalog["categories"] == [category]
            assert catalog["attributes"] == attributes
            assert catalog["brand"] in brands.values()


class DatabaseResult:
    def __init__(self, value):
        self.value = value

    def scalar_one(self):
        return self.value


class DatabaseConnection:
    def __init__(self, name, tenant_count=0):
        self.name, self.tenant_count = name, tenant_count

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def execute(self, sql):
        statement = str(sql)
        if "current_database" in statement:
            return DatabaseResult(self.name)
        if "version_num" in statement:
            return DatabaseResult(builder.SCHEMA_REVISION)
        assert "count(*) FROM platform.tenant" in statement
        return DatabaseResult(self.tenant_count)


class Database:
    def __init__(self, name, tenants=0):
        self.name, self.tenants = name, tenants

    def connect(self):
        return DatabaseConnection(self.name, self.tenants)


def test_fixture_refuses_nonempty_or_mismatched_database():
    builder.verify_owned_database(Database("diag_fixture"), "diag_fixture")
    with pytest.raises(ValueError, match="identity"):
        builder.verify_owned_database(Database("shared"), "diag_fixture")
    with pytest.raises(ValueError, match="fresh empty"):
        builder.verify_owned_database(Database("diag_fixture", 1), "diag_fixture")


def test_matching_counts_do_not_hide_wrong_canonical_or_engine_content(monkeypatch):
    products = builder.fixture_products("fixture-test", 3)
    rows = [
        {
            "item_id": product["item_id"],
            "metadata": {
                "title": product["title"],
                "catalog": {"identifiers": product["identifiers"]},
            },
            "lifecycle": "active",
        }
        for product in products
    ]

    class Result(DatabaseResult):
        def mappings(self):
            return self

        def all(self):
            return self.value

    class Connection(DatabaseConnection):
        def execute(self, sql, params):
            if "SELECT item_id,metadata,lifecycle" in str(sql):
                return Result(rows)
            if "catalog_offer " in str(sql):
                return Result(24)
            return Result(0)

    class Engine:
        def connect(self):
            return Connection("diag_fixture")

    credential = {"tenant_id": "owner", "generation_id": str(uuid4())}
    rows[0]["metadata"]["title"] = "wrong title, same counts"
    with pytest.raises(ValueError, match="Canonical product content"):
        builder.verify_fixture(Engine(), object(), credential, products, 8)
    rows[0]["metadata"]["title"] = products[0]["title"]

    # Canonical and cardinality pass; the complete fresh-content oracle still
    # rejects a mismatch in indexed content. Its actual engine probe is already
    # exercised separately in qualification/kafka/convergence_probe.py.
    class Loader:
        def create_module(self, spec):
            return None

        def exec_module(self, module):
            module.audit = lambda *args: {"converged": False}

    from importlib.machinery import ModuleSpec

    monkeypatch.setattr(
        builder.importlib.util,
        "spec_from_file_location",
        lambda *args: ModuleSpec("diagnostic_convergence", Loader()),
    )
    with pytest.raises(ValueError, match="Full canonical/materialization/index content"):
        builder.verify_fixture(Engine(), object(), credential, products, 8)


def test_customer_refresh_uses_supported_rotation_and_checks_owner():
    settings = Settings(database_url="postgresql://unused/test", auth_signing_key="x" * 32)
    calls = []

    def handler(request):
        calls.append(request)
        assert request.url.path == "/v1/auth/refresh"
        assert json.loads(request.content) == {"refresh_token": "old-refresh"}
        return httpx.Response(
            200,
            json={
                "access_token": "new-token",
                "refresh_token": "new-refresh",
                "account": {"tenant_id": "owner"},
            },
        )

    credential = {
        "credential_kind": "customer",
        "tenant_id": "owner",
        "refresh_token": "old-refresh",
    }
    with httpx.Client(base_url="http://setup", transport=httpx.MockTransport(handler)) as client:
        builder.Api(client, settings, time.monotonic() + 10).refresh(credential)
    assert (
        credential["access_token"] == "new-token" and credential["refresh_token"] == "new-refresh"
    )
    assert len(calls) == 1


def test_operator_refresh_keeps_current_authority_and_fifteen_minute_lifetime():
    settings = Settings(database_url="postgresql://unused/test", auth_signing_key="x" * 32)
    credential = {
        "credential_kind": "operator",
        "tenant_id": "owned",
        "source_id": "source",
        "principal_id": "principal",
        "credential_version": 2,
    }
    with httpx.Client(
        base_url="http://setup",
        transport=httpx.MockTransport(
            lambda request: pytest.fail("Operator must use trusted local issuer")
        ),
    ) as client:
        builder.Api(client, settings, time.monotonic() + 10).refresh(credential)
    claims = jwt.decode(
        credential["access_token"],
        settings.auth_signing_key.get_secret_value(),
        algorithms=["HS256"],
        audience=settings.auth_audience,
        issuer=settings.auth_issuer,
    )
    assert claims["exp"] - claims["iat"] == 900
    assert (
        claims["tenant_id"],
        claims["source_id"],
        claims["sub"],
        claims["credential_version"],
    ) == ("owned", "source", "principal", 2)
