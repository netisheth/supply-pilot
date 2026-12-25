"""Turn the Dallas planning results into a map without rerunning any tools."""

from supplypilot.compare import DALLAS_ID, money
from supplypilot.procurement import ProcurementResult, dallas_gap
from supplypilot.records import Scenario
from supplypilot.sourcing import Comparison
from supplypilot.ui.decision_steps import Step, source


def projection(comparison):
    plan = comparison.best
    return f"{plan.projected[DALLAS_ID].available} projected · {money(plan.score.spend_cents)}"


def quote_step(key, title, reply, comparison, why):
    if reply is None:
        return Step(key, title, "Agent", "No inquiry", "", {}, {}, why, "skipped")

    offer = reply.offer
    status = "done"
    if reply.status in ("declined", "unconfirmed"):
        status = reply.status
        detail = f"{reply.reason}. Python excluded this offer."
    else:
        arrival = offer.arrival.strftime("%I:%M %p").lstrip("0")
        detail = (f"The supplier offered {offer.capacity} by {arrival} for "
                  f"{money(offer.unit_cents)} each plus {money(offer.fee_cents)} delivery.")
    return Step(
        key, title, "Agent", projection(comparison), "request_supplier_quote",
        reply.request.model_dump(),
        {"status": reply.status, "offer": offer, "reason": reply.reason, "request": reply.request},
        f"{why} {detail}", status,
    )


def stock_steps(initial: Scenario, before: Comparison) -> list[Step]:
    """Expose only the two real calculations before any quotes are requested."""
    dallas = before.positions[DALLAS_ID]
    stock = Step(
        "stock", "Check stock", "Python", f"{dallas.usable} usable · {dallas.gap} short",
        "get_inventory_position",
        {"service_day": initial.day, "demand": initial.demand, "inventory": initial.inventory},
        {"positions": before.positions},
        f"{source(initial, DALLAS_ID)} expects {dallas.demand} sales and protects {dallas.buffer} extra. "
        "Python leaves expired and reserved stock out of the usable count.",
    )
    names = [source(initial, a.source_id) for a in before.best.actions]
    lines = [f"{a.units} from {name}" for a, name in zip(before.best.actions, names)]
    base = Step(
        "base", " + ".join(names) or "Initial plan",
        "Planner", projection(before), "optimize_sourcing_plans",
        {"scenario": initial}, {"best": before.best, "excluded": before.excluded, "plans": before.plans},
        f"The initial plan includes {' and '.join(lines) or 'no additions'}. "
        f"Another {dallas_gap(before)} sandwiches are needed to reach the target.",
    )

    return [stock, base]


def planning_steps(initial: Scenario, result: ProcurementResult) -> list[Step]:
    """The UI examples let B answer before the agent decides whether to ask C."""
    before = result.before
    stock, base = stock_steps(initial, before)
    dallas = before.positions[DALLAS_ID]
    b_name, c_name = source(initial, "S002"), source(initial, "S003")
    replies = {q.request.supplier_id: q for q in result.history}
    b, c = replies.get("S002"), replies.get("S003")
    # Show the gap as it stood when the agent chose whether to ask C.
    # The final projection may already include C's rush delivery.
    after_b = result.rounds[0] if b and result.rounds else before
    remaining = dallas_gap(after_b)
    b_step = quote_step(
        "b", f"Ask {b_name}" + (f" for {b.request.quantity}" if b else ""),
        b, after_b, "The agent checks the missing arrival time and fee first." if b
        else "No eligible request was sent to this supplier.",
    )
    gap = Step(
        "gap", "Still short?", "Python", f"Yes · {remaining} short" if remaining else "No · Target met",
        "dallas_gap", {"demand": dallas.demand, "buffer": dallas.buffer,
                       "projected": after_b.best.projected[DALLAS_ID].available},
        {"uncovered_units": remaining},
        "Python checks the remaining gap after including only guaranteed supply.",
    )
    # A live model can stop with unmet demand. Skipping C in that case
    # does not mean Dallas has enough sandwiches.
    if remaining and not c:
        gap.title = f"Ask {c_name} for rush?"
        gap.summary = f"No · {remaining} short"
        stopped = f"Inquiries stopped with {remaining} units still needed. No rush quote was requested."
    else:
        stopped = "The agent stopped asking suppliers as soon as the target was covered."
    rush = quote_step(
        "c", f"Ask {c_name} for rush", c, result.after,
        "Standard delivery misses the cutoff, so the agent requests rush service." if c
        else stopped,
    )
    skip = Step(
        "skip", f"Skip {c_name}", "Agent",
        "Rush needed" if c else f"{remaining} short" if remaining else "Target reached",
        "" if c else "run_procurement",
        {} if c else {"uncovered_units": remaining}, {} if c else {"stop_inquiries": True},
        "The target was still short, so the agent took the rush branch." if c
        else stopped,
        "skipped" if c else "done",
    )
    rank = Step(
        "rank", f"Rank {len(result.options)} plans", "Planner", projection(result.after),
        "manager_options", {"scenario": result.scenario, "comparison": result.after},
        {"options": result.options},
        "Python ranks feasible plans by missed sales, uneven coverage, missing buffer, waste "
        "and cost. Releasing protected stock requires explicit manager consent.",
    )
    return [stock, base, b_step, gap, rush, skip, rank]
