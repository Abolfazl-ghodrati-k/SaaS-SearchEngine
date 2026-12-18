"""Integrity checks for the Step 9 archived comparison."""

import pytest

from qualification.relevance.p5_evaluation.step9 import category, evaluate, ranking


def test_abstention_target_still_counts_a_supported_mix_as_an_error():
    assert category(["a", "b"], ["a"], [], True) == "error"
    assert category([], [], [], True) == "fallback"
    assert category(["a"], [], ["a"], False) == "family"


def test_relevance_requires_a_unique_fully_judged_page():
    assert ranking(["a"], {"a": 3})["p10"] == 0.1
    assert ranking([], {"a": 0})["ndcg10"] is None
    for ids in (["a", "a"], ["a", "b"]):
        with pytest.raises(ValueError):
            ranking(ids, {"a": 3})


def test_step9_archive_recomputes_frozen_and_new_splits_separately():
    report = evaluate()
    assert report["all"]["n"] == report["dev"]["n"] + report["test"]["n"] == 321
    assert report["all"]["new_grades"] == 319
    assert report["all"]["accepted"] == 151
    assert report["all"]["error"] == 6
    assert report["fresh"]["n"] == 24
    assert report["fresh"]["new_grades"] == 263
