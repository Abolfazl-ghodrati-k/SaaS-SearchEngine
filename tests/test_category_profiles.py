"""Profile evidence, deterministic builds, scoped provenance and immutable bundles."""

import asyncio
import hashlib
import json
from uuid import uuid4

import pytest
from pydantic import ValidationError
from test_category_resolver import claims, manifest, prediction, snapshot

from search_platform.category_intelligence.contracts import CategoryQuery, CategorySnapshot
from search_platform.category_intelligence.profile_store import (
    load_profile_bundle,
    write_profile_bundle,
)
from search_platform.category_intelligence.profiles import (
    ProfileArtifactError,
    ProfileAttribute,
    ProfileBuildError,
    ProfileBuildLimits,
    ProfileProduct,
    ProfileRecipe,
    ReviewedCategoryAlias,
    artifact_bytes,
    build_profiles,
    load_profile_bytes,
    profile_tokens,
)
from search_platform.category_intelligence.resolver import CategoryResolverRunner


def product(context, item, title="کفش کفش قرمز", categories=("sneakers",), **changes):
    return ProfileProduct.model_validate(
        {
            "tenant_id": context.taxonomy.tenant_id,
            "source_id": "source",
            "generation_id": context.profiles.scope.generation_id,
            "item_id": item,
            "title": title,
            "category_ids": categories,
            **changes,
        }
    )


def build(context=None, products=(), **options):
    context = context or snapshot()
    return build_profiles(
        context.profiles.scope,
        context.taxonomy,
        products,
        corpus_revision="corpus-1",
        revision="profiles-1",
        **options,
    )


def alias(context, identifier="alias-1", **changes):
    return ReviewedCategoryAlias.model_validate(
        {
            "tenant_id": context.taxonomy.tenant_id,
            "source_id": "source",
            "taxonomy_version": context.taxonomy.version,
            "category_id": "sneakers",
            "alias_id": identifier,
            "review_revision": "review-1",
            "text": "کتونی",
            **changes,
        }
    )


def reload_changed(bundle, data):
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    header = bundle.snapshot.profiles.model_copy(
        update={"artifact_sha256": "sha256:" + hashlib.sha256(raw).hexdigest()}
    )
    context = CategorySnapshot(taxonomy=bundle.snapshot.taxonomy, profiles=header)
    return load_profile_bytes(raw, header, context.taxonomy, context.binding)


def test_names_only_profiles_retain_every_category_and_reviewed_alias():
    context = snapshot()
    bundle = build(context, aliases=(alias(context),))
    assert set(bundle.artifact.by_category) == set(context.taxonomy.by_id)
    assert bundle.artifact.products == bundle.artifact.labeled_products == 0
    for profile in bundle.artifact.profiles:
        assert profile.evidence_kind == "names_only"
        assert profile.terms == profile.examples == ()
        assert profile.phrases[0].text == context.taxonomy.by_id[profile.category_id].label
    phrase = bundle.artifact.by_category["sneakers"].phrases[1]
    assert (phrase.text, phrase.tokens, phrase.review_revision) == ("کتونی", ("کتونی",), "review-1")
    assert len({p.category_id for p in bundle.artifact.profiles if p.phrases[0].text == "قلم"}) == 2


def test_support_is_per_document_and_deduplicated_across_overlapping_paths():
    context = snapshot()
    products = [
        product(context, "p1", categories=("sneakers", "shoes")),
        product(context, "p2"),
        product(context, "p3", title="قلم قرمز", categories=("pens",)),
        product(context, "unassigned", title="کلمه نامرتبط", categories=()),
    ]
    bundle = build(context, products)
    shoes = bundle.artifact.by_category["shoes"]
    sneakers = bundle.artifact.by_category["sneakers"]
    assert (bundle.artifact.products, bundle.artifact.labeled_products) == (4, 3)
    assert (shoes.direct_products, shoes.subtree_products) == (1, 2)
    assert (sneakers.direct_products, sneakers.subtree_products) == (2, 2)
    counts = {t.term: (t.document_count, t.corpus_document_count) for t in shoes.terms}
    assert counts["کفش"] == (2, 2)
    assert counts["قرمز"] == (2, 3)
    assert "نامرتبط" not in counts
    assert bundle.artifact.by_category["stylus"].evidence_kind == "names_only"


