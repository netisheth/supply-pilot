from datetime import time

import pytest
from pydantic import ValidationError

from supplypilot.examples.sandwiches import (
    ALLEN, DALLAS, PLANO, CafeStock, dallas_example, get_inventory_position,
)


def test_dallas_example_with_confirmed_quote():
    estimate = dallas_example(b_arrival=time(7, 45), b_fee_cents=800)
    assert (PLANO.surplus, ALLEN.surplus) == (20, 0)
    assert estimate.position.gap == 105
    assert estimate.position.transferable == 20
    assert estimate.position.to_buy == 85
    assert (estimate.from_a, estimate.from_b, estimate.uncovered) == (60, 25, 0)
    assert estimate.spend_cents == 600 + 12_000 + 6_250 + 800 == 19_650
    assert estimate.remaining_budget_cents == 4_350
    assert (DALLAS.on_hand, PLANO.on_hand, ALLEN.on_hand) == (20, 55, 50)


@pytest.mark.parametrize(
    "arrival, fee",
    [(None, None), (None, 800), (time(7, 45), None), (time(8, 1), 800), (time(8), 5_151)],
)
def test_missing_late_or_over_budget_quote_leaves_25_uncovered(arrival, fee):
    estimate = dallas_example(b_arrival=arrival, b_fee_cents=fee)
    assert estimate.from_b == 0
    assert estimate.uncovered == 25
    assert estimate.spend_cents == 12_600


@pytest.mark.parametrize("fee", [0, 5_150])
def test_delivery_at_cutoff_with_free_delivery_or_exact_budget(fee):
    estimate = dallas_example(b_arrival=time(8), b_fee_cents=fee)
    assert estimate.uncovered == 0
    assert estimate.remaining_budget_cents == 5_150 - fee


@pytest.mark.parametrize("on_hand, gap", [(120, 5), (125, 0), (140, 0)])
def test_transfer_cannot_exceed_destination_gap(on_hand, gap):
    stock = {"C001": CafeStock(on_hand=on_hand, demand=120, buffer=5), "C002": PLANO}
    position = get_inventory_position(stock, "C001")
    assert position.gap == position.transferable == gap
    assert position.to_buy == 0


def test_protect_other_cafes_even_when_dallas_has_a_shortage():
    stock = {"C001": DALLAS, "C003": ALLEN}
    position = get_inventory_position(stock, "C001")
    assert position.transferable == 0
    assert position.to_buy == 105


@pytest.mark.parametrize("on_hand", [-1, 1.5, True])
def test_reject_invalid_counts(on_hand):
    with pytest.raises(ValidationError):
        CafeStock(on_hand=on_hand, demand=10, buffer=5)


def test_reject_negative_delivery_fee():
    with pytest.raises(ValidationError):
        dallas_example(b_arrival=time(7, 45), b_fee_cents=-1)
