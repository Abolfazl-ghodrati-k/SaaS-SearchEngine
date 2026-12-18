"""Out-of-sample, multi-tenant, label-leakage and read-only review controls."""

from uuid import uuid4

import pytest
from pydantic import ValidationError
from test_category_lexical_resolver import catalog
from test_category_profiles import alias, build, product
from test_category_resolver import snapshot

from qualification.product_intelligence.suggestions import Metrics, distance, evaluate, partition
from search_platform.category_intelligence.contracts import CategoryNode
from search_platform.category_intelligence.profiles import ProfileAttribute
from search_platform.product_intelligence.product_model import TrainingPolicy
from search_platform.product_intelligence.suggestions import (
    MODES,
    ProductSuggester,
    ProductSuggestion,
)


def examples(s):
    return [
        product(s, f"{c}-{i}", title=t, categories=(c,))
        for c, t in [
            ("sneakers", "کتانی راحتی پیاده روی"),
            ("pens", "خودکار جوهری روان نویس"),
            ("coffee", "قهوه تلخ عربیکا"),
            ("phone", "گوشی موبایل هوشمند"),
        ]
        for i in range(8)
    ]


@pytest.fixture
def trained():
    b = catalog()
    return ProductSuggester(b, examples(b.snapshot))


def predict(model, title, assigned=()):
    s = model.snapshot
    return model.predict(product(s, "unseen", title, assigned), s.binding)


def test_all_modes_are_scoped_versioned_and_top_three(trained):
    s = trained.snapshot
    p = product(s, "x", "کتانی راحتی پیاده روی", ())
    results = trained.compare_models(p, s.binding)
    assert tuple(r.mode for r in results) == MODES
    for row in results:
        assert row.action == "suggest" and 1 <= len(row.candidates) <= 3
        assert row.candidates[0].path == ("shoes", "sneakers")
        assert row.candidates[0].training_support == 8
        assert ProductSuggestion.model_validate_json(row.model_dump_json()) == row
        assert row == trained.predict(p, s.binding, row.mode)
    assert results[-1].candidates[0].confidence.strength == "high"
    assert results[-1].candidates[0].reasons == ("category_label", "prototype", "linear")
    assert not p.category_ids


def test_conflicting_assignment_only_creates_a_review_and_does_not_influence_features(trained):
    rows = [
        predict(trained, "کتانی راحتی پیاده روی", ids)
        for ids in ((), ("shoes",), ("sneakers",), ("pens",), ("pens", "sneakers"))
    ]
    assert [r.action for r in rows] == [
        "suggest",
        "consistent",
        "consistent",
        "review",
        "consistent",
    ]
    assert rows[3].assigned_category_ids == ("pens",)
    assert len({r.input_sha256 for r in rows}) == 1
    assert len({r.candidates for r in rows}) == 1
    with pytest.raises(ValidationError):
        ProductSuggestion.model_validate({**rows[0].model_dump(), "action": "review"})


def test_source_fields_cannot_act_as_an_answer_key(trained):
    s = trained.snapshot
    p = product(s, "unseen", "هیچگونهتشابه", ())
    attributes = tuple(
        ProfileAttribute(key=k, values=("کتانی راحتی پیاده روی",))
        for k in (
            "category",
            "source_category",
            "source_category_2",
            "source_department",
            "sku",
            "price",
        )
    )
    result = trained.predict(p.model_copy(update={"attributes": attributes}), s.binding)
    assert result == trained.predict(p, s.binding)
    assert result.action == "abstain" and not result.candidates


@pytest.mark.parametrize("title", ["قاب گوشی موبایل", "کاور گوشی", "کابل گوشی موبایل"])
def test_known_device_words_cannot_override_accessory_intent(trained, title):
    s = trained.snapshot
    rows = trained.compare_models(product(s, "unseen", title, ()), s.binding)
    assert all(c.category_id != "phone" for r in rows for c in r.candidates)
    if title == "کاور گوشی":
        assert rows[-1].candidates[0].category_id == "case"
    else:
        assert rows[-1].action == "abstain"