def test_input_order_does_not_change_content_versions_or_example_sampling():
    context = snapshot()
    products = [product(context, f"p{i}", title=f"کفش قرمز مدل {i}") for i in range(12)]
    aliases = [alias(context, "alias-2", text="کتانی"), alias(context)]
    recipe = ProfileRecipe(max_terms=2, examples_per_category=2)
    first = build(context, products, aliases=aliases, recipe=recipe)
    second = build(context, reversed(products), aliases=reversed(aliases), recipe=recipe)
    assert artifact_bytes(first.artifact) == artifact_bytes(second.artifact)
    assert first.snapshot.binding == second.snapshot.binding
    assert len(first.artifact.by_category["shoes"].examples) == 2


def test_selected_attributes_are_evidence_while_commercial_fields_and_labels_are_excluded():
    context = snapshot()

    def items(price, brand="برند"):
        return [
            product(
                context,
                f"p{i}",
                title="نمونه کالا",
                attributes=(
                    ProfileAttribute(key="price", values=(price,)),
                    ProfileAttribute(key="stock", values=(price,)),
                    ProfileAttribute(key="source_category", values=("دسته ساختگی",)),
                    ProfileAttribute(key="sku", values=("EXACT-123",)),
                    ProfileAttribute(key="brand", values=(brand,)),
                ),
            )
            for i in range(2)
        ]

    first = build(context, items("100"))
    assert artifact_bytes(first.artifact) == artifact_bytes(build(context, items("200")).artifact)
    terms = {t.term for t in first.artifact.by_category["shoes"].terms}
    assert "برند" in terms and "کفش" not in terms and "ساختگی" not in terms
    changed = build(context, items("100", "دیگر"))
    assert changed.artifact.corpus_sha256 != first.artifact.corpus_sha256
    assert changed.snapshot.binding != first.snapshot.binding


def test_recipe_features_fold_persian_privately_and_skip_complete_identifier_spans():
    text = "كفش يک\u200cدست قرمز AB-۱۲3 GalaxyA54 SKU/ABC ۳۸ مدل"
    assert profile_tokens(text) == ("کفش", "یک", "دست", "قرمز")
    assert text.startswith("كفش")
    assert profile_tokens("کتاب کتاب") == ("کتاب", "کتاب")


@pytest.mark.parametrize(
    "field,value",
    [
        ("tenant_id", "foreign"),
        ("source_id", "foreign"),
        ("generation_id", uuid4()),
        ("category_ids", ("unknown",)),
    ],
)
def test_foreign_or_unknown_product_evidence_fails_the_build(field, value):
    context = snapshot()
    with pytest.raises(ProfileBuildError):
        build(context, [product(context, "p", **{field: value})])


def test_duplicate_product_records_do_not_inflate_support():
    context = snapshot()
    item = product(context, "p")
    with pytest.raises(ProfileBuildError, match="Duplicate"):
        build(context, [item, item])
    with pytest.raises(ValidationError):
        build(context, [item.model_copy(update={"category_ids": ("shoes", "shoes")})])


@pytest.mark.parametrize(
    "field,value",
    [
        ("tenant_id", "other"),
        ("source_id", "other"),
        ("taxonomy_version", "sha256:" + "b" * 64),
        ("category_id", "absent"),
    ],
)
def test_aliases_require_the_exact_reviewed_tenant_taxonomy(field, value):
    context = snapshot()
    with pytest.raises(ProfileBuildError):
        build(context, aliases=[alias(context, **{field: value})])


