"""Preserve decisions and recoveries that the latest status alone cannot explain."""

import pytest

from supplypilot import execution, workflow
from supplypilot.procurement import run_procurement
from supplypilot.records import load_scenarios
from supplypilot.supplier import Availability


@pytest.fixture(scope="module")
def partial():
    return run_procurement(load_scenarios()["P001"], availability=Availability(b_capacity=15)).scenario


def test_selection_change_expiry_and_rejection_have_distinct_records(tmp_path, partial):
    snapshot = {"initial": {"product_id": "P001"}, "result": {"history": []}}
    first = workflow.start(tmp_path, "demo", partial, snapshot=snapshot)
    second = workflow.change_option(tmp_path, first, "release")
    expired = partial.at(second.deadlines["S002"])
    third = workflow.resume(tmp_path, second, expired, approve=True, consent=True)
    workflow.resume(tmp_path, third, third.scenario, approve=False)

    reviews = workflow.review_history(tmp_path, "demo")
    assert [r.status for r in reviews] == ["superseded", "superseded", "rejected"]
    assert not any(r.consent for r in reviews)
    assert reviews[1].plan == second.plan
    planning, changed, attempt, expired_event, rejected = workflow.events(tmp_path, "demo")
    assert planning == {"version": 1, "kind": "planning", **snapshot}
    assert changed["reason"] == "option_changed"
    assert attempt["version"] == 2 and attempt["consent"] and attempt["result"] == "invalidated"
    assert expired_event["reason"] == "quote_expired" and expired_event["next_version"] == 3
    assert expired_event["as_of"] == expired.as_of.isoformat()
    assert rejected["version"] == 3 and rejected["result"] == "rejected"
    assert execution.transactions(tmp_path, "demo") == []
    assert workflow.events(tmp_path, "different") == []


def test_lookup_keeps_the_original_timeout(tmp_path, partial):
    pending = workflow.start(tmp_path, "demo", partial)
    approved = workflow.resume(tmp_path, pending, partial, approve=True)
    rows = execution.execute_approved_plan(tmp_path, approved, partial, simulate="lose_b_reply")
    tx_id = rows[-1]["transaction_id"]
    assert execution.check_transaction_status(tmp_path, tx_id) == "confirmed"
    execution.execute_approved_plan(tmp_path, approved, partial)
    decision, execute, lost, lookup, continued = workflow.events(tmp_path, "demo")
    assert decision["result"] == "approved"
    assert execute["kind"] == continued["kind"] == "execute"
    assert execute["starting_index"] == 0 and execute["simulate"] == "lose_b_reply"
    assert continued["starting_index"] == 3 and continued["simulate"] == "normal"
    assert lost["transaction_id"] == lookup["transaction_id"] == tx_id
    assert (lost["kind"], lost["status"]) == ("lost_confirmation", "unknown")
    assert (lookup["kind"], lookup["status"]) == ("lookup", "confirmed")
    assert [r["source"] for r in execution.transactions(tmp_path, "demo")].count("S002") == 1


@pytest.mark.parametrize("reuse_rush", [True, False])
def test_refusal_records_only_new_supplier_calls(tmp_path, partial, reuse_rush):
    facts = partial if reuse_rush else workflow.dallas_example()
    pending = workflow.start(tmp_path, "demo", facts)
    approved = workflow.resume(tmp_path, pending, facts, approve=True)
    execution.execute_approved_plan(tmp_path, approved, facts, simulate="decline_b")
    revised = execution.review_remainder(tmp_path, approved, facts)
    decision, execute, replaced, replan = workflow.events(tmp_path, "demo")
    assert execute["simulate"] == "decline_b"
    assert replaced["previous_status"] == decision["result"] == "approved"
    assert replaced["reason"] == "declined"
    assert replan["kind"] == "replan" and replan["version"] == revised.version
    assert replan["scenario"]["budget_cents"] == 11_400
    if reuse_rush:
        assert replan["history"] == []
    else:
        reply, = replan["history"]
        assert reply["request"]["supplier_id"] == "S003"
        assert reply["offer"]["service_level"] == "rush"
        assert reply["status"] == "full"
