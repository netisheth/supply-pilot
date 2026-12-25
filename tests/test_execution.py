from contextlib import closing
from dataclasses import replace
import sqlite3

import pytest

from supplypilot import execution
from supplypilot.execution import (
    check_transaction_status, execute_approved_plan, remaining_scenario, transactions,
)
from supplypilot.workflow import dallas_example, make_plan, resume, start, with_fee


@pytest.fixture(scope="module")
def facts():
    return dallas_example()


@pytest.fixture
def approved(tmp_path, facts):
    return resume(tmp_path, start(tmp_path, "demo", facts), facts, approve=True)


def test_success_does_not_change_stock_or_repeat(tmp_path, approved, facts):
    original = facts.model_dump()
    rows = execute_approved_plan(tmp_path, approved, facts)
    assert [r["kind"] for r in rows] == ["transfer", "purchase", "purchase"]
    assert [r["units"] for r in rows] == [20, 60, 25]
    assert sum(r["cents"] for r in rows) == 19_650
    assert all(r["status"] == "confirmed" for r in rows)
    assert rows == execute_approved_plan(tmp_path, approved, facts)
    assert facts.model_dump() == original


def test_no_execution_without_exact_approval(tmp_path, facts):
    pending = start(tmp_path, "no", facts)
    for review in [pending, replace(pending, status="approved")]:
        with pytest.raises(ValueError):
            execute_approved_plan(tmp_path, review, facts)
    rejected = resume(tmp_path, pending, facts, approve=False)
    with pytest.raises(ValueError):
        execute_approved_plan(tmp_path, rejected, facts)
    assert transactions(tmp_path, "no") == []
    assert not (tmp_path / "supplier_state.db").exists()


def test_changed_approval_cannot_be_reused(tmp_path, approved, facts):
    with pytest.raises(ValueError, match="fresh review"):
        execute_approved_plan(tmp_path, approved, with_fee(facts, 1_000))
    with pytest.raises(ValueError):
        execute_approved_plan(tmp_path, approved, facts)
    assert not transactions(tmp_path, approved.run_id)


def test_changed_line_is_rejected(tmp_path, approved, facts):
    short = replace(approved.plan, actions=approved.plan.actions[:-1])
    with pytest.raises(ValueError):
        execute_approved_plan(tmp_path, replace(approved, plan=short), facts)
    assert not transactions(tmp_path, approved.run_id)


def test_lost_reply_never_resubmits(tmp_path, approved, facts, monkeypatch):
    rows = execute_approved_plan(tmp_path, approved, facts, simulate="lose_b_reply")
    assert [r["status"] for r in rows] == ["confirmed", "confirmed", "unknown"]
    tx_id = rows[-1]["transaction_id"]
    monkeypatch.setattr(execution, "_submit", lambda *a: pytest.fail("duplicate submission"))
    assert execute_approved_plan(tmp_path, approved, facts) == rows
    assert check_transaction_status(tmp_path, "different-id") == "unknown"
    with pytest.raises(ValueError):
        remaining_scenario(tmp_path, approved)
    assert check_transaction_status(tmp_path, tx_id) == "confirmed"
    assert check_transaction_status(tmp_path, tx_id) == "confirmed"
    final = execute_approved_plan(tmp_path, approved, facts)
    assert final[:2] == rows[:2]
    assert final[-1] == dict(rows[-1], status="confirmed")
    with closing(sqlite3.connect(tmp_path / "supplier_state.db")) as db:
        assert db.execute("SELECT count(*) FROM responses").fetchone()[0] == 3
        assert db.execute(
            "SELECT count(*) FROM responses WHERE json_extract(details, '$.terms.supplier_id') = 'S002'"
        ).fetchone()[0] == 1


def test_missing_status_stays_unknown(tmp_path, approved, facts, monkeypatch):
    def lose_before_save(*args):
        raise TimeoutError

    monkeypatch.setattr(execution, "_submit", lose_before_save)
    rows = execute_approved_plan(tmp_path, approved, facts)
    assert len(rows) == 1
    assert check_transaction_status(tmp_path, rows[0]["transaction_id"]) == "unknown"
    monkeypatch.setattr(execution, "_submit", lambda *a: pytest.fail("blind retry"))
    assert execute_approved_plan(tmp_path, approved, facts) == rows


def test_decline_preserves_prior_successes(tmp_path, approved, facts):
    rows = execute_approved_plan(tmp_path, approved, facts, simulate="decline_b")
    assert [r["status"] for r in rows] == ["confirmed", "confirmed", "declined"]
    assert rows == execute_approved_plan(tmp_path, approved, facts)
    remaining = remaining_scenario(tmp_path, approved)
    assert remaining.budget_cents == 11_400
    assert {o.supplier_id for o in remaining.offers} == {"S003"}
    plan = make_plan(remaining)
    assert (plan.score.missed_sales, plan.score.missing_buffer) == (20, 5)
    assert not plan.actions
    assert start(tmp_path, "new-review", remaining).status == "pending"
