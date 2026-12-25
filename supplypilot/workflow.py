"""One manager decision. LangGraph saves the pause, SQLite saves what was approved."""

import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from langsmith import tracing_context
from pydantic import TypeAdapter

from supplypilot.procurement import run_procurement
from supplypilot.records import Offer, Scenario, load_scenarios
from supplypilot.sourcing import Plan, manager_options, optimize_sourcing_plans
from supplypilot.supplier import Availability, refresh_availability

# region Selected plan and approval checks

def make_plan(scenario: Scenario, release: int = 0) -> Plan:
    """Plan normally, or try an exact number of protected units from Plano."""
    if scenario.product_id != "P001":
        raise ValueError("This review covers sandwiches only")
    return optimize_sourcing_plans(scenario, release=release).best


@dataclass(frozen=True)
class Review:
    # A run follows one Dallas request. Each change of plan gets its own version.
    run_id: str
    version: int
    scenario: Scenario
    plan: Plan
    release: int = 0
    status: str = "pending"
    consent: bool = False
    option: str = "recommended"

    @property
    def deadlines(self) -> dict[str, datetime]:
        """Only quotes used by the selected option can expire under this approval."""
        return {a.source_id: a.terms.valid_until for a in self.plan.actions
                if isinstance(a.terms, Offer)}

    def time_left(self, now: datetime) -> timedelta | None:
        if not self.deadlines:
            return None
        return max(timedelta(0), min(self.deadlines.values()) - now)


def _proposal(run_id, version, scenario, option="recommended", release=0) -> Review:
    if option == "recommended":
        plan = make_plan(scenario, release)
        key = "custom_release" if release else option
        return Review(run_id, version, scenario, plan, release, option=key)

    # Two options can cost $171.50. Use the option key to recover the
    # chosen transfer and the exact number of protected units it needs.
    if release or scenario.product_id != "P001":
        raise ValueError("Choose a single sandwich option")
    for choice in manager_options(scenario):
        if choice.key == option:
            return Review(run_id, version, scenario, choice.plan, choice.release, option=option)
    raise ValueError("That option is unavailable")


# Pass a snapshot for a fixed exercise or a function to read fresh facts at each step.
Facts = Scenario | Callable[[], Scenario]


def fresh_facts(review: Review, current: Facts, availability: Availability) -> Scenario:
    facts = current() if callable(current) else current
    if facts.day != review.scenario.day or facts.product_id != review.scenario.product_id:
        raise ValueError("Keep the original product and service day")
    if facts.as_of < review.scenario.as_of:
        raise ValueError("Cannot rewind the planning clock")
    # A raw CSV reload after a partial failure would forget already confirmed orders.
    incoming = {d.cafe_id: d.incoming for d in facts.demand}
    if any(incoming.get(d.cafe_id) != d.incoming for d in review.scenario.demand):
        raise ValueError("Use the remaining scenario with its confirmed deliveries")
    return refresh_availability(facts, availability)


def needs_review(review: Review, current: Scenario, *, completed: int = 0) -> bool:
    """Compare the facts behind the selected lines, without reranking alternatives."""
    saved = review.scenario
    if (saved.inventory != current.inventory or saved.demand != current.demand
            or saved.budget_cents != current.budget_cents or saved.cutoff != current.cutoff
            or saved.allow_transfers != current.allow_transfers):
        return True

    # Check only the lines still waiting to be sent. A quote expiring now
    # cannot undo a purchase that the supplier already confirmed.
    approved = {s.supplier_id for s in current.suppliers if s.approved}
    for action in review.plan.actions[completed:]:
        terms = action.terms
        if datetime.combine(current.day, terms.arrival) <= current.as_of:
            return True
        if isinstance(terms, Offer):
            if (terms not in current.offers or terms.supplier_id not in approved
                    or terms.valid_until <= current.as_of):
                return True
        elif terms not in current.routes:
            return True
    return False

# endregion


# region SQLite records and review history

