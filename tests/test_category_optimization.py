"""Step 9 controls for design motifs, reviewed exact types and independent catalogs."""

import pytest
from test_category_discovery import populated, variants
from test_category_lexical_resolver import named_catalog
from test_category_ranking import select

from search_platform.category_intelligence.contracts import CategoryQuery, ResolverInput
from search_platform.contracts.contextual_facets import ContextualFirst


@pytest.mark.parametrize(
    "text,label", [("خط کش طرح پیانو", "خط کش"), ("جامدادی طرح فیل", "جامدادی")]
)
def test_design_does_not_replace_the_product_or_original_query(text, label):
    bundle = named_catalog(label, text.split()[-1])
    plan = select(bundle, ContextualFirst(q=text))
    assert plan.category_ids == ("node-1",)
    assert (
        plan.input_sha256
        == ResolverInput(
            binding=bundle.snapshot.binding, query=CategoryQuery(text=text)
        ).input_sha256
    )


def test_a_motif_does_not_prove_material_or_authorize_a_missing_product():
    catalog = named_catalog("گردنبند طلا", "گردنبند نقره", "پیانو")
    assert select(catalog, ContextualFirst(q="گردنبند طرح نقره")) is None
    assert select(catalog, ContextualFirst(q="جامدادی طرح پیانو")) is None
    assert select(catalog, ContextualFirst(q="گردنبند نقره")).category_ids == ("node-2",)
    exact = named_catalog("دفتر طرح جلد", "دفتر")
    assert select(exact, ContextualFirst(q="دفتر طرح جلد")).category_ids == ("node-1",)


def test_coherent_rule_keeps_direct_label_without_blocking_a_specific_qualifier():
    catalog = named_catalog("چمدان", "چمدان کودک")
    assert select(catalog, ContextualFirst(q="چمدان سفید")).category_ids == ("node-1",)
    assert select(catalog, ContextualFirst(q="چمدان کودک")).category_ids == ("node-2",)


@pytest.mark.parametrize(
    "head, labels",
    [
        ("پالت", ("پالت آرایشی", "پالت نقاشی")),
        ("قلم", ("قلم نوشتاری", "قلم لمسی", "قلم مو")),
    ],
)
def test_mixed_catalog_includes_all_supported_meanings_and_honors_specific_text(head, labels):
    bundle = populated(
        labels, [row for i, label in enumerate(labels, 1) for row in variants(i, label, i + 4)]
    )
    broad = select(bundle, ContextualFirst(q=head))
    assert broad.schema_version == "category-meanings-1"
    assert broad.category_ids == tuple(f"node-{i}" for i in range(len(labels), 0, -1))
    for i, label in enumerate(labels, 1):
        assert select(bundle, ContextualFirst(q=label)).category_ids == (f"node-{i}",)


def test_shared_title_under_equivalent_audience_labels_is_one_product_type():
    bundle = populated(
        ("سرپوش زنانه", "سرپوش مردانه"),
        variants(1, "کلاه قرمز", 4) + variants(2, "کلاه مشکی", 5),
    )
    plan = select(bundle, ContextualFirst(q="کلاه"))
    assert plan.schema_version == "category-priority-1"
    assert plan.category_ids == ("node-1", "node-2")
