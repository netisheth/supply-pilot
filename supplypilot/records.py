"""Validated, read-only inputs for a single product and service day in Dallas time."""

from datetime import date, datetime, time
from pathlib import Path
from typing import Annotated, Literal, Self

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, PositiveInt, model_validator

# The CSV folder sits next to the supplypilot package at the project root.
DATA = Path(__file__).parents[1] / "data"
# The CSVs link rows by ID so renaming a café or supplier leaves its offers intact.
ProductId = Annotated[str, Field(pattern=r"^P[0-9]{3}$")]
CafeId = Annotated[str, Field(pattern=r"^C[0-9]{3}$")]
SupplierId = Annotated[str, Field(pattern=r"^S[0-9]{3}$")]


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)


class Product(Record):
    product_id: ProductId
    product_name: str = Field(min_length=1)
    budget_cents: NonNegativeInt


class Cafe(Record):
    cafe_id: CafeId
    cafe_name: str = Field(min_length=1)


class Demand(Record):
    product_id: ProductId
    cafe_id: CafeId
    demand: NonNegativeInt
    buffer: NonNegativeInt
    # Confirmed deliveries count toward the target but are not on the shelf yet.
    incoming: NonNegativeInt = 0
    incoming_expiring: NonNegativeInt = 0

    @model_validator(mode="after")
    def check_incoming(self) -> Self:
        if self.incoming_expiring > self.incoming:
            raise ValueError("Expiring deliveries exceed incoming units")
        return self


class Lot(Record):
    product_id: ProductId
    cafe_id: CafeId
    lot_id: str = Field(min_length=1)
    quantity: NonNegativeInt
    reserved: NonNegativeInt
    expires_on: date

    @model_validator(mode="after")
    def check_reserved(self) -> Self:
        if self.reserved > self.quantity:
            raise ValueError(f"Reservations exceed stock in lot {self.lot_id}")
        return self


class Route(Record):
    source_cafe_id: CafeId
    destination_cafe_id: CafeId
    capacity: PositiveInt
    fee_cents: NonNegativeInt
    arrival: time

    @model_validator(mode="after")
    def check_route(self) -> Self:
        if self.source_cafe_id == self.destination_cafe_id or self.arrival.tzinfo is not None:
            raise ValueError("A route needs two distinct cafés and a local arrival time")
        return self


class Supplier(Record):
    supplier_id: SupplierId
    supplier_name: str = Field(min_length=1)
    approved: bool


class Offer(Record):
    product_id: ProductId
    supplier_id: SupplierId
    destination_cafe_id: CafeId
    minimum: PositiveInt
    # An offer can enter the catalog with missing terms. The planner checks
    # whether the supplier has guaranteed enough to use it in a plan.
    capacity: NonNegativeInt | None
    unit_cents: NonNegativeInt | None
    fee_cents: NonNegativeInt | None
    arrival: time | None
    expires_on: date       # Last day the food is usable.
    valid_until: datetime  # Deadline for accepting the quote.
    service_level: Literal["standard", "rush"] = "standard"

    @model_validator(mode="after")
    def local_times(self) -> Self:
        if self.valid_until.tzinfo or (self.arrival and self.arrival.tzinfo):
            raise ValueError("Use local Dallas times for quotes")
        return self


class Scenario(Product):
    # Advancing the simulation past midnight must not change the delivery date.
    as_of: datetime = datetime(2026, 12, 24, 15)
    day: date = date(2026, 12, 25)
    cutoff: time = time(8)
    allow_transfers: bool = True
    cafes: tuple[Cafe, ...] = Field(min_length=1)
    demand: tuple[Demand, ...]
    inventory: tuple[Lot, ...]
    suppliers: tuple[Supplier, ...]
    offers: tuple[Offer, ...]
    routes: tuple[Route, ...]

    def at(self, now: datetime) -> Self:
        """Move the Dallas clock forward on a copy, keeping the service day fixed."""
        if now.tzinfo or now < self.as_of:
            raise ValueError("Use a local Dallas time at or after the current time")
        return self.model_copy(update={"as_of": now})

    @property
    def cafe_names(self) -> dict[CafeId, str]:
        return {c.cafe_id: c.cafe_name for c in self.cafes}

    @property
    def supplier_names(self) -> dict[SupplierId, str]:
        return {s.supplier_id: s.supplier_name for s in self.suppliers}

    @model_validator(mode="after")
    def check_inputs(self) -> Self:
        # Each row can be valid on its own and still point to a missing café
        # or duplicate a route. Check those links once the tables are together.
        if self.as_of.tzinfo or self.cutoff.tzinfo:
            raise ValueError("Use local Dallas times for the planning window")
        for name, keys in (
            ("cafe_id", [c.cafe_id for c in self.cafes]),
            ("supplier_id", [s.supplier_id for s in self.suppliers]),
            ("lot", [lot.lot_id for lot in self.inventory]),
            ("route", [(r.source_cafe_id, r.destination_cafe_id) for r in self.routes]),
            ("offer", [(o.supplier_id, o.destination_cafe_id) for o in self.offers]),
        ):
            if len(keys) != len(set(keys)):
                raise ValueError(f"Duplicate {name} for {self.product_id}")

        for row in (*self.demand, *self.inventory, *self.offers):
            if row.product_id != self.product_id:
                raise ValueError(f"Unexpected product_id {row.product_id} in {self.product_id}")

        cafes = {c.cafe_id for c in self.cafes}
        referenced = {r.cafe_id for r in (*self.demand, *self.inventory)}
        referenced.update(r.source_cafe_id for r in self.routes)
        referenced.update(r.destination_cafe_id for r in (*self.routes, *self.offers))
        if unknown := referenced - cafes:
            raise ValueError(f"Unknown cafe_id {sorted(unknown)}")
        if sorted(d.cafe_id for d in self.demand) != sorted(cafes):
            raise ValueError("Each café needs exactly one demand record")
        suppliers = {s.supplier_id for s in self.suppliers}
        if unknown := {o.supplier_id for o in self.offers} - suppliers:
            raise ValueError(f"Unknown supplier_id {sorted(unknown)}")
        return self


def _rows(directory: Path, table: str) -> list[dict]:
    # Empty terms are unknown. Keep an explicit zero for free delivery.
    rows = pd.read_csv(directory / f"{table}.csv", dtype=object, keep_default_na=False)
    return rows.replace("", None).to_dict(orient="records")


def load_scenarios(directory: Path = DATA) -> dict[ProductId, Scenario]:
    """Group the seven CSV inputs by product ID, independent of display names."""
    products = [Product(**row) for row in _rows(directory, "products")]
    ids = {p.product_id for p in products}
    if not ids or len(ids) != len(products):
        raise ValueError("Expected at least one product and no duplicate product_id")

    # Split product-specific rows first. Every product shares the same
    # cafés, routes and supplier directory, but has its own budget.
    tables = {}
    for table in ("demand", "inventory", "offers"):
        by_product = {product_id: [] for product_id in ids}
        for row in _rows(directory, table):
            product_id = row.get("product_id")
            if product_id not in ids:
                raise ValueError(f"Unknown product_id {product_id!r} in {table}")
            by_product[product_id].append(row)
        tables[table] = by_product

    cafes = _rows(directory, "cafes")
    routes = _rows(directory, "routes")
    suppliers = _rows(directory, "suppliers")
    return {
        p.product_id: Scenario(
            **p.model_dump(), cafes=cafes, routes=routes, suppliers=suppliers,
            **{name: rows[p.product_id] for name, rows in tables.items()},
        )
        for p in products
    }
