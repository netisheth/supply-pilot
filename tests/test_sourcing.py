from datetime import time

import pytest
from pydantic import ValidationError

from supplypilot.compare import report, with_confirmed_b
from supplypilot.examples.sandwiches import dallas_example
from supplypilot.records import Route, Scenario, load_scenarios
from supplypilot.sourcing import (
    Exclusion, compare_sourcing_plans, find_suppliers, get_inventory_position,
)


@pytest.fixture(scope="module")
def examples():
    return load_scenarios()


def test_csv_inputs_cover_all_products_and_cafes(examples):
    assert set(examples) == {"P001", "P002", "P003", "P004", "P005"}
    for scenario in examples.values():
        assert {row.cafe_id for row in scenario.demand} == {"C001", "C002", "C003"}
        assert {lot.cafe_id for lot in scenario.inventory} == {"C001", "C002", "C003"}
        assert {s.supplier_id for s in scenario.suppliers} == {"S001", "S002", "S003", "S004"}


def test_sandwiches_pending_quote_is_not_free_delivery(examples):
    s = examples["P001"]
    offers = {o.supplier_id: o for o in find_suppliers(s)}
    assert offers["S001"].fee_cents == 0
    assert offers["S002"].fee_cents is offers["S002"].arrival is None
    result = compare_sourcing_plans(s)
    assert "B to Dallas: confirm delivery fee, confirm guaranteed arrival" in report(s, result)
    assert result.positions["C001"].gap == 105
    assert result.positions["C002"].surplus == 20
    assert result.positions["C003"].surplus == 0
    assert Exclusion("S002", "C001", "confirm delivery fee, confirm guaranteed arrival") in result.excluded
    assert Exclusion("S003", "C001", "late delivery") in result.excluded
    assert [(a.source_id, a.units) for a in result.best.actions] == [("C002", 20), ("S001", 60)]
    assert result.best.score.spend_cents == 12_600
    assert result.best.score.missed_sales == 20
    assert result.best.score.missing_buffer == 5


def test_confirmation_reproduces_hand_calculation_without_changing_inventory(examples):
    initial = examples["P001"]
    before = initial.model_dump()
    s = with_confirmed_b(initial)
    result = compare_sourcing_plans(s)
    plan = result.best
    reference = dallas_example(b_arrival=time(7, 45), b_fee_cents=800)
    assert [(a.source_id, a.units, a.cost_cents) for a in plan.actions] == [
        ("C002", 20, 600), ("S001", 60, 12_000), ("S002", 25, 7_050)
    ]
    assert plan.score.spend_cents == reference.spend_cents == 19_650
    assert s.budget_cents - plan.score.spend_cents == 4_350
    assert plan.score.missed_sales == plan.score.missing_buffer == plan.score.waste == 0
    assert {c: b.available for c, b in plan.projected.items()} == {
        "C001": 125, "C002": 35, "C003": 50
    }
    assert result.positions["C001"].usable == 20
    assert initial.model_dump() == before
    assert "$196.50" in report(s, result)
    # The cheaper purchase-only plan loses 15 sales and wastes 20 in Plano.
    purchases = next(p for p in result.plans if [a.source_id for a in p.actions] == ["S001", "S002"])
    assert purchases.score.spend_cents == 19_050
    assert purchases.score.missed_sales == 15
    assert purchases.score.waste == 20


def test_croissants_split_scarce_units_proportionally(examples):
    result = compare_sourcing_plans(examples["P002"])
    assert Exclusion("S004", "C001", "expired quote") in result.excluded
    assert result.best.projected["C001"].available == 30
    assert result.best.projected["C002"].available == 15
    assert result.best.projected["C003"].available == 30
    assert result.best.score.missed_sales == 45


def test_shared_donor_and_proportional_split_count_existing_stock(examples):
    inputs = examples["P002"].model_dump()
    inputs["offers"] = ()
    next(row for row in inputs["inventory"] if row["cafe_id"] == "C001")["quantity"] = 15
    result = compare_sourcing_plans(Scenario(**inputs))
    assert {a.terms.destination_cafe_id: a.units for a in result.best.actions} == {"C001": 15, "C002": 15}
    assert all(sum(a.units for a in plan.actions) <= 30 for plan in result.plans)
    assert result.best.projected["C003"].available == 25 + 5


def test_less_waste_wins_despite_higher_price(examples):
    result = compare_sourcing_plans(examples["P003"])
    assert result.positions["C001"].usable == 27 - 3 - 2  # expired and reserved
    fresh, bulk, idle = result.plans
    assert fresh.actions[0].source_id == "S003"
    assert fresh.score.spend_cents == 1_300
    assert fresh.score.waste == 0
    assert bulk.actions[0].units == bulk.actions[0].terms.minimum == 20
    assert bulk.score.spend_cents == 1_000
    assert bulk.score.waste == 12
    assert idle.score.missed_sales == 8


def test_juice_uses_earliest_expiry_and_charges_just_one_route_fee(examples):
    result = compare_sourcing_plans(examples["P004"])
    transfer, buy = result.plans[:2]
    assert transfer.actions[0].lots == (("J02", 6), ("J01", 6))
    assert transfer.score.waste == buy.score.waste == 0
    assert transfer.score.spend_cents == 750 < buy.score.spend_cents
    assert transfer.projected["C001"].available == 42
    assert transfer.projected["C003"].available == 44


