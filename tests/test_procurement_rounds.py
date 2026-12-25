import json
from datetime import datetime
from functools import partial

import httpx
import openrouter
import pytest
from langchain_core.messages import AIMessage
from langchain_openrouter import ChatOpenRouter

from supplypilot import procurement
from supplypilot.procurement import dallas_gap, live_quote_decision, run_procurement
from supplypilot.records import load_scenarios
from supplypilot.supplier import Availability


@pytest.fixture(scope="module")
def sandwiches():
    return load_scenarios()["P001"]


def request_all(facts):
    return AIMessage(content="", tool_calls=[
        {"name": "request_supplier_quote", "id": str(index), "args": request}
        for index, request in enumerate(facts["eligible_requests"])
    ])


def test_full_quote_stops_after_b(sandwiches):
    original = sandwiches.model_dump()
    result = run_procurement(sandwiches)
    assert dallas_gap(result.before) == 25
    assert [(q.request.supplier_id, q.status) for q in result.history] == [("S002", "full")]
    assert result.after.best.score.spend_cents == 19_650
    assert result.options[0].plan == result.after.best
    assert result.scenario.inventory == sandwiches.inventory
    assert sandwiches.model_dump() == original

    def fail(messages):
        pytest.fail("No agent decision is needed when the gap is closed")

    assert run_procurement(result.scenario, decide=fail).history == ()


def test_b_reply_determines_whether_to_ask_c(sandwiches):
    seen = []

    def decide(messages):
        facts = json.loads(messages[-1].content)
        seen.append(facts)
        return request_all(facts)

    result = run_procurement(sandwiches, availability=Availability(b_capacity=15), decide=decide)
    assert len(seen) == 2
    assert "07:45" not in str(seen[0]) and "b_capacity" not in str(seen[0])
    assert seen[1]["prior_replies"][0]["offer"]["capacity"] == 15
    assert [s["uncovered_including_buffer"] for s in seen] == [25, 10]
    assert [(q.request.supplier_id, q.request.quantity, q.request.service_level, q.status)
            for q in result.history] == [("S002", 25, "standard", "partial"), ("S003", 10, "rush", "full")]
    assert [o.plan.score.spend_cents for o in result.options] == [19_900, 17_150, 17_150]
    assert "$27.50" in result.explanation


def test_independent_quotes_can_share_a_round(sandwiches):
    # Without the transfer even a full quote from B leaves a gap.
    seen = []

    def decide(messages):
        seen.append(json.loads(messages[-1].content))
        return request_all(seen[-1])

    facts = sandwiches.model_copy(update={"allow_transfers": False})
    result = run_procurement(facts, decide=decide)
    assert len(seen) == 1
    assert len(seen[0]["eligible_requests"]) == len(result.history) == 2
    assert dallas_gap(result.after) == 10


def test_no_slot_keeps_a_gap(sandwiches):
    result = run_procurement(sandwiches, availability=Availability(b_slot=False, c_rush_slot=False))
    assert [q.status for q in result.history] == ["unconfirmed", "declined"]
    assert result.after.best.score.spend_cents == 12_600
    assert dallas_gap(result.after) == 25
    assert "25" in result.notes[-1]


def test_expiry_and_approval_checked_before_asking(sandwiches):
    expired = sandwiches.model_copy(update={"as_of": datetime(2026, 12, 24, 19, 30)})
    assert [q.request.supplier_id for q in run_procurement(expired).history] == ["S003"]
    unapproved = tuple(s.model_copy(update={"approved": False}) for s in expired.suppliers)
    assert run_procurement(expired.model_copy(update={"suppliers": unapproved})).history == ()


def test_supplier_timeout_does_not_trigger_retry(sandwiches, monkeypatch):
    real = procurement.request_supplier_quote

    def timeout(scenario, request, availability):
        if request.supplier_id == "S002":
            raise TimeoutError
        return real(scenario, request, availability)

    monkeypatch.setattr(procurement, "request_supplier_quote", timeout)
    result = run_procurement(sandwiches)
    assert [q.status for q in result.history] == ["unconfirmed", "full"]
    assert "timed out" in str(result.notes)
    assert dallas_gap(result.after) == 15