def test_alias_review_changes_version_and_alias_budgets_are_enforced():
    context = snapshot()
    first = build(context, aliases=[alias(context)])
    changed = build(context, aliases=[alias(context, review_revision="review-2")])
    assert first.snapshot.binding != changed.snapshot.binding
    with pytest.raises(ProfileBuildError):
        build(context, aliases=[alias(context), alias(context)])
    with pytest.raises(ProfileBuildError):
        build(context, aliases=[alias(context, f"a{i}") for i in range(17)])


@pytest.mark.parametrize(
    "limits",
    [
        ProfileBuildLimits(max_products=1),
        ProfileBuildLimits(max_unique_terms=1),
        ProfileBuildLimits(max_category_term_pairs=1),
        ProfileBuildLimits(max_term_updates=1),
    ],
)
def test_build_budgets_fail_instead_of_order_dependent_pruning(limits):
    context = snapshot()
    with pytest.raises(ProfileBuildError, match="budget"):
        build(context, [product(context, "p1"), product(context, "p2")], limits=limits)


def test_manifest_and_byte_integrity_are_required_even_for_well_formed_content():
    bundle = build()
    raw = artifact_bytes(bundle.artifact)
    loaded = load_profile_bytes(
        raw, bundle.snapshot.profiles, bundle.snapshot.taxonomy, bundle.snapshot.binding
    )
    assert loaded.artifact == bundle.artifact
    with pytest.raises(ProfileArtifactError, match="hash"):
        load_profile_bytes(
            raw + b" ", bundle.snapshot.profiles, bundle.snapshot.taxonomy, bundle.snapshot.binding
        )
    other = bundle.snapshot.binding.model_copy(update={"profile_version": "sha256:" + "b" * 64})
    with pytest.raises(ProfileArtifactError, match="binding"):
        load_profile_bytes(raw, bundle.snapshot.profiles, bundle.snapshot.taxonomy, other)
    header = bundle.snapshot.profiles.model_copy(
        update={"artifact_sha256": "sha256:" + hashlib.sha256(raw + b" ").hexdigest()}
    )
    context = CategorySnapshot(taxonomy=bundle.snapshot.taxonomy, profiles=header)
    with pytest.raises(ProfileArtifactError, match="canonical"):
        load_profile_bytes(raw + b" ", header, context.taxonomy, context.binding)


@pytest.mark.parametrize(
    "corruption",
    ["path", "label", "missing", "terms", "counts", "recipe", "alias", "example", "parent_count"],
)
def test_semantically_corrupt_profiles_are_rejected_even_with_a_matching_file_hash(corruption):
    context = snapshot()
    bundle = build(
        context, [product(context, "p1"), product(context, "p2")], aliases=[alias(context)]
    )
    data = bundle.artifact.model_dump(mode="json")
    profiles = {p["category_id"]: p for p in data["profiles"]}
    profile = profiles["sneakers"]
    if corruption == "path":
        profile["path"] = ["pens", "sneakers"]
    elif corruption == "label":
        profile["phrases"][0]["text"] = "جعلی"
        profile["phrases"][0]["tokens"] = ["جعلی"]
    elif corruption == "missing":
        data["profiles"].pop()
    elif corruption == "terms":
        profile["terms"][0]["corpus_document_count"] = 1
    elif corruption == "counts":
        profile["subtree_products"] = 20
    elif corruption == "recipe":
        data["recipe_definition_sha256"] = "sha256:" + "b" * 64
    elif corruption == "alias":
        profile["phrases"][1]["review_revision"] = "forged-review"
    elif corruption == "example":
        profile["examples"][0]["assigned_category_ids"] = ["pens"]
    else:
        parent = profiles["shoes"]
        parent["subtree_products"] = 0
        parent["terms"] = parent["examples"] = []
    with pytest.raises(ProfileArtifactError):
        reload_changed(bundle, data)


