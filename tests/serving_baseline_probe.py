"""Live legacy serving evidence qualification through real generation activation."""

import os
import sys
from uuid import uuid4

import httpx
from generation_activation_restart_probe import _validated
from generation_validation_restart_probe import _create, _project
from lexical_registry_compilation_restart_probe import publication
from sqlalchemy import create_engine, text

from search_platform.configuration.serving_baseline import semantic_digest
from search_platform.configuration.settings import Settings
from search_platform.indexing.activation import activate
from search_platform.infrastructure.local_provision import issue_token, provision
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.tenancy.authentication import verify_bearer

BASE = "/v1/serving-baselines"
ANALYSES = "/v1/lexical-registries/catalog-default/activation-intents/activation-1/serving-compatibility-analyses"


def main() -> None:
    mode, tenant, *arguments = sys.argv[1:]
    settings = Settings()
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    runtime = create_engine(os.environ["DATABASE_URL"])
    worker = create_engine(os.environ["TEST_WORKER_URL"])
    adapter = OpenSearch(settings)
    try:
        if mode == "prepare":
            principal, version = provision(admin, tenant, "source")
        else:
            with admin.connect() as connection:
                principal, version = connection.execute(
                    text("""SELECT principal_id,credential_version
                  FROM platform.source_registration WHERE tenant_id=:tenant AND source_id='source'"""),
                    {"tenant": tenant},
                ).one()
        token = issue_token(settings, tenant, "source", principal, version)
        claims = verify_bearer("Bearer " + token, settings)
        headers = {"Authorization": "Bearer " + token}
        with httpx.Client(base_url="http://api:8000", timeout=30, headers=headers) as client:
            if mode == "prepare":
                # Fixture setup uses the existing real rebuild/catch-up/validation/
                # activation workflow. Evidence operations below never execute it.
                _create(token, "serving-baseline-probe")
                published_item = client.post(
                    "/v1/publications",
                    json={
                        "schema_version": "1.0",
                        "publication_id": "probe-items",
                        "authority_generation": 1,
                        "scope_epoch": 1,
                        "scope": {"scope_id": "items", "item_ids": ["serving-baseline-probe"]},
                    },
                )
                assert published_item.status_code == 202, published_item.text
                _project(worker, tenant)
                identifier = _validated(admin, runtime, worker, adapter, claims, tenant)
                activate(runtime, claims, identifier, uuid4())
                result = client.post(
                    "/v1/lexical-registries/catalog-default/revisions", json=publication()
                )
                assert result.status_code == 201, result.text
                result = client.post(
                    "/v1/lexical-registries/catalog-default/activation-intents",
                    json={"activation_id": "activation-1", "registry_revision": 1},
                )
                assert result.status_code == 201, result.text
                result = client.post(
                    "/v1/lexical-registries/catalog-default/revisions/1/compilations",
                    json={"compilation_id": "compilation-1"},
                )
                assert result.status_code == 201, result.text
                print("real fixed-runtime serving fixture prepared")
                return
            with admin.connect() as connection:
                generation = (
                    connection.execute(
                        text("""SELECT generation_id,version,epoch,activated_at
                  FROM platform.search_generation WHERE tenant_id=:tenant AND state='active'"""),
                        {"tenant": tenant},
                    )
                    .mappings()
                    .one()
                )
            body = {
                "baseline_id": "baseline-1",
                "generation_id": str(generation["generation_id"]),
                "generation_version": generation["version"],
                "generation_epoch": generation["epoch"],
            }
            analysis_body = {
                "analysis_id": "analysis-1",
                "baseline_id": "baseline-1",
                "compilation_id": "compilation-1",
            }
            if mode in ("before", "offline"):
                result = client.post(BASE, json=body)
                assert result.status_code == 201, result.text
                result = client.post(ANALYSES, json=analysis_body)
                assert result.status_code == 201, result.text
            baseline = client.get(BASE + "/baseline-1")
            analysis = client.get(ANALYSES + "/analysis-1")
            assert baseline.status_code == analysis.status_code == 200
            evidence = baseline.json()
            decision = analysis.json()
            assert evidence["generation_id"] == body["generation_id"]
            assert evidence["generation_version"] == body["generation_version"]
            assert evidence["generation_epoch"] == body["generation_epoch"]
            assert evidence["provenance"]["kind"] == "legacy_fixed_runtime"
            assert (
                evidence["provenance"]["runtime_contract"]["runtime_contract_version"]
                == "fixed_catalog_runtime/1.0"
            )
            assert "registry_id" not in evidence["provenance"]
            assert evidence["baseline_semantic_digest"] == semantic_digest(
                evidence["provenance"]["runtime_contract"]
            )
            assert decision["baseline_id"] == evidence["baseline_id"]
            assert decision["baseline_semantic_digest"] == evidence["baseline_semantic_digest"]
            assert (
                decision["classification"] == "rebuild_required" and decision["planning_eligible"]
            )
            for path, request_body, original in (
                (BASE, body, evidence),
                (ANALYSES, analysis_body, decision),
            ):
                retry = client.post(path, json=request_body)
                assert retry.status_code == 200 and retry.json() == {**original, "duplicate": True}
            digest = semantic_digest({"baseline": evidence, "analysis": decision})
            if mode == "after":
                assert arguments == [digest], "public evidence changed across restart"
                print("PostgreSQL/API restart preserved exact public evidence and idempotency")
            elif mode == "offline":
                print(
                    "baseline capture, recovery and serving compatibility passed with OpenSearch stopped"
                )
            elif mode != "before":
                raise AssertionError(mode)
            print("EVIDENCE_DIGEST=" + digest)
    finally:
        adapter.close()
        worker.dispose()
        runtime.dispose()
        admin.dispose()


if __name__ == "__main__":
    main()