@pytest.mark.parametrize("issue", ["duplicate", "three", "fee", "rush_first", "order", "timeout", "skip"])
def test_rejected_requests_do_not_reach_supplier(sandwiches, monkeypatch, issue):
    def fail(*args):
        pytest.fail("A rejected request reached the supplier")

    def decide(messages):
        if issue == "timeout":
            raise TimeoutError
        if issue == "skip":
            return AIMessage(content="SKIP")
        answer = request_all(json.loads(messages[-1].content))
        call = answer.tool_calls[0]
        if issue == "duplicate":
            answer.tool_calls.append(dict(call, id="duplicate"))
        if issue == "three":
            answer.tool_calls.extend([call, call])
        if issue == "fee":
            call["args"]["fee_cents"] = 0
        if issue == "rush_first":
            call["args"].update(supplier_id="S003", service_level="rush", quantity=10)
        if issue == "order":
            call["name"] = "execute_approved_plan"
        return answer

    monkeypatch.setattr(procurement, "request_supplier_quote", fail)
    result = run_procurement(sandwiches, decide=decide)
    assert not result.history and result.after == result.before
    note = {"timeout": "timed out", "skip": "skipped"}.get(issue, "blocked")
    assert note in str(result.notes)


def test_opt_in_model_can_preview_but_cannot_change_the_plan(sandwiches):
    """Run both tools through the installed SDK, using only a local HTTP mock."""
    calls = []

    def respond(request):
        payload = json.loads(request.content)
        calls.append(payload)
        assert [t["function"]["name"] for t in payload["tools"]] == [
            "request_supplier_quote", "optimize_sourcing_plans"
        ]
        messages = payload["messages"]
        if messages[-1]["role"] == "tool":
            assert messages[-1]["tool_call_id"] == str(len(calls) - 1)
            name = "request_supplier_quote"
            args = json.loads(messages[1]["content"])["eligible_requests"][0]
        else:
            name = "optimize_sourcing_plans"
            args = {"allow_transfers": False}
        message = {"role": "assistant", "content": "", "tool_calls": [{
            "id": str(len(calls)), "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)},
        }]}
        return httpx.Response(200, json={
            "id": "mock", "model": payload["model"], "created": 1,
            "object": "chat.completion", "system_fingerprint": "test",
            "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls"}],
        })

    with httpx.Client(transport=httpx.MockTransport(respond)) as transport:
        client = openrouter.OpenRouter(api_key="local-test", client=transport)
        model = ChatOpenRouter(model="openai/gpt-6-luna", api_key="local-test", client=client)
        decide = partial(live_quote_decision, model=model)
        result = run_procurement(sandwiches, availability=Availability(b_capacity=15), decide=decide)
    assert len(calls) == 4
    first_preview = json.loads(calls[1]["messages"][-1]["content"])
    assert first_preview["plans"][0]["score"]["spend_cents"] == 12_000
    assert result.after.best.score.spend_cents == 19_900
    assert result.scenario.allow_transfers


def test_repeated_preview_is_blocked(sandwiches):
    calls = []

    def preview(messages):
        calls.append(messages)
        return AIMessage(content="", tool_calls=[{
            "id": "preview", "name": "optimize_sourcing_plans", "args": {"release": 5}
        }])

    result = run_procurement(sandwiches, decide=preview)
    assert len(calls) == 2
    assert not result.history
    assert result.after == result.before


def test_mismatched_reply_preserves_other_confirmed_terms(sandwiches, monkeypatch):
    real = procurement.request_supplier_quote
    replies = []

    def wrong_reply(scenario, request, availability):
        replies.append(real(scenario, request, availability))
        return replies[0]  # C's reply mistakenly contains B's quote.

    monkeypatch.setattr(procurement, "request_supplier_quote", wrong_reply)
    result = run_procurement(sandwiches, availability=Availability(b_capacity=15))
    assert [q.status for q in result.history] == ["partial", "unconfirmed"]
    assert result.after.best.score.spend_cents == 17_150
    assert "verify" in str(result.notes)