def test_product_classification_is_distinct_from_profile_statistics_and_uses_reviewed_names():
    context = snapshot()
    bundle = build(
        context,
        [product(context, f"shoe-{i}", title="کالای پنهانی") for i in range(8)],
        aliases=[alias(context, text="کفش پیاده روی")],
    )
    m = ProductSuggester(bundle)
    assert predict(m, "کالای پنهانی").action == "abstain"
    assert predict(m, "کفش پیاده روی").candidates[0].reasons == ("reviewed_alias",)
    assert predict(m, "کتانی", ("pens",)).action == "keep_assigned"
    assert predict(m, "قلم").action == "ambiguous"
    assert predict(m, "قرمز کوچک").action == "abstain"
    assert not m.model.training_ids


def test_cross_catalog_review_rejection_and_seen_items(trained):
    s = trained.snapshot
    row = product(s, "unseen", "خودکار جوهری", ())
    with pytest.raises(ValueError, match="out-of-sample"):
        trained.predict(examples(s)[0], s.binding)
    for changes in (
        {"source_id": "foreign"},
        {"tenant_id": "foreign"},
        {"generation_id": uuid4()},
        {"category_ids": ("bad",)},
    ):
        with pytest.raises(ValueError, match="outside"):
            trained.predict(row.model_copy(update=changes), s.binding)
    for other in (catalog("tenant-b"), catalog()):
        with pytest.raises(ValueError, match="binding"):
            trained.predict(row, other.snapshot.binding)
    with pytest.raises(ValueError, match="binding"):
        trained.compare_models(row, s.binding.model_copy(update={"taxonomy_version": None}))


def test_deterministic_learning_and_config_identity():
    b = catalog()
    rows = examples(b.snapshot)
    first, second = ProductSuggester(b, rows), ProductSuggester(b, reversed(rows))
    assert first.revision == second.revision
    assert predict(first, "خودکار جوهری") == predict(second, "خودکار جوهری")
    assert first.revision != ProductSuggester(b, rows, TrainingPolicy(epochs=1)).revision
    assert first.revision != ProductSuggester(b, rows[:-1]).revision


def test_min_support_and_budget_rejections():
    b = catalog()
    rows = examples(b.snapshot)
    assert predict(ProductSuggester(b, rows[:2]), "راحتی پیاده روی").action == "abstain"
    with pytest.raises(ValueError, match="Duplicate"):
        ProductSuggester(b, rows * 2)
    with pytest.raises(ValueError, match="assignments"):
        ProductSuggester(b, [product(b.snapshot, "x", categories=())])
    for limits in (
        {"max_features_total": 2},
        {"max_products": 1},
        {"max_coefficients": 1},
        {"max_terms": 1},
    ):
        with pytest.raises(ValueError, match="budget|limit"):
            ProductSuggester(b, rows, TrainingPolicy(**limits))


def test_tied_children_only_fall_back_to_a_supported_parent():
    def make(parent, count):
        nodes = [
            CategoryNode(
                category_id="root",
                label=parent,
                source_id="source",
                taxonomy_id="catalog",
                incarnation=uuid4(),
                head_revision=1,
            )
        ]
        nodes.extend(
            CategoryNode(
                category_id=f"child-{i}",
                label="کفش پیاده روی",
                parent_id="root",
                source_id="source",
                taxonomy_id="catalog",
                incarnation=uuid4(),
                head_revision=1,
            )
            for i in range(count)
        )
        return ProductSuggester(build(snapshot(nodes=nodes)))

    row = predict(make("کفش", 2), "کفش پیاده روی")
    assert row.candidates[0].category_id == "root"
    assert "parent_fallback" in row.candidates[0].reasons
    assert predict(make("پوشاک", 2), "کفش پیاده روی").action == "ambiguous"
    assert predict(make("پوشاک", 4), "کفش پیاده روی").action == "abstain"


