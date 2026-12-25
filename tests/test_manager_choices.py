"""Approve the exact selection. Recheck each unsubmitted line, even after a restart."""

from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from supplypilot.execution import (
    check_transaction_status, execute_approved_plan, review_remainder, transactions,
)
from supplypilot.procurement import run_procurement
from supplypilot.records import load_scenarios
from supplypilot.supplier import Availability
from supplypilot.workflow import checkpoint, dallas_example, read_review, resume, start


@pytest.fixture(scope="module")
def facts():
    return dallas_example()


@pytest.fixture(scope="module")
def rush():
    return run_procurement(load_scenarios()["P001"], availability=Availability(b_capacity=15))


last_minute = datetime(2026, 12, 24, 19, 29)
deadline = datetime(2026, 12, 24, 19, 30)


@pytest.mark.parametrize("key, units, spend", [
    ("recommended", [20, 60, 15, 10], 19_900),
    ("cheaper", [20, 60, 15], 17_150),
    ("release", [25, 60, 15], 17_150),
])
def test_restart_and_execute_the_exact_choice(tmp_path, rush, key, units, spend):
    facts = rush.scenario
    choice = next(o for o in rush.options if o.key == key)
    pending = start(tmp_path, "demo", facts, option=key)
    assert pending.plan == choice.plan and pending.release == choice.release
    restored = read_review(tmp_path, "demo")
    assert restored.option == key and restored == pending
    if key == "release":
        assert resume(tmp_path, restored, facts, approve=True) == pending
    approved = resume(tmp_path, restored, facts.at(last_minute), approve=True, consent=True)
    assert approved.status == "approved" and approved.version == 1
    assert approved.consent == (key == "release")
    assert approved.time_left(last_minute) == timedelta(minutes=1)
    rows = execute_approved_plan(tmp_path, approved, facts.at(last_minute))
    assert [row["units"] for row in rows] == units
    assert sum(row["cents"] for row in rows) == spend
    assert all(row["status"] == "confirmed" for row in rows)


def test_no_silent_substitution(tmp_path, rush):
    facts = rush.scenario
    pending = start(tmp_path, "cheaper", facts, option="cheaper")
    with pytest.raises(ValueError):
        resume(tmp_path, replace(pending, plan=rush.after.best), facts, approve=True)
    with pytest.raises(ValueError):
        start(tmp_path, "wrong", facts, option="made-up")
    with pytest.raises(ValueError):
        start(tmp_path, "mixed", facts, option="cheaper", release=5)

    # C loses the rush slot. This choice doesn't need C, even though the best plan changes.
    approved = resume(tmp_path, pending, facts, approve=True, availability=Availability(c_rush_slot=False))
    assert approved.status == "approved" and approved.plan == pending.plan


def test_expiry_blocks_resume_and_does_not_shift_the_service_day(tmp_path, facts):
    pending = start(tmp_path, "deadline", facts)
    assert pending.deadlines["S002"] == deadline
    assert pending.time_left(deadline) == timedelta(0)
    updated = resume(tmp_path, pending, facts.at(deadline), approve=True)
    assert updated.status == "pending" and updated.version == 2
    assert "S002" not in updated.deadlines
    assert not transactions(tmp_path, "deadline")
    midnight = datetime(2026, 12, 25)
    assert facts.at(midnight).day == facts.day
    with pytest.raises(ValueError, match="rewind"):
        resume(tmp_path, updated, facts, approve=True)
    with pytest.raises(ValueError, match="service day"):
        resume(tmp_path, updated, facts.model_copy(update={"day": facts.day + timedelta(days=1)}),
               approve=True)


@pytest.mark.parametrize("availability", [Availability(b_capacity=12), Availability(b_slot=False)])
def test_capacity_or_slot_is_checked_before_approval(tmp_path, rush, availability):
    pending = start(tmp_path, "release", rush.scenario, option="release")
    updated = resume(tmp_path, pending, rush.scenario, approve=True, consent=True, availability=availability)
    assert updated.version == 2 and updated.status == "pending" and not updated.consent
    assert not transactions(tmp_path, "release")
    b_units = sum(a.units for a in updated.plan.actions if a.source_id == "S002")
    assert b_units == (12 if availability.b_slot else 0)


