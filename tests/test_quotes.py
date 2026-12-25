from dataclasses import replace
from datetime import datetime, time

import pytest
from pydantic import ValidationError

from supplypilot.records import Scenario, load_scenarios
from supplypilot.sourcing import compare_sourcing_plans
from supplypilot.supplier import (
    Availability, Quote, QuoteRequest, apply_quote, refresh_availability, request_supplier_quote,
)


@pytest.fixture(scope="module")
def sandwiches():
    return load_scenarios()["P001"]


def inquiry(supplier="S002", quantity=25, level="standard", **changes):
    fields = dict(supplier_id=supplier, product_id="P001", destination_cafe_id="C001",
                  service_day="2026-12-25", quantity=quantity, service_level=level)
    return QuoteRequest.model_validate(fields | changes)


@pytest.mark.parametrize("changes", [
    {"quantity": "10"}, {"quantity": True}, {"quantity": 0}, {"quantity": 2.5},
    {"service_day": "tomorrow"}, {"level": "express"}, {"fee_cents": 0},
])
def test_agent_cannot_invent_terms(changes):
    with pytest.raises(ValidationError):
        inquiry(**changes)


@pytest.mark.parametrize("changes", [
    {"b_capacity": -1}, {"b_capacity": 26}, {"b_capacity": True},
    {"b_slot": "no"}, {"c_rush_slot": 0},
])
def test_only_valid_private_conditions(changes):
    with pytest.raises(ValueError):
        Availability(**changes)


@pytest.mark.parametrize("changes", [
    {"supplier": "S004"}, {"product_id": "P002"}, {"destination_cafe_id": "C002"},
    {"service_day": "2026-12-26"},
])
def test_requires_a_matching_offer_and_service_day(sandwiches, changes):
    with pytest.raises(ValueError):
        request_supplier_quote(sandwiches, inquiry(**changes))


def test_approval_and_expiry_checked_again_before_applying(sandwiches):
    quote = request_supplier_quote(sandwiches, inquiry())
    data = sandwiches.model_dump()
    next(s for s in data["suppliers"] if s["supplier_id"] == "S002")["approved"] = False
    for invalid in (Scenario(**data), sandwiches.at(datetime(2026, 12, 24, 19, 30))):
        with pytest.raises(ValueError):
            request_supplier_quote(invalid, inquiry())
        with pytest.raises(ValueError):
            apply_quote(invalid, quote)


def test_a_keeps_catalog_terms(sandwiches):
    quote = request_supplier_quote(sandwiches, inquiry("S001", 60))
    assert quote.status == "full"
    assert (quote.offer.unit_cents, quote.offer.fee_cents, quote.offer.arrival) == (200, 0, time(7, 15))
    assert apply_quote(sandwiches, quote) == sandwiches


@pytest.mark.parametrize("request_args", [
    ("S001", 61), ("S001", 1, "rush"), ("S002", 25, "rush"),
    ("S003", 9), ("S003", 9, "rush"), ("S003", 41),
])
def test_declines_never_add_supply(sandwiches, request_args):
    quote = request_supplier_quote(sandwiches, inquiry(*request_args))
    assert quote.status == "declined" and quote.reason
    assert apply_quote(sandwiches, quote) == sandwiches


@pytest.mark.parametrize("quantity, available, status, units", [
    (25, 25, "full", 25), (25, 15, "partial", 15), (8, 15, "full", 8),
])
def test_b_offers_only_the_requested_available_units(sandwiches, quantity, available, status, units):
    request = inquiry(quantity=quantity)
    settings = Availability(b_capacity=available)
    assert refresh_availability(sandwiches, settings) == sandwiches
    quote = request_supplier_quote(sandwiches, request, settings)
    assert quote == request_supplier_quote(sandwiches, request, settings)
    assert (quote.status, quote.offer.capacity) == (status, units)
    assert (quote.offer.unit_cents, quote.offer.fee_cents, quote.offer.arrival) == (250, 800, time(7, 45))
    updated = apply_quote(sandwiches, quote)
    assert updated.inventory == sandwiches.inventory
    assert next(o for o in sandwiches.offers if o.supplier_id == "S002").arrival is None
    assert refresh_availability(updated, Availability()) == updated


def test_b_needs_stock_and_guaranteed_arrival(sandwiches):
    for settings, status in [(Availability(0), "declined"), (Availability(b_slot=False), "unconfirmed")]:
        quote = request_supplier_quote(sandwiches, inquiry(), settings)
        assert quote.status == status and quote.reason
        if status == "unconfirmed":
            assert quote.offer.fee_cents == 800 and quote.offer.arrival is None
        updated = apply_quote(sandwiches, quote)
        assert compare_sourcing_plans(updated).best.score.spend_cents == 12_600


def test_c_rush_replaces_standard_never_stacks(sandwiches):
    standard = request_supplier_quote(sandwiches, inquiry("S003", 40))
    assert (standard.offer.fee_cents, standard.offer.arrival) == (400, time(8, 15))
    request = inquiry("S003", 10, "rush")
    decline = request_supplier_quote(sandwiches, request, Availability(c_rush_slot=False))
    assert decline.status == "declined" and apply_quote(sandwiches, decline) == sandwiches
    rush = request_supplier_quote(sandwiches, request)
    assert rush.status == "full"
    assert (rush.offer.minimum, rush.offer.capacity, rush.offer.unit_cents) == (10, 10, 175)
    assert (rush.offer.arrival, rush.offer.fee_cents) == (time(7, 55), 1_000)
    updated = apply_quote(sandwiches, rush)
    assert [o for o in updated.offers if o.supplier_id == "S003"] == [rush.offer]
    assert request_supplier_quote(sandwiches, inquiry("S003", 20, "rush")).status == "partial"


def test_refresh_restricts_b_and_c_without_renewing_deadlines(sandwiches):
    b = request_supplier_quote(sandwiches, inquiry())
    c = request_supplier_quote(sandwiches, inquiry("S003", 10, "rush"))
    both = apply_quote(apply_quote(sandwiches, b), c)
    less = refresh_availability(both, Availability(15, c_rush_slot=False))
    terms = {o.supplier_id: o for o in less.offers}
    assert terms["S002"] == b.offer.model_copy(update={"capacity": 15})
    assert terms["S003"] == c.offer.model_copy(update={"arrival": None})
    assert refresh_availability(less, Availability()) == less
    for no_b in [refresh_availability(less, Availability(b_slot=False)),
                 apply_quote(less, Quote(inquiry(), "unconfirmed", None, "Timed out"))]:
        assert compare_sourcing_plans(no_b).best.score.spend_cents == 12_600


@pytest.mark.parametrize("changes", [
    {"fee_cents": 0}, {"arrival": time(7, 15)}, {"unit_cents": 1}, {"supplier_id": "S001"},
    {"valid_until": datetime(2026, 12, 24, 22)},
])
def test_inconsistent_replies_never_reach_the_planner(sandwiches, changes):
    quote = request_supplier_quote(sandwiches, inquiry())
    with pytest.raises(ValueError):
        apply_quote(sandwiches, replace(quote, offer=quote.offer.model_copy(update=changes)))


def test_other_products_keep_catalog_terms():
    juice = load_scenarios()["P004"]
    request = inquiry(quantity=6, product_id="P004", destination_cafe_id="C003")
    settings = Availability(0, b_slot=False)
    quote = request_supplier_quote(juice, request, settings)
    assert quote.status == "full" and apply_quote(juice, quote) == juice
    assert refresh_availability(juice, settings) == juice
