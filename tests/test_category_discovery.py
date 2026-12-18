"""Step 3. Title evidence and roles for product, ingredient and topic terms."""

import json
import os
from uuid import uuid4

import pytest
from test_category_lexical_resolver import infer, named_catalog
from test_category_profiles import build, product, reload_changed
from test_category_ranking import generation, select
from test_category_resolver import claims, snapshot
from test_persian_normalization import _artifact

from search_platform.category_intelligence.lexical_resolver import (
    LexicalResolverPolicy,
    PersianCategoryResolver,
)
from search_platform.category_intelligence.profile_store import (
    load_profile_bundle,
    write_profile_bundle,
)
from search_platform.category_intelligence.profiles import (
    ProfileArtifactError,
    ProfileAttribute,
    ProfileBuildError,
    ProfileBuildLimits,
    ProfileRecipe,
    artifact_bytes,
)
from search_platform.category_intelligence.ranking import apply_boost, replay_plan
from search_platform.configuration.settings import Settings
from search_platform.contracts.contextual_facets import ContextualFirst
from search_platform.infrastructure.opensearch import OpenSearch


def populated(labels, rows, tenant="tenant-a", **options):
    context = snapshot(tenant, nodes=named_catalog(*labels).snapshot.taxonomy.nodes)
    items = [
        product(context, f"p{i}", title, (f"node-{number}",))
        for i, (number, title) in enumerate(rows)
    ]
    return build(context, items, **options)


def variants(number, text, n=5):
    return [(number, f"{text} مدل {i}") for i in range(n)]


@pytest.fixture(scope="module")
def foods():
    return populated(
        ("ادویه", "صبحانه", "شیرینی", "کتاب تاریخ و جغرافیا", "کتاب علوم"),
        variants(1, "زعفران")
        + variants(2, "عسل")
        + [(2, "عسل زعفران")]
        + variants(3, "نبات")
        + [(3, "نبات چوبی ساده")]
        + [(3, "نبات زعفرانی"), (3, "نبات چوبی زعفرانی"), (3, "شیره زعفرانی"), (3, "پسته زعفرانی")]
        + variants(4, "کتاب تاریخ ایران")
        + variants(5, "کتاب کشت زعفران", 3),
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("زعفران", 1),
        ("عسل زعفران", 2),
        ("عسل زعفرانی", 2),
        ("نبات زعفرانی", 3),
        ("نبات زعفرانی چوبی", 3),
        ("کتاب تاریخ زعفران", 4),
    ],
)
def test_same_term_can_be_a_type_an_ingredient_or_a_topic(foods, text, expected):
    plan = select(foods, ContextualFirst(q=text))
    assert plan.category_ids == (f"node-{expected}",)
    query = {"match": {"title": text}}
    boosted = apply_boost({"query": query}, plan)
    fn = boosted["query"]["bool"]["must"][0]["function_score"]
    assert fn["query"]["script_score"]["query"] == query


@pytest.mark.parametrize(
    "text",
    [
        "زعفرانی",
        "نبات ناشناخته",
        "نبات بدون زعفران",
        "نبات قاب",
        "کتاب تاریخ نامعلوم",
        "زعفرانی عسل",
    ],
)
def test_modifiers_and_unrelated_extensions_cannot_create_priority(foods, text):
    assert select(foods, ContextualFirst(q=text)) is None


def test_new_product_phrase_can_be_learned_after_structured_prefixes():
    context = named_catalog("ابزار").snapshot
    attrs = (
        ProfileAttribute(key="brand", values=("زرین نو",)),
        ProfileAttribute(key="model", values=("Alpha",)),
    )
    titles = [
        "فروش ویژه زرین نو نورسنج جیبی کوچک",
        "Alpha نورسنج جیبی قرمز",
        "AB-42 نورسنج جیبی مشکی",
        "زرین نو نورسنج جیبی سفید",
    ]
    items = [
        product(context, f"p{i}", title, ("node-1",), attributes=attrs)
        for i, title in enumerate(titles)
    ]
    bundle = build(context, items)
    row = next(p for p in bundle.artifact.title_phrases if p.words == ("نورسنج", "جیبی"))
    assert row.support[0].first == 4
    for q in ["نورسنج جیبی", "زرین نو نورسنج جیبی"]:
        assert select(bundle, ContextualFirst(q=q)).category_ids == ("node-1",)
    for q in ["زرین نو", "جیبی", "alpha", "فروش ویژه"]:
        assert select(bundle, ContextualFirst(q=q)) is None


def test_specific_compound_can_resolve_when_its_initial_word_alone_cannot():
    bundle = populated(("سفر", "کارگاه"), variants(1, "چوب ماهیگیری") + variants(2, "چوب گردو"))
    assert select(bundle, ContextualFirst(q="چوب")) is None
    assert select(bundle, ContextualFirst(q="چوب ماهیگیری")).category_ids == ("node-1",)


