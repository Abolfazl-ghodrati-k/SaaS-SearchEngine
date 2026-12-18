"""Small evidence-ordered groups followed by one ordinary PIT search-after stream."""

from dataclasses import dataclass, field
from typing import Any

from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.search.candidates import order_before
from search_platform.search.profile import _parse_page, invalid


@dataclass
class MeaningPage:
    categories: tuple[str, ...]
    size: int
    page: int
    promoted: tuple[str, ...] = ()
    after: list[Any] | None = None
    counts: dict[str, int] = field(default_factory=dict, init=False)

    def suggestions(self, labels: dict[str, str]) -> list[dict[str, Any]]:
        if self.page or not labels:
            return []
        return [
            {"category_id": i, "label": labels[i], "count": self.counts[i]}
            for i in self.categories
            if self.counts.get(i) and i in labels
        ]

    @property
    def width(self) -> int:
        return 2 if self.size >= 2 * len(self.categories) else 1

    @property
    def needs_groups(self) -> bool:
        return self.page == 0 or self.page * self.size < len(self.promoted)

    def prepare(self, query: dict[str, Any], boundary: Any, fields: list[str]) -> None:
        if self.page:
            if not isinstance(boundary, list) or len(boundary) != 2:
                raise invalid("INVALID_SEARCH_CURSOR")
            ids, tail = boundary
            if (
                not isinstance(ids, list)
                or len(ids) > self.width * len(self.categories)
                or any(not isinstance(i, str) or not 1 <= len(i) <= 128 for i in ids)
                or len(set(ids)) != len(ids)
                or (
                    tail is not None
                    and (
                        not isinstance(tail, list)
                        or len(tail) != 2
                        or type(tail[0]) not in (int, float)
                        or not isinstance(tail[1], str)
                    )
                )
                or (tail is None) != (self.page * self.size <= len(ids))
            ):
                raise invalid("INVALID_SEARCH_CURSOR")
            self.promoted = tuple(ids)
            self.after = tail
        # Skip previously returned picks in the normal stream only. The
        # aggregation still sees the complete PIT on pages inside the prefix.
        sent = self.promoted[: self.page * self.size]
        if sent:
            query["post_filter"] = {"bool": {"must_not": [{"terms": {"item_id": list(sent)}}]}}
        if not self.needs_groups:
            if self.after is not None:
                query["search_after"] = self.after
            return
        # Aggregations inherit the complete eligibility query, suppression and PIT.
        # The preceding groups may already have selected n * width items.
        # Overfetch just enough to fill this group without repeating any of them.
        for n, category in enumerate(self.categories):
            query.setdefault("aggs", {})[f"meaning_{n}"] = {
                "filter": {"term": {"category_ids": category}},
                "aggs": {
                    "best": {
                        "top_hits": {
                            "size": self.width * (n + 1),
                            "sort": query["sort"],
                            "_source": fields,
                        }
                    }
                },
            }

    def merge(
        self,
        adapter: OpenSearch,
        payload: dict[str, Any],
        body: dict[str, Any],
        tenant: str,
        hits: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], list[Any]]:
        prefix: list[dict[str, Any]] = []
        if self.needs_groups:
            try:
                seen: set[str] = set()
                for n in range(len(self.categories)):
                    limit = self.width * (n + 1)
                    bucket = payload["aggregations"][f"meaning_{n}"]
                    count = bucket["doc_count"]
                    group = _parse_page(
                        adapter,
                        {**payload, "hits": bucket["best"]["hits"]},
                        body,
                        tenant,
                        limit,
                        rich=True,
                    )
                    if (
                        type(count) is not int
                        or count < 0
                        or len(group) != min(count, limit)
                        or any(
                            not order_before(a["order"], b["order"], body["sort"])
                            for a, b in zip(group, group[1:], strict=False)
                        )
                    ):
                        raise ValueError
                    self.counts[self.categories[n]] = count
                    selected = [h for h in group if h["item_id"] not in seen][: self.width]
                    prefix.extend(selected)
                    seen.update(h["item_id"] for h in selected)
                ids = tuple(h["item_id"] for h in prefix)
                if len(set(ids)) != len(ids) or (self.page and ids != self.promoted):
                    raise ValueError
            except (KeyError, TypeError, ValueError) as exc:
                raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID") from exc
            self.promoted = ids
            hits = [h for h in hits if h["item_id"] not in ids]
            prefix = prefix[self.page * self.size :]
        elif any(h["item_id"] in self.promoted for h in hits):
            raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID")
        # Never pass a promoted hit's sort tuple to search_after. Re-read the
        # bounded prefix only when a tiny page ends inside that prefix.
        consumed = self.size - len(prefix)
        tail = hits[consumed - 1]["order"] if 0 < consumed <= len(hits) else None
        return prefix + hits, [list(self.promoted), tail]
