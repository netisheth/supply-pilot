"""Start with run_procurement. Python prices each option and stops for the manager."""

import json
from dataclasses import asdict, dataclass
from typing import Callable

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langsmith import tracing_context
from pydantic import BaseModel, ConfigDict, NonNegativeInt

from supplypilot.records import Offer, Scenario
from supplypilot.sourcing import (
    Comparison, PlanOption, compare_sourcing_plans, find_suppliers, manager_options,
    optimize_sourcing_plans,
)
from supplypilot.supplier import (
    INQUIRY_TOOL, Availability, Inquiry, Quote, QuoteRequest, apply_quote, ask_supplier,
    refresh_availability, replace_offer, request_supplier_quote, validate_inquiry,
)

# region Planning and supplier inquiries

@dataclass(frozen=True)
class ProcurementResult:
    # Keep the baseline alongside the final plan so the manager can see
    # what each round of supplier replies changed.
    before: Comparison
    after: Comparison
    scenario: Scenario
    history: tuple[Quote, ...]
    options: tuple[PlanOption, ...]
    notes: tuple[str, ...]
    rounds: tuple[Comparison, ...] = ()

    @property
    def explanation(self) -> str:
        # The recommendation already compares itself with the lower-cost option.
        return "\n".join(
            f"{option.label} (${option.plan.score.spend_cents / 100:.2f}) — {option.explanation}"
            for option in self.options if option.key != "cheaper"
        )


def run_procurement(
    scenario: Scenario, *, availability: Availability = Availability(),
    decide: Callable[[list], AIMessage] | None = None,
) -> ProcurementResult:
    """Plan, ask up to two rounds of questions, then stop for the manager."""
    if scenario.product_id != "P001":
        raise ValueError("The procurement agent covers sandwiches only")
    scenario = refresh_availability(scenario, availability)
    before = after = optimize_sourcing_plans(scenario)
    history = []
    rounds = []
    notes = ["Offline simulation" if decide is None else "Agent decisions"]

    for _ in range(2):
        # Recalculate from the best plan so far. A partial reply from B can
        # leave a smaller gap for C, while a full reply ends the search.
        gap = dallas_gap(after)
        if not gap:
            break
        eligible = _eligible_requests(scenario, gap, history)
        if not eligible:
            notes.append("No useful quote request remains.")
            break
        try:
            requests = _choose(scenario, after, eligible, history, decide)
        except TimeoutError:
            notes.append("Agent decision timed out.")
            break
        except RuntimeError:
            notes.append("Agent decision failed. Only confirmed facts were used.")
            break
        except ValueError:
            notes.append("Python blocked an invalid or repeated request.")
            break
        if not requests:
            notes.append("Agent skipped further inquiries.")
            break

        # Independent requests see the same snapshot. Replan once after all replies.
        snapshot = scenario
        for request in requests:
            try:
                reply = request_supplier_quote(snapshot, request, availability)
                if reply.request != request:
                    raise ValueError("Reply was for a different request")
                scenario = apply_quote(scenario, reply)
            except TimeoutError:
                reply = Quote(request, "unconfirmed", None, "Supplier timed out")
            except ValueError:
                reply = Quote(request, "unconfirmed", None, "Could not verify supplier terms")
            history.append(reply)
            if reply.reason:
                notes.append(f"{scenario.supplier_names[reply.request.supplier_id]}: {reply.reason}")
        after = optimize_sourcing_plans(scenario)
        # Keep the actual projection after each batch for the read-only decision map.
        rounds.append(after)

    notes.append(f"Uncovered units in {scenario.cafe_names['C001']}, including buffer: {dallas_gap(after)}.")
    options = manager_options(scenario, comparison=after)
    return ProcurementResult(before, after, scenario, tuple(history), options, tuple(notes), tuple(rounds))


def dallas_gap(comparison: Comparison) -> int:
    # This includes proposed arrivals. Position.gap measures the need before
    # the planner adds any new transfers or purchases.
    position = comparison.positions["C001"]
    projected = comparison.best.projected["C001"].available
    return max(0, position.demand + position.buffer - projected)