def test_grouped_holdout_and_private_captures(tmp_path):
    b = catalog()
    rows = examples(b.snapshot) + [
        product(b.snapshot, f"new-{i}", title=f"کتانی ورزشی مدل {i}") for i in range(10)
    ]
    for i, adj in enumerate(
        (
            "قرمز",
            "زرد",
            "راحتی",
            "بزرگ",
            "کوچک",
            "ساده",
            "سفید",
            "سبز",
            "مشکی",
            "آبی",
            "بنفش",
            "رنگی",
            "قهوه ای",
        )
    ):
        rows.append(product(b.snapshot, f"other-{i}", title=f"کتانی {adj}"))
    train, test = partition(rows)
    assert not {p.title for p in train} & {p.title for p in test}
    assert sum(p.item_id.startswith("new-") for p in train) in (0, 10)
    report = evaluate(b, rows, tmp_path)
    assert report["training_items"] + report["holdout_items"] == len(rows)
    assert report["modes"]["combined"]["counts"]["total"] == len(test)
    records = tmp_path / "suggestions.jsonl"
    assert records.stat().st_mode & 0o077 == 0
    assert len(records.read_text().splitlines()) == len(test) * 4
    for line in records.read_text().splitlines():
        assert not ProductSuggestion.model_validate_json(line).assigned_category_ids
    with pytest.raises(FileExistsError):
        evaluate(b, rows, tmp_path)


def test_hierarchy_distance_and_abstention_denominators(trained):
    assert distance(("x", "y"), ("x", "z")) == 2
    assert distance(("x",), ("x", "y")) == 1
    assert distance(("x",), ("y",)) == 2
    stats = Metrics()
    stats.observe(
        predict(trained, "کتانی راحتی پیاده روی"),
        ("sneakers",),
        trained.paths,
        trained.model.support,
    )
    stats.observe(predict(trained, "ناشناخته"), ("pens",), trained.paths, trained.model.support)
    report = stats.summary()
    assert report["coverage"] == report["top1_accuracy"] == report["macro_f1"] == 0.5
    assert report["precision_when_suggested"] == 1


def _named_catalog(labels):
    nodes = [
        CategoryNode(
            category_id=k,
            label=v,
            source_id="source",
            taxonomy_id="catalog",
            incarnation=uuid4(),
            head_revision=1,
        )
        for k, v in labels
    ]
    return build(snapshot(nodes=nodes))


def test_accessory_guard_retains_evidence_for_broad_merchant_categories():
    bundle = _named_catalog(
        [("accessories", "لوازم جانبی ساعت هوشمند"), ("watches", "ساعت هوشمند")]
    )
    s = bundle.snapshot
    training = [
        product(s, f"{c}-{i}", title=t, categories=(c,))
        for c, t in [("accessories", "محافظ صفحه ساعت هوشمند"), ("watches", "ساعت هوشمند ورزشی")]
        for i in range(8)
    ]
    model = ProductSuggester(bundle, training)
    row = predict(model, "محافظ صفحه ساعت هوشمند")
    assert row.action == "suggest" and row.candidates[0].category_id == "accessories"
    assert all(c.category_id != "watches" for c in row.candidates)


def test_coordinated_label_requires_unique_head_and_explicit_vocabulary_mapping():
    bundle = _named_catalog(
        [
            ("pens", "خودکار و روان نویس"),
            ("hair", "شامپو و مراقبت مو"),
            ("body", "شامپو بدن"),
            ("socks", "جوراب نخی و پشمی"),
            ("guard", "محافظ و پد سینه"),
        ]
    )
    model = ProductSuggester(bundle)
    row = predict(model, "خودکار مدل کلاسیک")
    assert row.action == "suggest" and row.candidates[0].reasons == ("coordinated_label",)
    assert predict(model, "شامپو").action == "abstain"
    assert predict(model, "جوراب").action == "abstain"
    assert predict(model, "جوراب نخی").action == "abstain"
    assert predict(model, "محافظ ساعت").action == "abstain"
    assert predict(model, "شامپو بدن").candidates[0].category_id == "body"