def test_private_bundle_publication_is_exclusive_and_complete(tmp_path):
    bundle = build()
    directory = tmp_path / "version-1"
    write_profile_bundle(directory, bundle)
    assert directory.stat().st_mode & 0o777 == 0o700
    assert all(p.stat().st_mode & 0o777 == 0o600 for p in directory.iterdir())
    assert load_profile_bundle(directory, bundle.snapshot.binding).artifact == bundle.artifact
    with pytest.raises(FileExistsError):
        write_profile_bundle(directory, bundle)
    (directory / "profiles.json").write_bytes(b"corrupt")
    with pytest.raises(ProfileArtifactError):
        load_profile_bundle(directory, bundle.snapshot.binding)
    (directory / "manifest.json").unlink()
    with pytest.raises(ProfileArtifactError, match="incomplete"):
        load_profile_bundle(directory, bundle.snapshot.binding)


def test_wrong_tenant_binding_is_rejected_before_profile_content_is_read(tmp_path, monkeypatch):
    import search_platform.category_intelligence.profile_store as store

    bundle = build()
    directory = tmp_path / "artifact"
    write_profile_bundle(directory, bundle)
    opened = []
    read = store._read

    def record(path, maximum):
        opened.append(path.name)
        return read(path, maximum)

    monkeypatch.setattr(store, "_read", record)
    foreign = bundle.snapshot.binding.model_copy(
        update={"scope": bundle.snapshot.profiles.scope.model_copy(update={"tenant_id": "other"})}
    )
    with pytest.raises(ProfileArtifactError):
        load_profile_bundle(directory, foreign)
    assert opened == ["manifest.json"]


def test_loaded_artifacts_are_compatible_with_the_existing_resolver_runner():
    context = snapshot()
    bundle = build(context)

    class ExampleAdapter:
        manifest = manifest(context)

        async def resolve(self, request, supplied_snapshot):
            assert supplied_snapshot.binding == bundle.snapshot.binding
            assert bundle.artifact.by_category["sneakers"].evidence_kind == "names_only"
            return prediction(request, supplied_snapshot, self.manifest.identity)

    async def exercise():
        runner = CategoryResolverRunner(ExampleAdapter())
        result = await runner.resolve(
            claims(), CategoryQuery(text="کتونی"), bundle.snapshot.binding, bundle.snapshot
        )
        assert result.status == "predicted"
        assert await runner.aclose()

    asyncio.run(exercise())


def test_product_receipt_hashes_are_scoped_to_tenant_and_generation():
    context = snapshot()
    first = product(context, "p")
    changed_tenant = first.model_copy(update={"tenant_id": "other"})
    changed_generation = first.model_copy(update={"generation_id": uuid4()})
    assert first.feature_document() != changed_tenant.feature_document()
    assert first.feature_document() != changed_generation.feature_document()


def test_byte_budgets_are_checked_before_parsing_large_content(monkeypatch, tmp_path):
    import search_platform.category_intelligence.profile_store as store
    import search_platform.category_intelligence.profiles as profiles

    bundle = build()
    raw = artifact_bytes(bundle.artifact)
    monkeypatch.setattr(profiles, "MAX_ARTIFACT_BYTES", len(raw) - 1)
    with pytest.raises(ProfileArtifactError, match="budget"):
        load_profile_bytes(
            raw, bundle.snapshot.profiles, bundle.snapshot.taxonomy, bundle.snapshot.binding
        )
    path = tmp_path / "oversized"
    path.write_bytes(b"0123456789")
    with pytest.raises(ProfileArtifactError, match="budget"):
        store._read(path, 4)


def test_interrupted_bundle_write_never_publishes_a_completion_manifest(monkeypatch, tmp_path):
    import search_platform.category_intelligence.profile_store as store

    bundle = build()
    publish = store._publish

    def fail_taxonomy(path, raw):
        if path.name == "taxonomy.json":
            raise OSError("simulated storage failure")
        publish(path, raw)

    monkeypatch.setattr(store, "_publish", fail_taxonomy)
    directory = tmp_path / "partial"
    with pytest.raises(OSError):
        write_profile_bundle(directory, bundle)
    assert not (directory / "manifest.json").exists()
    with pytest.raises(ProfileArtifactError):
        load_profile_bundle(directory, bundle.snapshot.binding)