def _eligible_requests(scenario, gap, history) -> list[QuoteRequest]:
    """Use only the published catalog and previous replies to decide what is worth asking."""
    asked = {q.request.supplier_id for q in history}
    requests = []
    for offer in find_suppliers(scenario):
        if offer.destination_cafe_id != "C001" or offer.supplier_id in asked:
            continue
        if offer.valid_until <= scenario.as_of or offer.expires_on < scenario.day:
            continue
        if not offer.capacity or offer.capacity < offer.minimum or offer.unit_cents is None:
            continue
        if offer.minimum * offer.unit_cents > scenario.budget_cents:
            continue

        late = offer.arrival is not None and offer.arrival > scenario.cutoff
        missing = offer.arrival is None or offer.fee_cents is None
        if offer.supplier_id == "S002" and missing and not late:
            level, units = "standard", min(gap, offer.capacity)
        elif offer.supplier_id == "S003" and late and offer.service_level == "standard":
            level, units = "rush", 10
        else:
            continue
        if offer.minimum <= units <= offer.capacity:
            requests.append(QuoteRequest(
                supplier_id=offer.supplier_id, product_id=scenario.product_id,
                destination_cafe_id="C001", service_day=str(scenario.day),
                quantity=units, service_level=level,
            ))

    # If B could cover everything, wait for its answer before considering C.
    for request in requests:
        if request.supplier_id == "S002" and request.quantity == gap:
            return [request]
    return requests

# endregion


# region Tool definitions and validation of model requests

# The optional model sees the public facts and can request only these two tools.
class Preview(BaseModel):
    """The agent may compare a policy exception. Only the manager can authorize it."""

    model_config = ConfigDict(strict=True, extra="forbid")
    allow_transfers: bool = True
    release: NonNegativeInt = 0


PROCUREMENT_TOOLS = [
    {"type": "function", "function": {
        "name": "request_supplier_quote",
        "description": "Request one eligible simulated quote. No purchase or reservation.",
        "parameters": QuoteRequest.model_json_schema(),
    }},
    {"type": "function", "function": {
        "name": "optimize_sourcing_plans",
        "description": "Preview plans with optional transfers or a Plano buffer release in units.",
        "parameters": Preview.model_json_schema(),
    }},
]


def live_quote_decision(messages: list, *, model) -> AIMessage:
    """Pass a model explicitly to use OpenRouter instead of the offline simulation."""
    return live_decision(messages, model=model, tools=PROCUREMENT_TOOLS)


def live_decision(messages: list, *, model, tools=(INQUIRY_TOOL,)) -> AIMessage:
    """One model turn. No forced call and no loop or retry."""
    try:
        with tracing_context(enabled=False):
            # LangChain sends the tool descriptions. Python still needs to
            # validate and run any calls the model requests in its reply.
            bound = model.bind_tools(list(tools), tool_choice="auto", parallel_tool_calls=len(tools) > 1)
            return bound.invoke(messages, retries=None)
    except TimeoutError:
        raise TimeoutError("OpenRouter decision timed out.") from None
    except Exception:
        raise RuntimeError("OpenRouter decision failed. No supplier inquiry ran.") from None


def _visible_facts(scenario: Scenario, before: Comparison) -> dict:
    """The model sees the catalog and the initial calculation, never the hidden terms."""
    position = before.positions["C001"]
    return {
        "product_id": scenario.product_id, "destination_cafe_id": "C001",
        "service_day": str(scenario.day), "cutoff": str(scenario.cutoff),
        "usable": position.usable, "demand": position.demand, "buffer": position.buffer,
        "projected": before.best.projected["C001"].available,
        "uncovered_including_buffer": dallas_gap(before),
        "remaining_budget_cents": scenario.budget_cents - before.best.score.spend_cents,
        "approved_offers": [
            o.model_dump(mode="json") for o in find_suppliers(scenario)
            if o.destination_cafe_id == "C001"
        ],
    }


def _preview(scenario, call) -> ToolMessage:
    settings = Preview.model_validate(call["args"])
    result = optimize_sourcing_plans(scenario, **settings.model_dump())
    summary = {
        "plans": [asdict(plan) for plan in result.plans[:3]],
        "excluded": [asdict(item) for item in result.excluded],
    }
    return ToolMessage(
        tool_call_id=call["id"], name=call["name"],
        content=json.dumps(summary, default=lambda terms: terms.model_dump(mode="json")),
    )


