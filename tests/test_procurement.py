import json
from datetime import time
from functools import partial

import httpx
import openrouter
import pytest
from langchain_core.messages import AIMessage
from langchain_openrouter import ChatOpenRouter

from supplypilot import procurement
from supplypilot.examples.tool_example import example_request
from supplypilot.procurement import dallas_gap, live_decision, run_agent
from supplypilot.records import Scenario, load_scenarios


@pytest.fixture(scope="module")
def sandwiches():
    return load_scenarios()["P001"]


def ask(messages):
    return example_request()


def skip(messages):
    return AIMessage(content="SKIP")


def test_ask_then_skip(sandwiches, monkeypatch):
    original = sandwiches.model_dump()
    plan = run_agent(sandwiches, ask)
    assert dallas_gap(plan.before) == 25
    assert plan.before.best.score.spend_cents == 12_600
    assert plan.inquiry.supplier_id == "S002"
    assert plan.reply.arrival == time(7, 45) and plan.reply.fee_cents == 800
    assert plan.after.best.score.spend_cents == 19_650 and plan.uncovered == 0
    assert plan.after.best.projected["C001"].available == 125
    assert plan.scenario.inventory == sandwiches.inventory
    assert sandwiches.model_dump() == original

    monkeypatch.setattr(procurement, "ask_supplier", lambda *a, **k: pytest.fail("extra inquiry"))
    complete = run_agent(plan.scenario, skip)
    assert complete.reply is None and complete.after == plan.after
    assert complete.decision == "Skipped by agent"
    blocked = run_agent(plan.scenario, ask)
    assert blocked.decision == "Blocked by Python (terms already known)"
    assert blocked.reply is None and blocked.after == plan.after


def test_gap_stays_visible_on_skip_or_incomplete_reply(sandwiches):
    seen = []

    def remember(messages):
        seen.append(messages)
        return ask(messages)

    run_agent(sandwiches, remember)
    vague = run_agent(sandwiches, remember, guarantee_arrival=False)
    assert len(seen) == 2 and seen[0] == seen[1]
    assert vague.reply.arrival is None and vague.reply.fee_cents == 800
    for proposal in (vague, run_agent(sandwiches, skip)):
        score = proposal.after.best.score
        assert (score.spend_cents, score.missed_sales, score.missing_buffer) == (12_600, 20, 5)
        assert proposal.uncovered == 25
        assert "S002" not in {a.source_id for a in proposal.after.best.actions}


def test_only_new_terms_are_filled(sandwiches):
    data = sandwiches.model_dump()
    next(o for o in data["offers"] if o["supplier_id"] == "S002")["fee_cents"] = 0
    scenario = Scenario(**data)
    request = example_request()
    request.tool_calls[0]["args"]["requested_fields"] = ["arrival"]
    result = run_agent(scenario, lambda _: request)
    assert result.reply.fee_cents == 0
    assert result.after.best.score.spend_cents == 18_850


def test_no_inquiry_when_a_covers_the_gap(sandwiches, monkeypatch):
    data = sandwiches.model_dump()
    next(o for o in data["offers"] if o["supplier_id"] == "S001")["capacity"] = 85
    monkeypatch.setattr(procurement, "ask_supplier", lambda *a, **k: pytest.fail("no gap"))
    result = run_agent(Scenario(**data), ask)
    assert result.decision == "Blocked by Python (no gap)"
    assert result.uncovered == 0 and result.reply is None


def test_ask_only_for_remaining_need(sandwiches):
    data = sandwiches.model_dump()
    next(o for o in data["offers"] if o["supplier_id"] == "S001")["capacity"] = 65
    scenario = Scenario(**data)
    with pytest.raises(ValueError, match="remaining need"):
        run_agent(scenario, ask)
    msg = example_request()
    msg.tool_calls[0]["args"]["quantity"] = 20
    result = run_agent(scenario, lambda _: msg)
    assert result.uncovered == 0
    assert result.after.best.score.spend_cents == 19_400


@pytest.mark.parametrize("problem", [
    "order", "twice", "unknown", "over_limit", "incomplete", "invent_fee", "no_id", "prose"
])
def test_invalid_decisions_cannot_reach_supplier(sandwiches, problem, monkeypatch):
    monkeypatch.setattr(procurement, "ask_supplier", lambda *a, **k: pytest.fail("unsafe call"))
    msg = example_request()
    call = msg.tool_calls[0]
    if problem == "order":
        call["name"] = "execute_approved_plan"
    elif problem == "twice":
        msg.tool_calls.append(call)
    elif problem == "unknown":
        call["args"]["supplier_id"] = "S999"
    elif problem == "over_limit":
        call["args"]["quantity"] = 26
    elif problem == "incomplete":
        call["args"]["requested_fields"] = ["arrival"]
    elif problem == "invent_fee":
        call["args"]["fee_cents"] = 0
    elif problem == "no_id":
        call["id"] = ""
    else:
        msg = AIMessage(content="I placed an order.")
    with pytest.raises(ValueError):
        run_agent(sandwiches, lambda _: msg)


def test_auto_choice_with_local_transport(sandwiches):
    payloads = []

    def respond(request):
        payload = json.loads(request.content)
        payloads.append(payload)
        assert payload["tool_choice"] == "auto"
        assert [t["function"]["name"] for t in payload["tools"]] == ["ask_supplier"]
        facts = json.loads(payload["messages"][-1]["content"])
        msg = {"role": "assistant", "content": "SKIP"}
        if facts["uncovered_including_buffer"]:
            assert "07:45" not in str(facts)
            msg = {"role": "assistant", "content": "", "tool_calls": [{
                "id": "local-04", "type": "function",
                "function": {"name": "ask_supplier",
                             "arguments": json.dumps(example_request().tool_calls[0]["args"])},
            }]}
        return httpx.Response(200, json={
            "id": "local", "model": payload["model"], "created": 1,
            "object": "chat.completion", "system_fingerprint": "test",
            "choices": [{"index": 0, "message": msg,
                         "finish_reason": "tool_calls" if "tool_calls" in msg else "stop"}],
        })

    with httpx.Client(transport=httpx.MockTransport(respond)) as transport:
        client = openrouter.OpenRouter(api_key="local-test", client=transport)
        model = ChatOpenRouter(model="openai/gpt-6-luna", api_key="local-test", client=client)
        decide = partial(live_decision, model=model)
        first = run_agent(sandwiches, decide)
        second = run_agent(first.scenario, decide)
    assert first.inquiry and second.inquiry is None
    assert len(payloads) == 2
