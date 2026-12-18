# Gemini review of resolver revision 11c

## Digikala replay completed on December 18

Gemini verified both digests below and repeated each decision twice on the
rebuilt 50,000-product profile. The replay passed the repeatability check.
Only one of the three queries qualified for category priority.

| Query | Decision | Evidence for the formal spelling |
|---|---|---|
| `زعفرون` | Matched `rural goods > مواد غذایی > ادویه و چاشنی ارگانیک` | All 13 starts in one category |
| `گلدون` | Abstained (`no_evidence`) | 30 starts across ten categories, at most six per category |
| `ریمیل ضد آب` | Abstained (`no_evidence`) | 17 mascara, three eyebrow mascara and one eye accessory start |

This measured prediction only. No live search or page-quality evaluation ran.
The earlier review instructions and hashes below are historical. The prediction
guide was updated after confirmation.

### Replay procedure

Use the supplied `STEP3_BUNDLE` directory. Verify `catalog/profiles.json`
against SHA-256 `fc286bb4188165069873f7a2609605305465caf5d19d1aa88d753a304b834e7a`.
Use the binding in `summary.json` and the existing profile loader. Confirm
the resolver identity is `sha256:ce02d7ee3bcf7ba7659882ca62d08f1e7235bce345d91184c3ac7a62d0a799ec`.

Use the offline `capture_predictions` pattern in
`qualification/relevance/p5_evaluation/compound_replay.py` with only
`گلدون`, `زعفرون` and `ریمیل ضد آب`. Report the status, reason, category paths,
ranking eligibility and repeatability for each. Check the first-position
counts and title diversity for the formal words, especially the competing
`ریمل ابرو` branch. Distinguish conservative abstentions from defects.
Return a verdict on this replay. Leave live services off, preserve the
frozen benchmark and make no workspace edits.

## Completed offline review

Review the local candidate in the current SaasSearchEngine workspace. The
Phase 5 files are uncommitted, including the resolver. Use the working tree.
Do not reset, stage, commit, edit source, enable services or change feature flags.
Return your findings and a decision to the caller.

## Identity

Base HEAD `ca95a934642b94f034abd6f37806ac7c4ad9707d`. Verify these SHA-256
values before and after the checks. Report a mismatch and stop if they differ.

```text
d9682540263167bf35aae9201b8f0abd5b242b1e57eb6230799b8424eab13e10  src/search_platform/category_intelligence/lexical_resolver.py
0497503ba413de7fac9c20387b7a6fb877578f9d1903f994e9eda54b20296197  tests/test_category_title_corrections.py
f1b70ec73f4f947cf45d934a6064a1ddbcb9f3d2f4d800d4462bb64d31455a1c  docs/p5/QUERY_CATEGORY_PREDICTION.md
```

## Scope

Recheck the CHANGES REQUESTED decision on revision 11b first.

- Confirm that six primary mascara starts and two eyebrow mascara starts meet
  the unchanged 75% threshold. Five versus two must abstain on the misspelling.
  Ten versus three must also abstain because both branches recur.
- Confirm that a reviewed alias for `گلدان` in `باغبانی` with an empty
  `گلدان سفالی` sibling leaves the literal query ambiguous and the colloquial
  spelling uncorrected. Check that the exact-label exception requires a
  coherent product rule and that a nonconflicting alias remains usable.

Retain the two earlier regression checks.

1. A trailing `گلدون` retained in title unigrams must block spelling correction
   even after 140 more frequent words displace it from the 128-term list.
   Check tenant isolation and the index budget for the new lookup.
2. With no exact label or alias, `گلدان سفالی` in a different branch with
   zero or two products must block correction into `باغبانی`. Verify that
   an exact `ریمل` label still permits `ریمیل ضد آب` with a sparse
   `ریمل ابرو` branch. Check that competing title evidence still blocks it.

Review the algorithm revision, _spelling and its call site. Check that the new
title-based fallback handles گلدون, زعفرون and ریمیل ضد آب conservatively.
Look for false positives, ambiguity, fixed expressions, budget bypass,
cross-tenant evidence, conflicts with brands and explicit constraints, and
any change to retrieval or replay. Verify that known terms and existing
spelling rules remain protected. Consider cases beyond the provided tests.

## Focused checks from repository root

```bash
sha256sum src/search_platform/category_intelligence/lexical_resolver.py tests/test_category_title_corrections.py docs/p5/QUERY_CATEGORY_PREDICTION.md
.venv/bin/ruff check src/search_platform/category_intelligence/lexical_resolver.py tests/test_category_title_corrections.py
.venv/bin/ruff format --check src/search_platform/category_intelligence/lexical_resolver.py tests/test_category_title_corrections.py
.venv/bin/mypy --strict src/search_platform/category_intelligence/lexical_resolver.py
.venv/bin/python -m pytest -q -rs tests/test_category_title_corrections.py tests/test_category_lexical_resolver.py tests/test_category_discovery.py tests/test_category_compounds.py tests/test_category_brands.py tests/test_category_optimization.py tests/test_category_ranking.py
git diff --check
```

Repeat the prior broader offline category suite including the Step 9 archive
check. Keep live-service checks disabled. If a verified local schema 1.3 Digikala
bundle is already available, also replay only the three target queries and
report decisions separately. Preserve the frozen Step 9 results. Do not
claim a retrieval gain from a category prediction.

Report the candidate hash, commands, counts, skips, failures and review
findings. Give an explicit CONFIRMED, CHANGES REQUESTED or BLOCKED decision
for this prediction change. List any unavailable optional evidence.