def _choose(scenario, comparison, eligible, history, decide) -> list[QuoteRequest]:
    if decide is None:
        return eligible  # Offline simulation chooses every independent inquiry.

    facts = _visible_facts(scenario, comparison)
    facts["eligible_requests"] = [r.model_dump() for r in eligible]
    facts["prior_replies"] = [asdict(q) for q in history]
    messages = [
        SystemMessage(content=(
            "Investigate the Dallas sandwich gap. Choose up to two eligible_requests exactly "
            "as listed using request_supplier_quote, or say SKIP. You may first preview one "
            "alternative with optimize_sourcing_plans. Never place an order or invent terms."
        )),
        HumanMessage(content=json.dumps(facts, default=lambda term: term.model_dump(mode="json"))),
    ]
    # A preview is read-only. The next decision still uses the original facts.
    decision = decide(messages)
    calls = decision.tool_calls
    if len(calls) == 1 and calls[0]["name"] == "optimize_sourcing_plans":
        if decision.invalid_tool_calls or not (calls[0].get("id") or "").strip():
            raise ValueError("Invalid preview")
        decision = decide([*messages, decision, _preview(scenario, calls[0])])
        calls = decision.tool_calls

    if decision.invalid_tool_calls or len(calls) > 2:
        raise ValueError("Expected at most two valid quote requests")
    if not calls and decision.text.strip().upper() != "SKIP":
        raise ValueError("Expected a quote request or SKIP")

    # Validate the entire batch before running any tool.
    requests = []
    ids = set()
    for call in calls:
        call_id = (call.get("id") or "").strip()
        if call["name"] != "request_supplier_quote" or not call_id or call_id in ids:
            raise ValueError("Expected distinct, identified quote requests")
        ids.add(call_id)
        request = QuoteRequest.model_validate(call["args"])
        if request not in eligible or request in requests:
            raise ValueError("Ineligible or repeated quote request")
        requests.append(request)
    return requests

# endregion


# region Single inquiry exercise for notebook 04

# Notebook 04 starts with the original one-question exercise.
# The full workflow above does not call run_agent.
@dataclass(frozen=True)
class Proposal:
    before: Comparison
    decision: str
    inquiry: Inquiry | None
    reply: Offer | None
    scenario: Scenario  # A working copy when the supplier replies.
    after: Comparison

    @property
    def uncovered(self) -> int:
        score = self.after.best.score
        return score.missed_sales + score.missing_buffer


def decision_messages(scenario: Scenario, before: Comparison) -> list:
    return [
        SystemMessage(content=(
            "You are a procurement agent for a simulated Dallas café. Review the initial "
            "sandwich proposal. Decide whether a supplier inquiry could help cover a gap. "
            "First inspect uncovered_including_buffer. If zero, respond SKIP without a tool. "
            "Otherwise, if useful, request ask_supplier once for all missing delivery fields on one "
            "approved offer. Use the smaller of uncovered units and capacity, respecting "
            "the minimum and cutoff. Skip complete offers. A zero fee is known. "
            "If no inquiry is useful, respond SKIP. Never invent terms or place orders. "
            "Python handles all calculations and the manager decides on the proposal."
        )),
        HumanMessage(content=json.dumps(_visible_facts(scenario, before))),
    ]


def check_decision(
    scenario: Scenario, before: Comparison, decision: AIMessage
) -> tuple[str, Inquiry | None]:
    """Allow a skip or one relevant read. Never dispatch a tool by an arbitrary name."""
    if decision.invalid_tool_calls or len(decision.tool_calls) > 1:
        raise ValueError("Expected at most one valid inquiry")
    if not decision.tool_calls:
        if decision.text.strip().upper() != "SKIP":
            raise ValueError("Expected SKIP or one inquiry")
        return "Skipped by agent", None

    call = decision.tool_calls[0]
    if call["name"] != "ask_supplier" or not (call.get("id") or "").strip():
        raise ValueError("Only an identified ask_supplier call is allowed")
    request = Inquiry.model_validate(call["args"])
    offer = validate_inquiry(scenario, request)
    if offer.destination_cafe_id != "C001":
        raise ValueError("Only Dallas is in scope")
    missing = {f for f in ("arrival", "fee_cents") if getattr(offer, f) is None}
    if not missing:
        return "Blocked by Python (terms already known)", None
    if not dallas_gap(before):
        return "Blocked by Python (no gap)", None
    if set(request.requested_fields) != missing:
        raise ValueError("Ask only for the missing delivery terms")
    if offer.arrival is not None and offer.arrival > scenario.cutoff:
        raise ValueError("Arrival is already too late")
    if request.quantity != min(dallas_gap(before), offer.capacity):
        raise ValueError("Quantity must match the remaining need within capacity")
    return "Asked supplier", request


def run_agent(
    scenario: Scenario, decide: Callable[[list], AIMessage], *, guarantee_arrival: bool = True
) -> Proposal:
    """Read current facts, decide once, then return a proposal for the manager."""
    if scenario.product_id != "P001":
        raise ValueError("This exercise covers sandwiches only")
    before = compare_sourcing_plans(scenario)
    decision = decide(decision_messages(scenario, before))
    outcome, inquiry = check_decision(scenario, before, decision)
    if inquiry is None:
        return Proposal(before, outcome, None, None, scenario, before)

    # Only the local simulator knows which reply the exercise will produce.
    reply = ask_supplier(scenario, inquiry, guarantee_arrival=guarantee_arrival)
    updated = replace_offer(scenario, reply)
    after = compare_sourcing_plans(updated)
    return Proposal(before, outcome, inquiry, reply, updated, after)

# endregion
