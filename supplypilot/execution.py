"""Simulated commitments. Only a receipt would change physical stock."""

import json
import sqlite3
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

from pydantic import TypeAdapter

from supplypilot.procurement import run_procurement
from supplypilot.records import Offer, Route, Scenario
from supplypilot.supplier import Availability, Quote
from supplypilot.workflow import (
    Facts, Review, fresh_facts, needs_review, operations, read_review, record_event, reopen,
)


def transactions(folder: Path, run_id: str) -> list[dict]:
    with operations(folder) as db:
        rows = db.execute("SELECT * FROM transactions WHERE run_id=? ORDER BY rowid", (run_id,))
        return [dict(row) for row in rows]


def _simulator(folder):
    # The supplier can have a confirmed order while the café still sees
    # "unknown". Keeping separate records lets us simulate a lost reply.
    db = sqlite3.connect(folder / "supplier_state.db")
    db.execute("""CREATE TABLE IF NOT EXISTS responses (
        transaction_id TEXT PRIMARY KEY, details TEXT, status TEXT)""")
    return db


def _submit(folder, tx_id, action, simulate):
    """The simulated service saves its answer before the caller sees it."""
    details = json.dumps(asdict(action), default=lambda terms: terms.model_dump(mode="json"),
                         sort_keys=True)
    is_b = action.source_id == "S002"
    status = "declined" if is_b and simulate == "decline_b" else "confirmed"
    with closing(_simulator(folder)) as db, db:
        db.execute("INSERT OR IGNORE INTO responses VALUES (?,?,?)", (tx_id, details, status))
        saved, status = db.execute(
            "SELECT details, status FROM responses WHERE transaction_id=?", (tx_id,)
        ).fetchone()
        if saved != details:
            raise ValueError("Transaction ID already belongs to another action")
    if is_b and simulate == "lose_b_reply":
        raise TimeoutError("The simulated supplier saved the order but the reply was lost")
    return status


def _record(folder, tx_id, status, *, lookup=False):
    with operations(folder) as db:
        db.execute("UPDATE transactions SET status=? WHERE transaction_id=? AND status='unknown'",
                   (status, tx_id))
        if lookup:
            row = db.execute("SELECT run_id, version FROM transactions WHERE transaction_id=?",
                             (tx_id,)).fetchone()
            if row:
                record_event(db, row["run_id"], row["version"], "lookup",
                             transaction_id=tx_id, status=status)


def check_transaction_status(folder: Path, transaction_id: str) -> str:
    """Read the original ID. An absent answer cannot authorize another submission."""
    with closing(_simulator(folder)) as db:
        row = db.execute("SELECT status FROM responses WHERE transaction_id=?",
                         (transaction_id,)).fetchone()
    status = row[0] if row else "unknown"
    _record(folder, transaction_id, status, lookup=True)
    return status


def _claim(folder, review, tx_id, action, *, execution=None) -> bool:
    """Save the ID before submission. Only the first caller may send this line."""
    kind = "transfer" if isinstance(action.terms, Route) else "purchase"
    with operations(folder) as db:
        # Check approval and claim the unique ID in one statement. A second
        # click with the same ID inserts no row and cannot send another order.
        claimed = db.execute(
            """INSERT OR IGNORE INTO transactions
               SELECT ?, run_id, version, ?, ?, ?, ?, 'unknown' FROM reviews
               WHERE run_id=? AND version=? AND status='approved'""",
            (tx_id, kind, action.source_id, action.units, action.cost_cents,
             review.run_id, review.version),
        )
        if claimed.rowcount != 1:
            return False
        if execution is not None:
            record_event(db, review.run_id, review.version, "execute", **execution)
        return True


def _version_rows(folder, review):
    return [row for row in transactions(folder, review.run_id) if row["version"] == review.version]


