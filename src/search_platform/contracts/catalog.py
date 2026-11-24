"""Closed generic catalog families; prices and inventory remain independent."""

from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

OpaqueId = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[^\x00-\x1f\x7f]+$")]
Revision = Annotated[int, Field(strict=True, ge=0, le=9223372036854775807)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


Kind = Literal["brand", "model", "taxonomy", "category", "group", "offer", "inventory"]


class Reference(Contract):
    id: OpaqueId
    incarnation: UUID


class Brand(Contract):
    type: Literal["brand"] = "brand"
    name: Annotated[str, Field(min_length=1, max_length=256)]
    aliases: Annotated[list[OpaqueId], Field(max_length=16)] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )

    @model_validator(mode="after")
    def explicit_aliases(self) -> "Brand":
        if len(set(self.aliases)) != len(self.aliases):
            raise ValueError("Brand aliases must be unique")
        try:
            for value in self.aliases:
                value.encode("utf-8")
        except UnicodeError as exc:
            raise ValueError("Brand aliases must be valid Unicode") from exc
        return self


class Model(Contract):
    type: Literal["model"] = "model"
    name: Annotated[str, Field(min_length=1, max_length=256)]
    brand: Reference


class Taxonomy(Contract):
    type: Literal["taxonomy"] = "taxonomy"
    name: Annotated[str, Field(min_length=1, max_length=256)]


class Category(Contract):
    type: Literal["category"] = "category"
    name: Annotated[str, Field(min_length=1, max_length=256)]
    taxonomy: Reference
    parent: Reference | None = None


class Group(Contract):
    type: Literal["group"] = "group"
    name: Annotated[str, Field(min_length=1, max_length=256)]


class Inventory(Contract):
    type: Literal["inventory"] = "inventory"
    seller_id: OpaqueId
    stock_state: Literal["in_stock", "out_of_stock", "unknown"]
    quantity: Annotated[str, Field(pattern=r"^(0|[1-9][0-9]{0,17})(\.[0-9]{1,6})?$")] | None = None
    unit: OpaqueId | None = None
    verified_until: AwareDatetime

    @model_validator(mode="after")
    def quantity_consistency(self) -> "Inventory":
        if (self.quantity is None) != (self.unit is None):
            raise ValueError("quantity and unit must be supplied together")
        if (
            self.quantity is not None
            and self.stock_state == "in_stock"
            and Decimal(self.quantity) <= 0
        ):
            raise ValueError("in_stock cannot claim zero quantity")
        return self


class CategoricalAttribute(Contract):
    key: OpaqueId
    kind: Literal["categorical"] = "categorical"
    value_ids: Annotated[list[OpaqueId], Field(min_length=1, max_length=16)]
    labels: Annotated[list[str], Field(max_length=16)] = Field(default_factory=list)


class NumericAttribute(Contract):
    key: OpaqueId
    kind: Literal["numeric"] = "numeric"
    numeric_scaled: Annotated[int, Field(strict=True, ge=-9007199254740991, le=9007199254740991)]
    numeric_scale: Annotated[int, Field(strict=True, ge=0, le=6)]
    unit: OpaqueId


class BooleanAttribute(Contract):
    key: OpaqueId
    kind: Literal["boolean"] = "boolean"
    boolean_value: Annotated[bool, Field(strict=True)]


class TextAttribute(Contract):
    key: OpaqueId
    kind: Literal["text"] = "text"
    text: Annotated[str, Field(min_length=1, max_length=1024)]


Attribute = Annotated[
    CategoricalAttribute | NumericAttribute | BooleanAttribute | TextAttribute,
    Field(discriminator="kind"),
]


class RankingSignals(Contract):
    feature_revision: OpaqueId
    views: Annotated[int, Field(strict=True, ge=0, le=9007199254740991)] | None = None
    sales: Annotated[int, Field(strict=True, ge=0, le=9007199254740991)] | None = None
    popularity: Annotated[int, Field(strict=True, ge=0, le=9007199254740991)] | None = None
    business_score: Annotated[int, Field(strict=True, ge=0, le=9007199254740991)] | None = None