def test_feature_hash_and_assignment_do_not_depend_on_attribute_order():
    bundle = catalog()
    s = bundle.snapshot
    attrs = (
        ProfileAttribute(key="brand", values=("یک", "دو")),
        ProfileAttribute(key="material", values=("نخ",)),
    )
    model = ProductSuggester(bundle)
    item = product(s, "test", "کتانی سفید", (), attributes=attrs)
    reordered = item.model_copy(update={"attributes": tuple(reversed(attrs))})
    assert model.predict(item, s.binding) == model.predict(reordered, s.binding)


def test_audit_rechecks_title_only_parity_and_rejects_modified_records(tmp_path):
    import json

    from qualification.product_intelligence.audit import verify

    b = catalog()
    rows = examples(b.snapshot) + [
        product(b.snapshot, f"case{i}", title=f"کتانی {word}")
        for i, word in enumerate(
            (
                "قرمز",
                "زرد",
                "راحتی",
                "بزرگ",
                "کوچک",
                "ساده",
                "سفید",
                "سبز",
                "مشکی",
                "آبی",
                "بنفش",
                "رنگی",
                "قهوه ای",
            )
        )
    ]
    report = evaluate(b, rows, tmp_path)
    summary = tmp_path / "summary.json"
    summary.write_text(json.dumps(report))
    audit = verify(b, b, rows, tmp_path)
    assert audit["verified_records"] == 4 * report["holdout_items"]
    assert audit["title_only_actions_and_ids_match_rules"]
    assert audit["title_only"] == report["modes"]["rules"]
    with pytest.raises(ValueError, match="binding"):
        verify(b, catalog("other"), rows, tmp_path)
    report["modes"]["linear"]["coverage"] = 2
    summary.write_text(json.dumps(report))
    with pytest.raises(ValueError, match="metrics"):
        verify(b, b, rows, tmp_path)
    with (tmp_path / "suggestions.jsonl").open("a") as out:
        out.write("extra\n")
    with pytest.raises(ValueError, match="digest"):
        verify(b, b, rows, tmp_path)


def test_accessory_assignments_are_specific_to_the_merchant_and_the_accessory():
    bundle = _named_catalog([("phones", "گوشی موبایل"), ("other", "دفترچه")])
    s = bundle.snapshot
    rows = [
        product(s, f"{c}-{i}", title=t, categories=(c,))
        for c, t in [("phones", "گوشی موبایل هوشمند"), ("other", "دفترچه خط دار")]
        for i in range(8)
    ]
    cases = [product(s, f"c{i}", title="قاب گوشی موبایل", categories=("phones",)) for i in range(4)]
    # Exactly enough supplied examples show this merchant includes cases in phones.
    supported = ProductSuggester(bundle, [*rows, *cases])
    sparse = ProductSuggester(bundle, [*rows, *cases[:3]])
    assert predict(supported, "قاب گوشی موبایل").candidates[0].category_id == "phones"
    assert predict(sparse, "قاب گوشی موبایل").action == "abstain"
    assert predict(supported, "کابل گوشی موبایل").action == "abstain"
    assert predict(ProductSuggester(bundle, rows), "قاب گوشی موبایل").action == "abstain"


def test_rare_leaf_with_a_full_label_can_compete_with_a_trained_class():
    b = _named_catalog([("tea", "چای"), ("rare", "چای ماسالا"), ("other", "دفترچه")])
    s = b.snapshot
    training = [
        product(s, f"{c}-{i}", title=t, categories=(c,))
        for c, t in [("tea", "چای ساده"), ("other", "دفترچه خط دار")]
        for i in range(10)
    ]
    model = ProductSuggester(b, training)
    unseen = product(s, "new", "چای ماسالا ساده", ())
    assert model.predict(unseen, s.binding, "linear").candidates[0].category_id == "tea"
    best = model.predict(unseen, s.binding).candidates[0]
    assert best.category_id == "rare"
    assert best.training_support == 0
    assert best.confidence.strength == "medium"
    assert best.reasons == ("category_label",)
    assert predict(model, "چای ساده").candidates[0].category_id == "tea"