def execute_approved_plan(folder: Path, review: Review, current: Facts, *,
                          simulate: str = "normal",
                          availability: Availability = Availability()) -> list[dict]:
    """Check each new commitment against the exact version the manager approved."""
    if simulate not in ("normal", "lose_b_reply", "decline_b"):
        raise ValueError("Unknown simulation")
    saved = read_review(folder, review.run_id)
    if saved != review or saved.status != "approved" or (saved.release and not saved.consent):
        raise ValueError("The exact plan requires manager approval")

    rows = _version_rows(folder, saved)
    if any(row["status"] != "confirmed" for row in rows):
        # Resolve an unknown order by ID. A definite refusal needs a new decision.
        return transactions(folder, saved.run_id)

    # Record one execution per call, with the first new action actually claimed.
    start_index = len(rows)
    for index in range(start_index, len(saved.plan.actions)):
        facts = fresh_facts(saved, current, availability)
        if needs_review(saved, facts, completed=index):
            remaining = _outstanding(facts, saved, _version_rows(folder, saved))
            reopen(folder, saved, remaining)
            raise ValueError("Facts changed. A fresh review is waiting for the remaining need.")

        action = saved.plan.actions[index]
        # Resuming the same line gives the same ID. A replacement plan gets
        # a new version, even when it starts with the same line number.
        tx_id = f"{saved.run_id}:v{saved.version}:{index + 1}"
        execution = None
        if index == start_index:
            execution = {"simulate": simulate, "as_of": facts.as_of.isoformat(),
                         "starting_index": start_index}
        if not _claim(folder, saved, tx_id, action, execution=execution):
            break
        try:
            status = _submit(folder, tx_id, action, simulate)
        except TimeoutError:
            # Leave the claim unknown and hold later lines until a lookup
            # tells us whether the supplier accepted this one.
            with operations(folder) as db:
                record_event(db, saved.run_id, saved.version, "lost_confirmation",
                             transaction_id=tx_id, status="unknown")
            break
        _record(folder, tx_id, status)
        if status != "confirmed":
            break
    return transactions(folder, saved.run_id)


def _outstanding(facts: Scenario, review: Review, rows: list[dict]) -> Scenario:
    """Credit confirmed inbound units and reserve transfer lots on a planning copy."""
    if any(row["status"] == "unknown" for row in rows):
        raise ValueError("Look up the original transaction before replanning")
    if not rows:
        return facts

    data = facts.model_dump()
    targets = {row["cafe_id"]: row for row in data["demand"]}
    lots = {lot["lot_id"]: lot for lot in data["inventory"]}
    for row, action in zip(rows, review.plan.actions):
        if row["status"] != "confirmed":
            continue
        # A lower cap cannot undo a commitment. Freeze spending if the cap is used up.
        data["budget_cents"] = max(0, data["budget_cents"] - action.cost_cents)
        target = targets[action.terms.destination_cafe_id]
        # Keep the full sales forecast. Incoming units reduce the remaining
        # gap and count toward projected stock without changing on-hand stock.
        target["incoming"] += action.units
        if isinstance(action.terms, Offer) and action.terms.expires_on == facts.day:
            target["incoming_expiring"] += action.units
        for lot, units in action.lots:
            if lot not in lots or lots[lot]["quantity"] - lots[lot]["reserved"] < units:
                raise ValueError(f"Reconcile the confirmed transfer from lot {lot} before replanning")
            if lots[lot]["expires_on"] == facts.day:
                target["incoming_expiring"] += units
            lots[lot]["reserved"] += units

    # Do not buy or transfer the same supply twice, or ask a supplier that refused.
    used = {row["source"] for row in rows}
    data["offers"] = [o for o in data["offers"] if o["supplier_id"] not in used]
    data["routes"] = [r for r in data["routes"] if r["source_cafe_id"] not in used]
    return Scenario.model_validate(data)


def remaining_scenario(folder: Path, review: Review, current: Scenario | None = None) -> Scenario:
    """After a definite refusal, return only the need left for a new decision."""
    if review != read_review(folder, review.run_id) or review.status != "approved":
        raise ValueError("Expected the original approved review")
    rows = _version_rows(folder, review)
    if not rows or rows[-1]["status"] != "declined":
        raise ValueError("Wait for a definite decline before replanning")
    return _outstanding(current or review.scenario, review, rows)


def review_remainder(folder: Path, review: Review, current: Facts, *,
                     availability: Availability = Availability()) -> Review:
    """Ask about the outstanding need offline. Pause before any replacement order."""
    facts = fresh_facts(review, current, availability)
    remaining = remaining_scenario(folder, review, facts)
    result = run_procurement(remaining, availability=availability)
    # Save only the actual inquiries. Reusing an existing quote means empty history.
    replan = {
        "scenario": remaining.model_dump(mode="json"),
        "history": TypeAdapter(tuple[Quote, ...]).dump_python(result.history, mode="json"),
    }
    return reopen(folder, review, result.scenario, replan=replan)