# The café keeps the plan, its transactions and the history of changes together.
# LangGraph stores its place in the workflow separately in agent_checkpoints.db.
@contextmanager
def operations(folder: Path):
    folder.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(folder / "cafe_operations.db")) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS reviews (
            run_id TEXT, version INTEGER, scenario TEXT, plan TEXT, release INTEGER,
            status TEXT, consent INTEGER, PRIMARY KEY (run_id, version))""")
        db.execute("""CREATE TABLE IF NOT EXISTS transactions (
            transaction_id TEXT PRIMARY KEY, run_id TEXT, version INTEGER,
            kind TEXT, source TEXT, units INTEGER, cents INTEGER, status TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS review_events (
            id INTEGER PRIMARY KEY, run_id TEXT, version INTEGER, kind TEXT, details TEXT)""")
        yield db


def record_event(db, run_id: str, version: int, kind: str, **fields):
    """Keep the steps that would be lost when a status changes."""
    db.execute("INSERT INTO review_events (run_id, version, kind, details) VALUES (?,?,?,?)",
               (run_id, version, kind, json.dumps(fields)))


def events(folder: Path, run_id: str) -> list[dict]:
    with operations(folder) as db:
        rows = db.execute("SELECT * FROM review_events WHERE run_id=? ORDER BY id", (run_id,))
        return [{"version": row["version"], "kind": row["kind"], **json.loads(row["details"])}
                for row in rows]


# Pydantic restores the exact actions, including lot IDs and terms, after a restart.
plan_data = TypeAdapter(Plan)


def _save(db, review):
    plan = plan_data.dump_python(review.plan, mode="json")
    plan["option"] = review.option
    db.execute("INSERT INTO reviews VALUES (?,?,?,?,?,?,?)", (
        review.run_id, review.version, review.scenario.model_dump_json(),
        json.dumps(plan), review.release, review.status, review.consent,
    ))


def _restore(row) -> Review:
    scenario = Scenario.model_validate_json(row["scenario"])
    data = json.loads(row["plan"])
    option = data.pop("option", "recommended")
    plan = plan_data.validate_python(data)
    return Review(row["run_id"], row["version"], scenario, plan, row["release"],
                  row["status"], bool(row["consent"]), option)


def review_history(folder: Path, run_id: str) -> list[Review]:
    """Display each stored version as it was, without rerunning the planner."""
    with operations(folder) as db:
        rows = db.execute("SELECT * FROM reviews WHERE run_id=? ORDER BY version", (run_id,))
        return [_restore(row) for row in rows]


def read_review(folder: Path, run_id: str) -> Review:
    with operations(folder) as db:
        row = db.execute("SELECT * FROM reviews WHERE run_id=? ORDER BY version DESC LIMIT 1",
                         (run_id,)).fetchone()
    if row is None:
        raise ValueError("Unknown run")
    review = _restore(row)
    # A lower-cost choice can be valid even when it is no longer the first choice.
    if review.plan not in optimize_sourcing_plans(review.scenario, release=review.release).plans:
        raise ValueError("Saved plan differs from the planner. Start a fresh review.")
    return review

# endregion


# region Version changes and manager decisions

def _revise(folder: Path, saved: Review, current: Scenario, *, reason: str,
            option="recommended", answer=None, replan=None) -> Review:
    """Supersede the old version. A new choice always needs its own approval."""
    new = _proposal(saved.run_id, saved.version + 1, current, option)
    with operations(folder) as db:
        # If a later check fails, SQLite rolls back this update too. The
        # previous version stays current until its replacement is saved.
        updated = db.execute(
            "UPDATE reviews SET status='superseded' WHERE run_id=? AND version=? AND status=?",
            (saved.run_id, saved.version, saved.status),
        )
        if updated.rowcount != 1:
            raise ValueError("Stale decision")
        # Check previous attempts in the same transaction that saves the new version.
        rows = db.execute("SELECT source, status FROM transactions WHERE run_id=?",
                          (saved.run_id,)).fetchall()
        if any(row["status"] == "unknown" for row in rows):
            raise ValueError("Look up the original transaction before replanning")
        sources = {row["source"] for row in rows}
        if (any(o.supplier_id in sources for o in current.offers)
                or any(r.source_cafe_id in sources for r in current.routes)):
            raise ValueError("A remaining plan cannot reuse committed or declined sources")
        if answer is not None:
            record_event(db, saved.run_id, saved.version, "decision", **answer,
                         as_of=current.as_of.isoformat(), result="invalidated")
        record_event(db, saved.run_id, saved.version, "superseded", reason=reason,
                     previous_status=saved.status, as_of=current.as_of.isoformat(),
                     next_version=new.version)
        _save(db, new)
        if replan is not None:
            record_event(db, new.run_id, new.version, "replan", **replan)
    return new


def _decide(folder, saved, current, answer):
    if answer["approve"] and needs_review(saved, current):
        expired = any(deadline <= current.as_of for deadline in saved.deadlines.values())
        reason = "quote_expired" if expired else "approval_changed"
        return _revise(folder, saved, current, reason=reason, answer=answer)
    if answer["approve"] and saved.release and not answer["consent"]:
        with operations(folder) as db:
            record_event(db, saved.run_id, saved.version, "decision", **answer,
                         as_of=current.as_of.isoformat(), result="pending")
        return saved  # Stay paused until the manager includes explicit consent.

    status = "approved" if answer["approve"] else "rejected"
    consent = answer["approve"] and saved.release > 0 and answer["consent"]
    with operations(folder) as db:
        # Two browser tabs can show the same review. Only the first decision
        # can update a row that is still pending.
        updated = db.execute(
            """UPDATE reviews SET status=?, consent=?, scenario=?
               WHERE run_id=? AND version=? AND status='pending'""",
            (status, consent, saved.scenario.at(current.as_of).model_dump_json(),
             saved.run_id, saved.version),
        )
        if updated.rowcount != 1:
            raise ValueError("Stale decision")
        record_event(db, saved.run_id, saved.version, "decision", **answer,
                     as_of=current.as_of.isoformat(), result=status)
    return read_review(folder, saved.run_id)

# endregion


# region LangGraph pause and resume

# The graph needs just enough information to find the saved review on resume.
class State(TypedDict):
    run_id: str
    version: int
    status: str


@contextmanager
def _graph(folder, current=None):
    def manager(state):
        # LangGraph restarts this node on resume. Nothing is written before interrupt.
        answer = interrupt({"run_id": state["run_id"], "version": state["version"]})
        saved = read_review(folder, state["run_id"])
        if saved.version != state["version"] or saved.status != "pending":
            raise ValueError("Stale decision")
        result = _decide(folder, saved, current, answer)
        return {"version": result.version, "status": result.status}

    graph = StateGraph(State)
    graph.add_node("manager", manager)
    graph.add_edge(START, "manager")
    # A revised plan or missing consent sends the manager back to the pause.
    graph.add_conditional_edges("manager", lambda s: "manager" if s["status"] == "pending" else END)
    path = folder / "agent_checkpoints.db"
    with SqliteSaver.from_conn_string(str(path)) as memory, tracing_context(enabled=False):
        yield graph.compile(checkpointer=memory)


def _config(run_id):
    # Reopening the same thread lets a new Python process find the pause.
    return {"configurable": {"thread_id": run_id}}


def _pause(folder: Path, review: Review) -> Review:
    with _graph(folder) as graph:
        state = State(run_id=review.run_id, version=review.version, status="pending")
        graph.invoke(state, _config(review.run_id))
    return review

# endregion


# region Review actions for the app and notebooks

def start(folder: Path, run_id: str, scenario: Scenario, *,
          option: str = "recommended", release: int = 0, snapshot: dict | None = None) -> Review:
    """Save the chosen option, then wait for one decision on the entire plan."""
    if not run_id.strip():
        raise ValueError("Use a unique run ID")
    review = _proposal(run_id, 1, scenario, option, release)
    with operations(folder) as db:
        _save(db, review)
        if snapshot is not None:
            record_event(db, run_id, 1, "planning", **snapshot)
    return _pause(folder, review)


def change_option(folder: Path, review: Review, option: str) -> Review:
    """Return from review to compare another choice without starting a second run."""
    if review.status != "pending" or review != read_review(folder, review.run_id):
        raise ValueError("Only the current pending review can change")
    if option == review.option:
        return review
    revised = _revise(folder, review, review.scenario, reason="option_changed", option=option)
    return _pause(folder, revised)


def checkpoint(folder: Path, run_id: str):
    with _graph(folder) as graph:
        state = graph.get_state(_config(run_id))
        return state.values, state.next


def resume(folder: Path, review: Review, current: Facts, *,
           approve: bool, consent: bool = False,
           availability: Availability = Availability()) -> Review:
    """One manager decision covers every line plus any explicit release."""
    if type(approve) is not bool or type(consent) is not bool:
        raise ValueError("Use explicit boolean decisions")
    if review.status != "pending" or review != read_review(folder, review.run_id):
        raise ValueError("Only the exact pending review can be resumed")
    # The manager can reject even if a quote has since expired.
    facts = fresh_facts(review, current, availability) if approve else review.scenario
    config = _config(review.run_id)
    with _graph(folder, facts) as graph:
        state = graph.get_state(config)
        if state.next != ("manager",) or state.values["version"] != review.version:
            raise ValueError("Missing or mismatched checkpoint")
        # This answer becomes the return value of interrupt() in the manager node.
        graph.invoke(Command(resume={"approve": approve, "consent": consent}), config)
    return read_review(folder, review.run_id)


def reopen(folder: Path, approved: Review, remainder: Scenario, *, replan=None) -> Review:
    """After execution stops, send the outstanding need back to the manager."""
    if approved.status != "approved" or approved != read_review(folder, approved.run_id):
        raise ValueError("Expected the exact approved review")
    reason = "declined" if replan is not None else "execution_changed"
    revised = _revise(folder, approved, remainder, reason=reason, replan=replan)
    return _pause(folder, revised)

# endregion


# Offline examples for the notebooks and tests.
def dallas_example() -> Scenario:
    """Ask the simulated supplier with the default offline decision."""
    return run_procurement(load_scenarios()["P001"]).scenario


def with_fee(scenario: Scenario, cents: int) -> Scenario:
    """Simulate a new quote without modifying the source records."""
    data = scenario.model_dump()
    for offer in data["offers"]:
        if (offer["supplier_id"], offer["destination_cafe_id"]) == ("S002", "C001"):
            offer["fee_cents"] = cents
            return Scenario.model_validate(data)
    raise ValueError("Missing Dallas offer from B")
