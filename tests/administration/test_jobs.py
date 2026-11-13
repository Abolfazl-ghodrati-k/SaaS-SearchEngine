from datetime import datetime, timezone
from uuid import uuid4


def test_job_monitor_links_real_projection_to_its_customer(admin_env):
    e = admin_env
    c = e["client"]
    h = e["headers"]
    email = f"jobs-{uuid4()}@example.test"
    created = c.post(
        "/v1/admin/users",
        headers=h,
        json=dict(email=email, display_name="Job owner", password="Customer password 123!"),
    )
    assert created.status_code == 201, created.text
    user = created.json()
    tenant = user["tenant_id"]
    login = c.post(
        "/v1/auth/login", json=dict(email=email, password="Customer password 123!")
    ).json()
    customer = {"Authorization": "Bearer " + login["access_token"]}
    scope = c.get("/v1/canonical/owned-item-scope", headers=customer).json()
    mutation = dict(
        schema_version="1.0",
        source_id="primary",
        event_id=str(uuid4()),
        entity=dict(type="item", id="qa-monitor-item"),
        domain="metadata",
        operation="create",
        authority_generation=scope["authority_generation"],
        scope_epoch=scope["scope_epoch"],
        ordering=dict(mode="platform_cas", expected_head_revision=0, expected_domain_revision=0),
        payload=dict(title="Job monitor QA"),
        observed_at=datetime.now(timezone.utc).isoformat(),
    )
    result = c.post("/v1/canonical/mutations", headers=customer, json=mutation)
    assert result.status_code == 202, result.text
    jobs = c.get(
        "/v1/admin/jobs",
        headers=h,
        params=dict(tenant_id=tenant, kind="projection", status="pending"),
    ).json()
    assert jobs["total"] == 1
    assert jobs["items"][0]["email"] == email
    assert jobs["items"][0]["item_id"] == "qa-monitor-item"
    assert c.get("/v1/admin/jobs", headers=customer).status_code == 401
    assert (
        c.get("/v1/admin/jobs", headers=h, params=dict(tenant_id=tenant, kind="visibility")).json()[
            "total"
        ]
        == 0
    )
