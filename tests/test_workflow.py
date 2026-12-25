import sqlite3
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from supplypilot.records import Scenario, load_scenarios
from supplypilot.workflow import checkpoint, dallas_example, read_review, resume, start, with_fee


@pytest.fixture(scope="module")
def facts():
    return dallas_example()


def test_reopen_same_run_in_another_python_process(tmp_path, facts):
    pending = start(tmp_path, "morning", facts)
    assert checkpoint(tmp_path, "morning")[1] == ("manager",)
    assert pending.plan.score.spend_cents == 19_650
    code = """
from pathlib import Path
import sys
from supplypilot.workflow import read_review, resume, dallas_example
folder = Path(sys.argv[1])
review = read_review(folder, 'morning')
assert resume(folder, review, dallas_example(), approve=True).status == 'approved'
"""
    subprocess.run([sys.executable, "-c", code, str(tmp_path)], check=True,
                   cwd=Path(__file__).resolve().parents[1])
    assert read_review(tmp_path, "morning") == replace(pending, status="approved")
    assert checkpoint(tmp_path, "morning")[1] == ()
    assert {p.name for p in tmp_path.glob("*.db")} == {"cafe_operations.db", "agent_checkpoints.db"}
    with pytest.raises(ValueError, match="exact pending"):
        resume(tmp_path, pending, facts, approve=False)


@pytest.mark.parametrize("change", ["fee", "same_total", "stock", "budget", "expiry"])
def test_change_pauses_again(tmp_path, facts, change):
    old = start(tmp_path, "morning", facts)
    data = facts.model_dump()
    b = next(o for o in data["offers"] if o["supplier_id"] == "S002")
    if change == "fee":
        b["fee_cents"] += 200
    elif change == "same_total":
        b["arrival"] = "07:50"
    elif change == "stock":
        data["inventory"][0]["reserved"] = 1
    elif change == "budget":
        data["budget_cents"] = 19_050
    else:
        data["as_of"] = b["valid_until"]
    current = Scenario.model_validate(data)
    new = resume(tmp_path, old, current, approve=True)
    assert (new.version, new.status, new.consent) == (2, "pending", False)
    assert checkpoint(tmp_path, "morning")[1] == ("manager",)
    if change == "fee":
        assert new.plan.score.spend_cents == 19_850
    if change == "same_total":
        assert new.plan.score.spend_cents == 19_650
    with pytest.raises(ValueError):
        resume(tmp_path, old, current, approve=True)
    assert resume(tmp_path, new, current, approve=True).status == "approved"


def test_explicit_consent_only_for_exact_release(tmp_path):
    facts = load_scenarios()["P001"]
    pending = start(tmp_path, "buffer", facts, release=5)
    assert pending.plan.actions[0].units == 25
    assert resume(tmp_path, pending, facts, approve=True) == pending
    assert checkpoint(tmp_path, "buffer")[1] == ("manager",)
    with pytest.raises(ValueError):
        resume(tmp_path, replace(pending, release=1), facts, approve=True, consent=True)
    with pytest.raises(ValueError):
        resume(tmp_path, pending, facts, approve=True, consent="yes")
    approved = resume(tmp_path, pending, facts, approve=True, consent=True)
    assert approved.status == "approved" and approved.consent
    with pytest.raises(ValueError):
        start(tmp_path, "too-many", facts, release=6)


def test_different_runs_stay_independent(tmp_path, facts):
    a = start(tmp_path, "a", facts)
    b = start(tmp_path, "b", with_fee(facts, 1_000))
    with pytest.raises(sqlite3.IntegrityError):
        start(tmp_path, "a", facts)
    assert resume(tmp_path, a, facts, approve=False).status == "rejected"
    assert read_review(tmp_path, "b") == b
    assert checkpoint(tmp_path, "b")[1] == ("manager",)