def test_expired_goods_and_reserved_units_are_unavailable(examples):
    result = compare_sourcing_plans(examples["P005"])
    assert Exclusion("S003", "C002", "expired stock") in result.excluded
    assert result.positions["C003"].surplus == 33 - 4 - 20 - 3
    with pytest.raises(ValueError, match="protected"):
        result.positions["C003"].pick(7)
    assert result.best.score.waste == 3
    assert result.best.score.spend_cents == 1_250


@pytest.mark.parametrize("field, value, issue", [
    ("unit_cents", None, "confirm price"),
    ("capacity", None, "confirm capacity"),
    ("capacity", 4, "capacity below minimum"),
    ("fee_cents", 2_500, "minimum order over budget"),
    ("arrival", "08:01", "late delivery"),
    ("valid_until", "2026-12-24T15:00", "expired quote"),
])
def test_bad_offer_is_excluded(examples, field, value, issue):
    inputs = examples["P003"].model_dump()
    next(o for o in inputs["offers"] if o["supplier_id"] == "S003")[field] = value
    result = compare_sourcing_plans(Scenario(**inputs))
    assert any(issue in item.reason for item in result.excluded)
    assert all(a.source_id != "S003" for plan in result.plans for a in plan.actions)


def test_unapproved_supplier_and_late_route_are_excluded(examples):
    inputs = examples["P001"].model_dump()
    next(s for s in inputs["suppliers"] if s["supplier_id"] == "S001")["approved"] = False
    next(r for r in inputs["routes"] if r["source_cafe_id"] == "C002" and
         r["destination_cafe_id"] == "C001")["arrival"] = "08:01"
    scenario = Scenario(**inputs)
    result = compare_sourcing_plans(scenario)
    assert "S001" not in {offer.supplier_id for offer in find_suppliers(scenario)}
    assert Exclusion("S001", "C001", "unapproved supplier") in result.excluded
    assert Exclusion("C002", "C001", "late transfer") in result.excluded
    assert not result.best.actions


@pytest.mark.parametrize("budget, expected", [(0, 0), (599, 0), (600, 7)])
def test_route_capacity_budget_and_exact_cutoff(examples, budget, expected):
    inputs = examples["P001"].model_dump()
    inputs.update(offers=(), budget_cents=budget)
    for route in inputs["routes"]:
        route.update(capacity=7, arrival="08:00")
    result = compare_sourcing_plans(Scenario(**inputs))
    assert result.best.projected["C001"].available == 20 + expected
    assert all(plan.score.spend_cents <= budget for plan in result.plans)


@pytest.mark.parametrize("table", ["inventory", "routes", "demand", "suppliers", "offers"])
def test_duplicate_inputs_cannot_inflate_supply(examples, table):
    inputs = examples["P001"].model_dump()
    inputs[table] += (inputs[table][0],)
    with pytest.raises(ValidationError):
        Scenario(**inputs)


def test_invalid_reservation_rejected_before_planning(examples):
    inputs = examples["P001"].model_dump()
    inputs["inventory"][0]["reserved"] = 21
    with pytest.raises(ValidationError, match="Reservations exceed stock"):
        Scenario(**inputs)


def test_all_cafes_already_covered(examples):
    inputs = examples["P001"].model_dump()
    next(lot for lot in inputs["inventory"] if lot["cafe_id"] == "C001")["quantity"] = 125
    s = Scenario(**inputs)
    assert not any(p.gap for p in get_inventory_position(s).values())
    assert compare_sourcing_plans(s).best.actions == ()


@pytest.mark.parametrize("budget, missed_buffer", [(19_650, 0), (19_649, 1)])
def test_combined_budget_is_a_hard_limit(examples, budget, missed_buffer):
    inputs = with_confirmed_b(examples["P001"]).model_dump()
    inputs["budget_cents"] = budget
    result = compare_sourcing_plans(Scenario(**inputs))
    assert result.best.score.missed_sales == 0
    assert result.best.score.missing_buffer == missed_buffer
    assert all(plan.score.spend_cents <= budget for plan in result.plans)


def test_every_reported_plan_reconciles_stock_lots_and_fees(examples):
    for s in [*examples.values(), with_confirmed_b(examples["P001"])]:
        result = compare_sourcing_plans(s)
        for plan in result.plans:
            usable = {c: p.usable for c, p in result.positions.items()}
            left = {lot.lot_id: lot.quantity - lot.reserved for lot in s.inventory}
            spend = 0
            for action in plan.actions:
                terms = action.terms
                assert 0 < action.units <= terms.capacity
                assert terms.arrival <= s.cutoff
                usable[terms.destination_cafe_id] += action.units
                spend += terms.fee_cents
                if isinstance(terms, Route):
                    usable[terms.source_cafe_id] -= action.units
                    source = result.positions[terms.source_cafe_id]
                    assert usable[terms.source_cafe_id] >= source.demand + source.buffer
                    assert sum(n for _, n in action.lots) == action.units
                    for lot_id, n in action.lots:
                        left[lot_id] -= n
                        assert left[lot_id] >= 0
                else:
                    assert terms.minimum <= action.units
                    assert terms.valid_until > s.as_of and terms.expires_on >= s.day
                    spend += action.units * terms.unit_cents
            assert {c: p.available for c, p in plan.projected.items()} == usable
            assert spend == plan.score.spend_cents <= s.budget_cents
