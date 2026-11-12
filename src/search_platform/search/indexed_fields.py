"""Source leaves consumed by indexed serving, independent of engine query fields.

Canonical verification and projection proofs deliberately keep their full source
contracts. Source filtering must retain every offer and every value of a selected
leaf: the Python winner is chosen from the entire qualifying offer set.
"""

from search_platform.contracts.lexical_registry import CompiledLexicalRegistry
from search_platform.contracts.profile_search import ProfileSearchRequest


def hit_fields(artifact: CompiledLexicalRegistry, request: ProfileSearchRequest) -> list[str]:
    fields = [
        "tenant_id",
        "item_id",
        "incarnation",
        "canonical_revision",
        "projection_revision",
        "projection_hash",
        "title",
    ]
    if not artifact.index_contract.schema_version.startswith("catalog-index-"):
        return fields
    if request.grouping == "canonical_group":
        fields.append("group_key")
    # Selection runs even for root-only searches. Its default is offer-ID order,
    # not cheapest price. Currency/scale are read only when explicitly requested.
    offers = {"offer_id", "eligible", "valid_until"}
    if request.currency is not None:
        offers.add("currency")
    if request.amount_scale is not None:
        offers.add("amount_scale")
    if artifact.index_contract.schema_version == "catalog-index-v2":
        offers.update(("commercial_verified_until", "commercial_valid_from"))
    filters = {field.name: field.path for field in artifact.filter_contract}
    for predicate in request.filters:
        path = filters[predicate.field]
        if path.startswith("offers."):
            offers.add(path[7:])
            if path == "offers.stock_state" and predicate.operator != "exists":
                offers.add("stock_verified_until")
    if request.sort is not None:
        definition = next(
            field for field in artifact.sort_contract.fields if field.name == request.sort.field
        )
        if definition.path.startswith("offers."):
            offers.add(definition.path[7:])
    return fields + ["offers." + leaf for leaf in sorted(offers)]