def test_recheck_before_new_commitment_and_pause_again(tmp_path, facts):
    pending = start(tmp_path, "midway", facts)
    approved = resume(tmp_path, pending, facts, approve=True)
    times = iter([last_minute, last_minute, deadline])

    with pytest.raises(ValueError, match="fresh review"):
        execute_approved_plan(tmp_path, approved, lambda: facts.at(next(times)))

    rows = transactions(tmp_path, "midway")
    assert [row["source"] for row in rows] == ["C002", "S001"]
    revised = read_review(tmp_path, "midway")
    assert revised.status == "pending" and revised.version == 2
    assert revised.scenario.budget_cents == 11_400 and not revised.plan.actions
    assert revised.plan.score.missed_sales == 20
    assert checkpoint(tmp_path, "midway")[1] == ("manager",)
    with pytest.raises(ValueError):
        execute_approved_plan(tmp_path, approved, facts)


def test_lost_reply_lookup_still_works_after_expiry(tmp_path, rush):
    facts = rush.scenario
    approved = resume(tmp_path, start(tmp_path, "lost", facts), facts, approve=True)
    rows = execute_approved_plan(tmp_path, approved, facts, simulate="lose_b_reply")
    assert rows[-1]["status"] == "unknown"
    later = facts.at(deadline)
    with pytest.raises(ValueError, match="definite decline"):
        review_remainder(tmp_path, approved, later)
    assert execute_approved_plan(tmp_path, approved, later) == rows
    assert check_transaction_status(tmp_path, rows[-1]["transaction_id"]) == "confirmed"

    # B is already committed. Its deadline must not block C's still-valid order.
    done = execute_approved_plan(tmp_path, approved, later)
    assert [r["source"] for r in done] == ["C002", "S001", "S002", "S003"]
    assert all(r["status"] == "confirmed" for r in done)
    assert execute_approved_plan(tmp_path, approved, later) == done


def test_refusal_only_replaces_uncommitted_units(tmp_path, facts):
    approved = resume(tmp_path, start(tmp_path, "decline", facts), facts, approve=True)
    rows = execute_approved_plan(tmp_path, approved, facts, simulate="decline_b")
    revised = review_remainder(tmp_path, approved, facts)
    assert revised.status == "pending" and revised.version == 2
    assert revised.scenario.budget_cents == 11_400
    assert [a.source_id for a in revised.plan.actions] == ["S003"]
    assert transactions(tmp_path, "decline") == rows
    assert checkpoint(tmp_path, "decline")[1] == ("manager",)

    decision = resume(tmp_path, revised, revised.scenario, approve=True)
    final = execute_approved_plan(tmp_path, decision, decision.scenario)
    assert final[:-1] == rows
    assert final[-1]["version"] == 2 and final[-1]["source"] == "S003"
    assert sum(row["cents"] for row in final if row["status"] == "confirmed") == 15_350


def test_same_price_slot_loss_reopens_before_execution(tmp_path, rush):
    facts = rush.scenario
    approved = resume(tmp_path, start(tmp_path, "slot", facts), facts, approve=True)
    with pytest.raises(ValueError, match="fresh review"):
        execute_approved_plan(tmp_path, approved, facts, availability=Availability(c_rush_slot=False))
    updated = read_review(tmp_path, "slot")
    assert updated.status == "pending" and updated.plan.score.spend_cents == 17_150
    assert not transactions(tmp_path, "slot")


def test_recovery_projections_include_prior_commitments_once(tmp_path, facts):
    approved = resume(tmp_path, start(tmp_path, "recover", facts), facts, approve=True)
    execute_approved_plan(tmp_path, approved, facts, simulate="decline_b")
    revised = review_remainder(tmp_path, approved, facts)
    assert revised.plan.projected["C001"].available == 110  # 20 here + 80 confirmed + 10 proposed
    assert revised.plan.score.missed_sales == 10
    with pytest.raises(ValueError, match="remaining scenario"):
        resume(tmp_path, revised, facts, approve=True)
    assert read_review(tmp_path, "recover") == revised
    assert revised.scenario.demand[0].demand == 120
    assert revised.scenario.inventory[0].quantity == 20


def test_budget_drops_below_committed_spend(tmp_path, facts):
    decision = resume(tmp_path, start(tmp_path, "budget", facts), facts, approve=True)
    current = iter([facts, facts, facts.model_copy(update={"budget_cents": 12_000})])
    with pytest.raises(ValueError, match="fresh review"):
        execute_approved_plan(tmp_path, decision, lambda: next(current))
    revised = read_review(tmp_path, "budget")
    assert revised.status == "pending" and revised.scenario.budget_cents == 0
    assert not revised.plan.actions and revised.plan.projected["C001"].available == 100
    assert sum(r["cents"] for r in transactions(tmp_path, "budget")) == 12_600


def test_manager_can_still_reject_expired_offer(tmp_path, facts):
    pending = start(tmp_path, "reject", facts)
    rejected = resume(tmp_path, pending, facts.at(deadline), approve=False)
    assert rejected.status == "rejected" and rejected.version == 1
    assert not transactions(tmp_path, "reject")