def test_dominance_threshold_is_tenant_local_and_configurable():
    rows = variants(1, "فلاسک فلزی", 8) + variants(2, "فلاسک کودک", 2)
    a = populated(("گردش", "سیسمونی"), rows)
    b = populated(("گردش", "سیسمونی"), [(3 - i, t) for i, t in rows], tenant="tenant-b")
    resolver = PersianCategoryResolver([a, b])
    for bundle, expected in [(a, "node-1"), (b, "node-2")]:
        result = infer(bundle, "فلاسک", resolver)
        assert [c.category_id for c in result.candidates] == [expected]
    strict = PersianCategoryResolver(
        [a], policy=LexicalResolverPolicy(min_title_dominance_percent=85)
    )
    assert infer(a, "فلاسک", strict).status == "abstained"


def test_rare_type_can_qualify_in_a_diverse_catalog_but_requires_real_support():
    rows = variants(1, "نوواژه", 3)
    others = [
        (1, f"{head} مدل {i}") for head in ("شمال", "جنوب", "غرب", "شرق", "مرکز") for i in range(6)
    ]
    broad = populated(("ابزار",), rows + others)
    assert select(broad, ContextualFirst(q="نوواژه")).category_ids == ("node-1",)
    for sparse in (
        rows[:2] + others,
        rows + variants(1, "جنوب", 30),
        [(1, "نوواژه")] * 10 + others,
    ):
        bundle = populated(("ابزار",), sparse)
        assert select(bundle, ContextualFirst(q="نوواژه")) is None


def test_repeated_terms_count_once_per_title_and_only_in_direct_categories(tmp_path):
    context = named_catalog("ادویه", "شیرینی").snapshot
    items = [product(context, f"p{i}", f"نبات نبات {i}", ("node-2",)) for i in range(5)]
    items += [
        product(context, "x", "نبات", ()),
        product(context, "b", "شیره نبات نبات", ("node-1",)),
        product(context, "c", "شیره محلی نبات", ("node-1",)),
    ]
    bundle = build(context, items)
    assert artifact_bytes(bundle.artifact) == artifact_bytes(
        build(context, reversed(items)).artifact
    )
    phrase = next(p for p in bundle.artifact.title_phrases if p.words == ("نبات",))
    assert [(r.documents, r.first, r.second) for r in phrase.support] == [(2, 0, 1), (5, 5, 0)]
    assert [(r.head, r.documents) for r in phrase.contexts] == [("شیره", 2)]
    write_profile_bundle(tmp_path / "data", bundle)
    assert (
        load_profile_bundle(tmp_path / "data", bundle.snapshot.binding).artifact == bundle.artifact
    )
    for change in ({"category_id": "foreign"}, {"documents": 99}, {"first": 99}):
        data = json.loads(artifact_bytes(bundle.artifact))
        data["title_phrases"][0]["support"][0].update(change)
        with pytest.raises(ProfileArtifactError):
            reload_changed(bundle, data)
    with pytest.raises(ProfileBuildError):
        build(context, items, limits=ProfileBuildLimits(max_category_term_pairs=3))
    with pytest.raises(ValueError, match="entry budget"):
        PersianCategoryResolver([bundle], policy=LexicalResolverPolicy(max_index_entries=1))


@pytest.mark.parametrize(
    "version", ["category-lexical-1", "category-lexical-2", "category-lexical-3"]
)
def test_legacy_bytes_and_predictions_stay_usable(tmp_path, version):
    data = variants(1, "زعفران")
    old = populated(("ادویه",), data, recipe=ProfileRecipe(version=version))
    assert "title_phrases" not in json.loads(artifact_bytes(old.artifact))
    write_profile_bundle(tmp_path / "legacy", old)
    restored = load_profile_bundle(tmp_path / "legacy", old.snapshot.binding)
    assert infer(restored, "زعفران").status == "abstained"


@pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ and "P5_TEST_OPENSEARCH_URL" not in os.environ,
    reason="isolated OpenSearch required",
)
def test_flavored_products_rank_first_within_type_in_opensearch(foods):
    settings = Settings()
    if "P5_TEST_OPENSEARCH_URL" in os.environ:
        settings = settings.model_copy(
            update={"opensearch_url": os.environ["P5_TEST_OPENSEARCH_URL"]}
        )
    engine = OpenSearch(settings)
    name = "p5-type-discovery-" + uuid4().hex
    try:
        created = engine.request(
            "PUT",
            "/" + name,
            json={
                "settings": {"number_of_shards": 1, "number_of_replicas": 0},
                "mappings": {
                    "properties": {
                        "title": {"type": "text"},
                        "category_ids": {"type": "keyword"},
                        "item_id": {"type": "keyword"},
                    }
                },
            },
        )
        assert created.status_code == 200, created.text
        for item, title, category in [
            ("honey", "عسل", 2),
            ("honey-saffron", "عسل زعفرانی", 2),
            ("candy", "نبات", 3),
            ("candy-saffron", "نبات زعفرانی", 3),
            ("other", "شربت زعفرانی", 1),
            ("shelf", "قفسه", 1),
            ("shelf-base", "قفسه از جنس فولاد", 1),
            ("shelf-exact", "قفسه فولادی", 1),
            ("unrelated", "کمد فولادی", 2),
            ("not-eligible", "فولاد", 1),
        ]:
            response = engine.request(
                "PUT",
                f"/{name}/_doc/{item}",
                json={"item_id": item, "title": title, "category_ids": [f"node-{category}"]},
            )
            assert response.status_code == 201
        assert engine.request("POST", f"/{name}/_refresh").status_code == 200
        for text, kind in [("عسل زعفرانی", "honey"), ("نبات زعفرانی", "candy")]:
            body = {"query": {"match": {"title": text}}}
            plan = select(foods, ContextualFirst(q=text))
            hits = engine.request("POST", f"/{name}/_search", json=apply_boost(body, plan)).json()[
                "hits"
            ]
            assert hits["total"]["value"] == 4
            assert [h["_id"] for h in hits["hits"][:2]] == [kind + "-saffron", kind]
        bundle = modifier_catalog("قفسه", "فولاد")
        request = ContextualFirst(q="قفسه فولادی")
        plan = select(bundle, request)
        body = {
            "query": {"match": {"title": request.q}},
            "sort": [{"_score": "desc"}, {"item_id": "asc"}],
        }
        ranked = apply_boost(body, plan)
        result = engine.request("POST", f"/{name}/_search", json=ranked).json()["hits"]
        assert [h["_id"] for h in result["hits"]] == [
            "shelf-exact",
            "shelf-base",
            "shelf",
            "unrelated",
        ]
        replay = replay_plan(
            plan.model_dump(mode="json"),
            claims(),
            generation(bundle),
            _artifact(rich=True),
            request,
        )
        resumed = apply_boost(body, replay)
        assert resumed == ranked
        page = engine.request(
            "POST", f"/{name}/_search", json={**resumed, "search_after": result["hits"][1]["sort"]}
        ).json()["hits"]
        assert [h["_id"] for h in page["hits"]] == ["shelf", "unrelated"]
    finally:
        engine.request("DELETE", "/" + name)
        engine.close()


def test_exact_ingredient_category_needs_repeated_context_to_yield_to_another_type():
    bundle = populated(
        ("عسل", "زعفران"),
        variants(1, "عسل معمولی") + variants(1, "عسل زعفران", 3) + variants(2, "زعفران"),
    )
    assert select(bundle, ContextualFirst(q="عسل زعفران")).category_ids == ("node-1",)
    assert select(bundle, ContextualFirst(q="زعفران")).category_ids == ("node-2",)
    assert select(bundle, ContextualFirst(q="عسل و زعفران")) is None
    other = populated(("عسل", "زعفران"), variants(1, "عسل معمولی") + variants(2, "زعفران"))
    assert select(other, ContextualFirst(q="عسل زعفران")) is None


def modifier_catalog(head, base, *, local=True):
    rows = variants(1, head) + variants(2, base)
    rows += [(1, f"{h} {base}ی") for h in [head, "آلفا", "بتا"]]
    if local:
        rows.append((1, f"{head} {base}"))
    else:
        # Same pair in another category and the same base after a different
        # product here are insufficient to establish the relationship.
        rows.extend([(2, f"{head} {base}"), (1, f"دیگر {base}")])
    return populated(("انواع", "مواد"), rows)


@pytest.mark.parametrize(
    ("head", "base"), [("قفسه", "فولاد"), ("شربت", "پرتقال"), ("بیسکویت", "بادام")]
)
def test_modifier_ranking_requires_a_local_pair_and_is_frozen_for_replay(head, base):
    request = ContextualFirst(q=f"{head} {base}ی")
    bundle = modifier_catalog(head, base)
    plan = select(bundle, request)
    assert plan.modifier == base + "ی" and plan.schema_version == "category-priority-2"
    assert select(modifier_catalog(head, base, local=False), request).modifier is None
    changed = plan.model_dump(mode="json") | {"modifier": "نامرتبطی"}
    with pytest.raises(ValueError):
        replay_plan(changed, claims(), generation(bundle), _artifact(rich=True), request)
    literal = select(bundle, ContextualFirst(q=head))
    assert literal.schema_version == "category-priority-1"
    assert "modifier" not in literal.model_dump()


def test_a_final_yeh_alone_never_creates_a_variant():
    bundle = populated(
        ("دست ساز", "فلزات"),
        variants(1, "قفسه")
        + variants(2, "فولاد")
        + [(1, "قفسه فولاد"), (1, "قفسه فولادی"), (1, "قفسه فولادی نو")],
    )
    plan = select(bundle, ContextualFirst(q="قفسه فولادی"))
    assert plan.modifier is None
