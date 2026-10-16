"""Durable end-to-end regression gate against the owned running pilot stack."""

from common import API, load_state, ranks


def first_page(api, query):
    value = api.search(query)
    if value["next_cursor"]:
        api.post("/v1/search/cursors/release", {"cursor": value["next_cursor"]}, statuses=(204,))
    return value


def test_three_independent_serving_profiles_and_persian_normalization():
    state = load_state()
    assert state["journey_complete"] and state["correctness_complete"]
    for customer in state["customers"]:
        api = API(customer)
        latin = first_page(api, {"q": "گوشی سامسونگ A55"})
        arabic = first_page(api, {"q": "گوشي سامسونگ A55"})
        assert ranks(latin) == ranks(arabic)
        assert "PRD-0001" in ranks(latin)
        for left, right in [("۱۲", "12"), ("گوشی  سامسونگ", "گوشی سامسونگ")]:
            normalized_left = first_page(api, {"q": left})
            assert normalized_left["items"]
            assert ranks(normalized_left) == ranks(first_page(api, {"q": right}))
        if customer["slug"] == "pars":
            left = first_page(api, {"q": "هدفون بی‌سیم"})
            assert left["items"]
            assert ranks(left) == ranks(first_page(api, {"q": "هدفون بی سیم"}))
        if customer["slug"] == "aria":
            left = first_page(api, {"q": "کفش پیاده‌روی"})
            assert left["items"]
            assert ranks(left) == ranks(first_page(api, {"q": "كفش پیاده روی"}))
        value = first_page(api, {"q": "آزمونرتبه", "size": 20})
        version = str(customer.get("serving_version", 2))
        assert ranks(value) == ranks(customer["generations"][version]["ranking"])
        assert (
            value["generation_id"]
            == customer["generations"][version]["construction"]["generation_id"]
        )
        api.client.close()


def test_colliding_identifiers_keep_distinct_canonical_ownership():
    customers = load_state()["customers"]
    incarnations = []
    for customer in customers:
        api = API(customer)
        value = api.get("/v1/canonical/entities/item/PRD-0001")
        assert value["tenant_id"] == customer["tenant"] and value["source_id"] == customer["source"]
        assert value["domains"][0]["payload"]["title"] == "گوشی سامسونگ A55"
        incarnations.append(value["entity"]["incarnation"])
        api.client.close()
    assert len(set(incarnations)) == 3


def test_canonical_mutations_and_deleted_item_visibility():
    for customer in load_state()["customers"]:
        api = API(customer)
        deleted = api.get("/v1/canonical/entities/item/PRD-0008")
        assert deleted["lifecycle"] == "tombstoned"
        value = first_page(api, {"q": "PRD-0008"})
        assert not value["items"]
        assert (
            api.get("/v1/canonical/entities/item/PRD-0007")["domains"][0]["payload"]["title"]
            == "ویرایش " + customer["slug"]
        )
        assert ranks(first_page(api, {"q": "افزوده"})) == ["PRD-NEW"]
        api.client.close()


def test_explicit_cursor_release_denies_foreign_ownership():
    customer, foreign, _ = load_state()["customers"]
    api, other = API(customer), API(foreign)
    query = {"q": "آزمونرتبه", "size": 1}
    cursor = api.search(query)["next_cursor"]
    assert cursor
    denied = other.post("/v1/search/cursors/release", {"cursor": cursor}, statuses=(404,))
    assert denied["error"]["code"] == "SEARCH_CURSOR_NOT_FOUND"
    assert api.search({**query, "cursor": cursor})["items"]
    api.post("/v1/search/cursors/release", {"cursor": cursor}, statuses=(204,))
    api.post("/v1/search", {**query, "cursor": cursor}, statuses=(400,))
    api.post("/v1/search/cursors/release", {"cursor": cursor}, statuses=(404,))
    api.client.close()
    other.client.close()
