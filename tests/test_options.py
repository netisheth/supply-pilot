from datetime import datetime

import pytest

from supplypilot.compare import with_confirmed_b
from supplypilot.records import Route, Scenario, load_scenarios
from supplypilot.sourcing import compare_sourcing_plans, manager_options, optimize_sourcing_plans


@pytest.fixture(scope="module")
def sandwiches():
    return with_confirmed_b(load_scenarios()["P001"])


@pytest.fixture(scope="module")
def rush(sandwiches):
    data = sandwiches.model_dump()
    offers = {o["supplier_id"]: o for o in data["offers"]}
    offers["S002"]["capacity"] = 15
    offers["S003"].update(capacity=10, service_level="rush", arrival="07:55", fee_cents=1000)
    return Scenario(**data)


def test_three_choices_compare_the_same_original_targets(rush):
    original = rush.model_dump()
    options = manager_options(rush)
    assert [o.key for o in options] == ["recommended", "cheaper", "release"]
    assert [o.plan.score.spend_cents for o in options] == [19_900, 17_150, 17_150]
    assert [o.remaining_cents for o in options] == [4_100, 6_850, 6_850]
    assert [o.plan.projected["C001"].available for o in options] == [125, 115, 120]
    assert [o.plan.score.missed_sales for o in options] == [0, 5, 0]
    assert [o.plan.score.missing_buffer for o in options] == [0, 5, 10]
    assert [o.plan.score.waste for o in options] == [0, 0, 0]
    assert [o.buffers["C001"] for o in options] == [5, 0, 0]
    assert [o.buffers["C002"] for o in options] == [5, 5, 0]
    assert [o.release for o in options] == [0, 0, 5]
    assert [o.comparison_key for o in options] == ["cheaper", "recommended", "recommended"]
    assert [o.incremental_cents for o in options] == [2750, -2750, -2750]
    assert "$5.50" in options[0].explanation
    assert "same number of forecast sales" in options[2].explanation
    assert options[2].plan.actions[0].lots == (("S03", 25),)
    assert rush.model_dump() == original


def test_full_offer_needs_no_buffer_exception(sandwiches):
    options = manager_options(sandwiches)
    assert [(o.key, o.plan.score.spend_cents) for o in options] == [
        ("recommended", 19_650), ("cheaper", 19_050)
    ]


def test_transfer_setting_cannot_be_overridden(sandwiches):
    purchases = optimize_sourcing_plans(sandwiches, allow_transfers=False)
    assert purchases.best.score.spend_cents == 19_050
    assert all(not isinstance(a.terms, Route) for p in purchases.plans for a in p.actions)
    blocked = sandwiches.model_copy(update={"allow_transfers": False})
    assert compare_sourcing_plans(blocked) == optimize_sourcing_plans(blocked) == purchases
    with pytest.raises(ValueError):
        optimize_sourcing_plans(blocked, release=5)
    with pytest.raises(ValueError):
        optimize_sourcing_plans(sandwiches, allow_transfers="yes")


def test_every_release_plan_uses_exact_quantity_and_original_buffer(rush):
    result = optimize_sourcing_plans(rush, release=3)
    assert result.positions["C002"].buffer == 5
    for plan in result.plans:
        assert plan.actions[0].units == 23
        assert plan.projected["C002"].available == 32
        assert plan.score.missing_buffer >= 3


@pytest.mark.parametrize("units", [True, 1.5, -1, 6])
def test_release_is_a_whole_number_within_the_donor_buffer(sandwiches, units):
    with pytest.raises(ValueError):
        optimize_sourcing_plans(sandwiches, release=units)


def test_no_action_after_arrival_times(sandwiches):
    late = sandwiches.at(datetime(2026, 12, 25, 7, 20))
    result = optimize_sourcing_plans(late)
    assert not result.best.actions
    assert any(e.reason == "transfer time passed" for e in result.excluded)
    assert any("delivery time passed" in e.reason for e in result.excluded)
    only, = manager_options(late, comparison=result)
    assert only.comparison_key is None and only.incremental_cents == 0
