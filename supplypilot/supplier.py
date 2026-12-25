"""Read-only inquiries to local, simulated suppliers."""

from dataclasses import dataclass
from datetime import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from supplypilot.records import CafeId, Offer, ProductId, Scenario, SupplierId
from supplypilot.sourcing import find_suppliers


class Inquiry(BaseModel):
    """Ask for delivery terms on one quoted product at one café."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    product_id: ProductId
    supplier_id: SupplierId
    destination_cafe_id: CafeId
    quantity: int = Field(gt=0)
    requested_fields: list[Literal["arrival", "fee_cents"]] = Field(min_length=1, max_length=2)


# The short exercise uses one tool. The full agent has its own two tools.
INQUIRY_TOOL = {
    "type": "function",
    "function": {
        "name": "ask_supplier",
        "description": "Ask one approved simulated supplier for delivery terms. Read only.",
        "parameters": Inquiry.model_json_schema(),
    },
}


class QuoteRequest(BaseModel):
    """The agent may ask about a delivery. It cannot set a price or promise a time."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    supplier_id: SupplierId
    product_id: ProductId
    destination_cafe_id: CafeId
    service_day: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    quantity: int = Field(gt=0)
    service_level: Literal["standard", "rush"]


@dataclass(frozen=True)
class Availability:
    """Private simulator settings. Never include these in a model request."""

    b_capacity: int = 25
    b_slot: bool = True
    c_rush_slot: bool = True

    def __post_init__(self):
        if type(self.b_capacity) is not int or not 0 <= self.b_capacity <= 25:
            raise ValueError("B's capacity must be a whole number from 0 to 25")
        if type(self.b_slot) is not bool or type(self.c_rush_slot) is not bool:
            raise ValueError("Delivery slots must be true or false")


@dataclass(frozen=True)
class Quote:
    request: QuoteRequest
    status: Literal["full", "partial", "declined", "unconfirmed"]
    offer: Offer | None
    reason: str


def _approved_offer(scenario: Scenario, inquiry: Inquiry | QuoteRequest | Offer) -> Offer:
    # Both inquiry types must match a real catalog entry in this simulation.
    # The product, supplier and destination together identify that entry.
    if inquiry.product_id != scenario.product_id:
        raise ValueError("Product does not match the current scenario")
    if isinstance(inquiry, QuoteRequest) and inquiry.service_day != scenario.day.isoformat():
        raise ValueError("Wrong service day")
    for offer in find_suppliers(scenario):
        if (offer.supplier_id, offer.destination_cafe_id) != (
            inquiry.supplier_id, inquiry.destination_cafe_id
        ):
            continue
        if offer.valid_until <= scenario.as_of or offer.expires_on < scenario.day:
            raise ValueError("The quote or stock has expired")
        return offer
    raise ValueError("No approved offer for this supplier and destination")


def validate_inquiry(scenario: Scenario, inquiry: Inquiry) -> Offer:
    """Notebook 03 asks only about missing fields on an existing offer."""
    if len(set(inquiry.requested_fields)) != len(inquiry.requested_fields):
        raise ValueError("Ask for each field only once")
    offer = _approved_offer(scenario, inquiry)
    if offer.capacity is None or not offer.minimum <= inquiry.quantity <= offer.capacity:
        raise ValueError("Quantity outside the quoted range")
    return offer


def _b_terms(offer: Offer, has_slot: bool) -> dict:
    # Preserve a known fee, even if it is zero.
    return {
        "arrival": (offer.arrival or time(7, 45)) if has_slot else None,
        "fee_cents": 800 if offer.fee_cents is None else offer.fee_cents,
    }


def ask_supplier(scenario: Scenario, inquiry: Inquiry, *, guarantee_arrival: bool = True) -> Offer:
    """Return a validated quote copy. Never change stock, submit orders or use a network."""
    offer = validate_inquiry(scenario, inquiry)
    reply = offer.model_dump()

    # Only the simulator knows B's missing sandwich terms for Dallas.
    if (offer.product_id, offer.supplier_id, offer.destination_cafe_id) == ("P001", "S002", "C001"):
        terms = _b_terms(offer, guarantee_arrival)
        for field, value in terms.items():
            if field in inquiry.requested_fields and reply[field] is None:
                reply[field] = value

    return Offer.model_validate(reply)


def request_supplier_quote(
    scenario: Scenario, request: QuoteRequest, availability: Availability = Availability()
) -> Quote:
    """Simulate one supplier reply. Nothing is reserved or ordered."""
    offer = _approved_offer(scenario, request)
    return _supplier_policy(offer, request, availability)


