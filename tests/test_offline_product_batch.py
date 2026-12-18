"""Private batch publication and failure atomicity, including disjoint sources."""

import hashlib
import json

import pytest
from pydantic import ValidationError
from test_category_lexical_resolver import catalog
from test_category_profiles import product
from test_offline_product_suggestions import examples

from qualification.product_intelligence.batch import products, run
from search_platform.category_intelligence.profile_store import write_profile_bundle
from search_platform.product_intelligence.suggestions import ProductSuggestion


def write_rows(path, rows):
    path.write_text("".join(p.model_dump_json() + "\n" for p in rows))
    return path


def test_private_batch_has_separate_review_output_and_preserves_input(tmp_path):
    b = catalog()
    folder = tmp_path / "profiles"
    write_profile_bundle(folder, b)
    s = b.snapshot
    training = write_rows(tmp_path / "training", examples(s))
    items = write_rows(
        tmp_path / "items",
        [
            product(s, "a", "کتانی راحتی پیاده روی", ()),
            product(s, "b", "کتانی راحتی پیاده روی", ("coffee",)),
            product(s, "c", "کتانی راحتی پیاده روی", ("sneakers",)),
            product(s, "d", "نامفهوم", ()),
        ],
    )
    before = (training.read_bytes(), items.read_bytes())
    output = tmp_path / "out"
    result = run(folder, s.binding, items, output, training=training)
    assert json.loads((output / "manifest.json").read_bytes()) == result
    assert result["actions"] == {"suggest": 1, "review": 1, "consistent": 1, "abstain": 1}
    records = output / "suggestions.jsonl"
    assert result["suggestions_sha256"] == hashlib.sha256(records.read_bytes()).hexdigest()
    assert all(f.stat().st_mode & 0o077 == 0 for f in [output, records, output / "manifest.json"])
    assert [
        ProductSuggestion.model_validate_json(line).item_id
        for line in records.read_bytes().splitlines()
    ] == ["a", "b", "c", "d"]
    assert before == (training.read_bytes(), items.read_bytes())
    with pytest.raises(FileExistsError):
        run(folder, s.binding, items, output)
    assert run(folder, s.binding, items, tmp_path / "repeat", training=training) == result


def test_publication_requires_all_items_and_the_pinned_binding(tmp_path):
    b = catalog()
    folder = tmp_path / "profiles"
    write_profile_bundle(folder, b)
    item = product(b.snapshot, "a", "کتانی", ())
    for i, invalid in enumerate(
        (item, item.model_copy(update={"tenant_id": "other"}), examples(b.snapshot)[0])
    ):
        items = write_rows(tmp_path / "items", [item, invalid])
        training = write_rows(tmp_path / "training", examples(b.snapshot))
        output = tmp_path / f"out-{i}"
        with pytest.raises(ValueError):
            run(folder, b.snapshot.binding, items, output, training=training)
        assert not list(output.iterdir())
    with pytest.raises(ValueError):
        run(folder, catalog("other").snapshot.binding, items, tmp_path / "foreign")
    assert not (tmp_path / "foreign").exists()


@pytest.mark.parametrize("data", [b"", b"{}", b"a" * 131073])
def test_bad_files_are_rejected(tmp_path, data):
    items = tmp_path / "items"
    items.write_bytes(data)
    with pytest.raises((ValueError, ValidationError)):
        list(products(items))