class Offer(Contract):
    type: Literal["offer"] = "offer"
    item: Reference
    inventory: Reference | None = None
    seller_id: OpaqueId
    market: OpaqueId
    condition: Literal["new", "used", "refurbished"] = "new"
    price_amount: Annotated[int, Field(strict=True, ge=0, le=9007199254740991)]
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
    amount_scale: Annotated[int, Field(strict=True, ge=0, le=6)]
    eligible: Annotated[bool, Field(strict=True)] = True
    valid_until: AwareDatetime
    delivery_days: Annotated[int, Field(strict=True, ge=0, le=365)] | None = None
    discount_amount: Annotated[int, Field(strict=True, ge=0, le=9007199254740991)] = 0
    discount_bps: Annotated[int, Field(strict=True, ge=0, le=10000)] = 0
    delivery_minutes: Annotated[int, Field(strict=True, ge=0, le=525600)] | None = None
    payment_methods: Annotated[list[Literal["card", "cash", "pay_later"]], Field(max_length=8)] = (
        Field(default_factory=list)
    )
    delivery_methods: Annotated[
        list[Literal["shipping", "pickup", "courier"]], Field(max_length=8)
    ] = Field(default_factory=list)
    service_area_ids: Annotated[list[OpaqueId], Field(max_length=32)] = Field(default_factory=list)
    commercial_valid_from: AwareDatetime | None = None
    commercial_verified_until: AwareDatetime | None = None


Payload = Annotated[
    Brand | Model | Taxonomy | Category | Group | Offer | Inventory, Field(discriminator="type")
]
MODELS: dict[str, type[Contract]] = {
    "brand": Brand,
    "model": Model,
    "taxonomy": Taxonomy,
    "category": Category,
    "group": Group,
    "offer": Offer,
    "inventory": Inventory,
}
REFERENCES: dict[str, dict[str, str]] = {
    "model": {"brand": "brand"},
    "category": {"taxonomy": "taxonomy", "parent": "category"},
    "offer": {"item": "item", "inventory": "inventory"},
}


class ItemCatalog(Contract):
    description: Annotated[str, Field(max_length=8192)] | None = None
    identifiers: Annotated[list[OpaqueId], Field(max_length=16)] = Field(default_factory=list)
    attributes: Annotated[list[Attribute], Field(max_length=64)] = Field(default_factory=list)
    ranking: RankingSignals | None = None
    created_at: AwareDatetime | None = None
    brand: Reference | None = None
    model: Reference | None = None
    group: Reference | None = None
    categories: Annotated[list[Reference], Field(max_length=32)] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_categories(self) -> "ItemCatalog":
        if len({a.key for a in self.attributes}) != len(self.attributes) or len(
            set(self.identifiers)
        ) != len(self.identifiers):
            raise ValueError("attribute keys and identifiers must be unique")
        if len({r.id for r in self.categories}) != len(self.categories):
            raise ValueError("category references must be unique")
        return self


class CatalogMutation(Contract):
    event_id: OpaqueId
    source_id: OpaqueId
    entity_type: Kind
    entity_id: OpaqueId
    operation: Literal["create", "replace", "patch", "delete", "recreate", "set_visibility"]
    incarnation: UUID | None = None
    expected_head_revision: Revision
    authority_generation: Annotated[int, Field(strict=True, ge=1)]
    scope_epoch: Annotated[int, Field(strict=True, ge=1)]
    mode: Literal["platform_cas", "native"] = "platform_cas"
    source_version: Revision | None = None
    payload: Payload | None = None
    changes: dict[str, Any] | None = None
    field_mask: Annotated[list[str], Field(min_length=1, max_length=16)] | None = None
    active: Annotated[bool, Field(strict=True)] | None = None

    @model_validator(mode="after")
    def shape(self) -> "CatalogMutation":
        full = self.operation in ("create", "replace", "recreate")
        if full != (self.payload is not None) or (
            self.payload is not None and self.payload.type != self.entity_type
        ):
            raise ValueError("operation needs its exact typed family payload")
        if (self.operation == "patch") != (
            self.changes is not None and self.field_mask is not None
        ):
            raise ValueError("patch needs changes and field_mask")
        if self.field_mask is not None and (
            len(set(self.field_mask)) != len(self.field_mask)
            or set(self.field_mask) != set(self.changes or {})
            or "type" in self.field_mask
        ):
            raise ValueError("field_mask must exactly name patch fields")
        if (self.operation == "set_visibility") != (self.active is not None):
            raise ValueError("visibility requires active")
        if (self.operation == "create") != (self.incarnation is None):
            raise ValueError("existing identities need their incarnation")
        if (self.mode == "native") != (self.source_version is not None):
            raise ValueError("native ordering needs source_version")
        return self