def _supplier_policy(offer: Offer, request: QuoteRequest, availability: Availability) -> Quote:
    """Apply the same rules when producing a reply and checking returned terms."""
    dallas_sandwiches = offer.product_id == "P001" and offer.destination_cafe_id == "C001"
    if request.quantity < offer.minimum:
        return Quote(request, "declined", None, "Below the minimum quantity")
    if offer.capacity is None or offer.unit_cents is None:
        return Quote(request, "unconfirmed", None, "Missing capacity or price")

    if request.service_level == "rush":
        if not dallas_sandwiches or offer.supplier_id != "S003":
            return Quote(request, "declined", None, "No rush service")
        if not availability.c_rush_slot or offer.capacity < 10:
            return Quote(request, "declined", None, "No rush slot for 10 units")
        # C offers a fixed batch. The rush fee replaces the standard fee.
        offer = Offer.model_validate(offer.model_dump() | {
            "service_level": "rush", "minimum": 10, "capacity": 10,
            "arrival": time(7, 55), "fee_cents": 1_000,
        })
    elif offer.service_level != "standard":
        return Quote(request, "declined", None, "Standard terms are no longer in this snapshot")
    elif dallas_sandwiches and offer.supplier_id == "S002":
        # B may have fewer sandwiches than advertised. The agent learns
        # about that limit only when the simulator answers.
        units = min(request.quantity, offer.capacity, availability.b_capacity)
        if units < offer.minimum:
            return Quote(request, "declined", None, "Insufficient stock")
        terms = _b_terms(offer, availability.b_slot)
        offer = Offer.model_validate(offer.model_dump() | terms | {"capacity": units})
    elif request.quantity > offer.capacity:
        return Quote(request, "declined", None, "Above the catalog limit")

    if offer.arrival is None or offer.fee_cents is None:
        return Quote(request, "unconfirmed", offer, "Delivery terms are not guaranteed")
    if offer.capacity < request.quantity:
        return Quote(request, "partial", offer, f"Only {offer.capacity} units available")
    return Quote(request, "full", offer, "")


def replace_offer(scenario: Scenario, offer: Offer) -> Scenario:
    """Replace one approved offer on a copy. Never add a second delivery option."""
    original = _approved_offer(scenario, offer)
    offers = [offer if row == original else row for row in scenario.offers]
    return Scenario.model_validate(scenario.model_dump() | {"offers": offers})


def apply_quote(scenario: Scenario, quote: Quote) -> Scenario:
    """Check the reply before putting it in the planner's working copy."""
    request = quote.request
    original = _approved_offer(scenario, request)
    if quote.status == "declined":
        # No stock or slot invalidates a previous quote for the same service.
        # A refusal to expedite does not cancel a standard offer.
        if (original.service_level == request.service_level and original.capacity is not None
                and original.minimum <= request.quantity <= original.capacity):
            return replace_offer(scenario, original.model_copy(update={"capacity": 0}))
        return scenario
    reply = quote.offer
    if quote.status == "unconfirmed" and reply is None:
        if original.service_level != request.service_level:
            return scenario
        # A timeout gives us no guarantee, even if a previous quote had one.
        return replace_offer(scenario, original.model_copy(update={"arrival": None}))

    if reply is None or reply.capacity is None:
        raise ValueError("Expected a quote with a quantity")
    # B can report lower stock or no slot. Everything else must follow the policy.
    reported = Availability()
    if request.product_id == "P001" and request.supplier_id == "S002":
        reported = Availability(b_capacity=reply.capacity, b_slot=reply.arrival is not None)
    expected = _supplier_policy(original, request, reported)
    if quote.status != expected.status or reply != expected.offer:
        raise ValueError("Reply does not match the request and supplier terms")
    return replace_offer(scenario, reply)


def refresh_availability(scenario: Scenario, availability: Availability) -> Scenario:
    """Recheck quoted units and slots. Never expand a quote or reveal hidden terms."""
    if scenario.product_id != "P001":
        return scenario
    data = scenario.model_dump()
    for offer in data["offers"]:
        if offer["destination_cafe_id"] != "C001" or offer["arrival"] is None:
            continue
        if offer["supplier_id"] == "S002" and offer["fee_cents"] is not None:
            if offer["capacity"] is not None:
                offer["capacity"] = min(offer["capacity"], availability.b_capacity)
            if not availability.b_slot:
                offer["arrival"] = None
        if offer["supplier_id"] == "S003" and offer["service_level"] == "rush":
            if not availability.c_rush_slot:
                offer["arrival"] = None
    return Scenario.model_validate(data)
