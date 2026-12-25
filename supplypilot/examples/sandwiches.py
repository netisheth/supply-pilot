"""Hand calculation for the Dallas sandwich example, independent of the CSV planner."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import time

from pydantic import BaseModel, NonNegativeInt, validate_call


class CafeStock(BaseModel, strict=True, frozen=True):
    """The example assumes usable stock, no reservations and no incoming orders."""

    on_hand: NonNegativeInt
    demand: NonNegativeInt
    buffer: NonNegativeInt

    @property
    def surplus(self) -> int:
        return max(0, self.on_hand - self.demand - self.buffer)


@dataclass(frozen=True)
class Position:
    gap: int
    transferable: int

    @property
    def to_buy(self) -> int:
        return self.gap - self.transferable


def get_inventory_position(stock: Mapping[str, CafeStock], destination_cafe_id: str) -> Position:
    """Size one café's need without reserving or moving anyone's stock."""
    cafe = stock[destination_cafe_id]
    gap = max(0, cafe.demand + cafe.buffer - cafe.on_hand)
    spare = sum(other.surplus for cafe_id, other in stock.items() if cafe_id != destination_cafe_id)
    return Position(gap, min(gap, spare))


# Keep the hand calculation independent of the CSV planner so we can
# check its answer against a small example in sandwiches and cents.
DALLAS = CafeStock(on_hand=20, demand=120, buffer=5)
PLANO = CafeStock(on_hand=55, demand=30, buffer=5)
ALLEN = CafeStock(on_hand=50, demand=45, buffer=5)
BUDGET_CENTS = 24_000


@dataclass(frozen=True)
class DallasEstimate:
    position: Position
    from_a: int
    from_b: int
    spend_cents: int

    @property
    def uncovered(self) -> int:
        return self.position.to_buy - self.from_a - self.from_b

    @property
    def remaining_budget_cents(self) -> int:
        return BUDGET_CENTS - self.spend_cents


@validate_call(config={"strict": True})
def dallas_example(
    *, b_arrival: time | None = None, b_fee_cents: NonNegativeInt | None = None
) -> DallasEstimate:
    """Price the page 1 example only. Arrival times are tomorrow in Dallas."""
    stock = {"C001": DALLAS, "C002": PLANO, "C003": ALLEN}
    position = get_inventory_position(stock, "C001")
    # Plano is the only donor in this example. Charge one transfer fee.
    transfer_fee = 600 if position.transferable else 0
    from_a = min(60, position.to_buy)
    spend = transfer_fee + from_a * 200

    from_b = 0
    if b_arrival is not None and b_arrival.tzinfo is not None:
        raise ValueError("Enter the local Dallas delivery time without a time zone.")
    # A fee of zero means free delivery. Only None means the fee is missing.
    if b_arrival is not None and b_arrival <= time(8) and b_fee_cents is not None:
        quantity = min(25, position.to_buy - from_a)
        cost = quantity * 250 + b_fee_cents
        if quantity and spend + cost <= BUDGET_CENTS:
            from_b = quantity
            spend += cost

    return DallasEstimate(position, from_a, from_b, spend)
