import json
from datetime import time

import httpx
import openrouter
import pytest
from langchain_openrouter import ChatOpenRouter
from pydantic import ValidationError

from supplypilot.examples import tool_example as lesson
from supplypilot.records import Scenario, load_scenarios
from supplypilot.supplier import Inquiry, ask_supplier


@pytest.fixture(scope="module")
def sandwiches():
    return load_scenarios()["P001"]


def inquiry(**changes):
    args = lesson.example_request().tool_calls[0]["args"]
    return Inquiry.model_validate(args | changes)


def test_manual_inquiry_is_read_only(sandwiches):
    initial = sandwiches.model_dump()
    reply = ask_supplier(sandwiches, inquiry())
    assert (reply.capacity, reply.unit_cents) == (25, 250)
    assert (reply.arrival, reply.fee_cents) == (time(7, 45), 800)
    assert sandwiches.model_dump() == initial
    assert ask_supplier(sandwiches, inquiry(requested_fields=["arrival"])).fee_cents is None
    a = ask_supplier(sandwiches, inquiry(supplier_id="S001"))
    assert (a.fee_cents, a.arrival) == (0, time(7, 15))


@pytest.mark.parametrize("changes", [
    {"quantity": 0}, {"quantity": True}, {"quantity": "25"}, {"quantity": 2.5},
    {"requested_fields": []}, {"requested_fields": ["order"]}, {"fee_cents": 0},
])
def test_reject_bad_arguments(changes):
    with pytest.raises(ValidationError):
        inquiry(**changes)


@pytest.mark.parametrize("changes", [
    {"supplier_id": "S999"}, {"destination_cafe_id": "C002"}, {"product_id": "P003"},
    {"quantity": 26}, {"requested_fields": ["arrival", "arrival"]},
])
def test_reject_inquiries_outside_offer(sandwiches, changes):
    with pytest.raises(ValueError):
        ask_supplier(sandwiches, inquiry(**changes))


def test_no_access_after_approval_removed(sandwiches):
    inputs = sandwiches.model_dump()
    next(s for s in inputs["suppliers"] if s["supplier_id"] == "S002")["approved"] = False
    unapproved = Scenario(**inputs)
    with pytest.raises(ValueError, match="approved"):
        ask_supplier(unapproved, inquiry())
    with pytest.raises(ValueError, match="approved"):
        lesson.check_request(unapproved, lesson.example_request())


def test_expired_quote(sandwiches):
    inputs = sandwiches.model_dump()
    inputs["as_of"] = "2026-12-24T19:30"
    with pytest.raises(ValueError, match="expired"):
        ask_supplier(Scenario(**inputs), inquiry())


@pytest.mark.parametrize("problem", ["none", "two", "write", "no_id", "wrong_supplier", "partial"])
def test_request_must_be_one_scoped_read(sandwiches, problem):
    request = lesson.example_request()
    call = request.tool_calls[0]
    if problem == "none":
        request.tool_calls.clear()
    elif problem == "two":
        request.tool_calls.append(call)
    elif problem == "write":
        call["name"] = "execute_approved_plan"
    elif problem == "no_id":
        call["id"] = None
    elif problem == "wrong_supplier":
        call["args"]["supplier_id"] = "S001"
    else:
        call["args"]["requested_fields"] = ["fee_cents"]
    with pytest.raises(ValueError):
        lesson.check_request(sandwiches, request)


def test_offline_messages(sandwiches):
    request = lesson.example_request()
    args = lesson.check_request(sandwiches, request)
    result = lesson.tool_message(request, ask_supplier(sandwiches, args))
    assert result.tool_call_id == request.tool_calls[0]["id"]
    assert "$8" in lesson.example_summary(result).text
    changed = result.model_copy(update={"content": result.content.replace('"fee_cents":800', '"fee_cents":900')})
    with pytest.raises(ValueError, match="no longer matches"):
        lesson.example_summary(changed)
    result.tool_call_id = "another-id"
    with pytest.raises(ValueError, match="match"):
        lesson.live_summary(None, [], request, result)


def test_openrouter_exchange_with_local_transport(sandwiches):
    """Exercise the installed SDK's serialization without any network access."""
    sent = []

    def respond(request):
        payload = json.loads(request.content)
        sent.append(payload)
        message = {"role": "assistant", "content": "Simulated summary"}
        if len(sent) == 1:
            args = lesson.example_request().tool_calls[0]["args"]
            message["tool_calls"] = [{
                "type": "function", "id": "local-1",
                "function": {"name": "ask_supplier", "arguments": json.dumps(args)},
            }]
        return httpx.Response(200, json={
            "id": "local", "model": payload["model"], "created": 1,
            "object": "chat.completion", "system_fingerprint": "test",
            "choices": [{"index": 0, "message": message,
                         "finish_reason": "tool_calls" if len(sent) == 1 else "stop"}],
        })

    offer = next(o for o in sandwiches.offers if o.supplier_id == "S002")
    messages = lesson.lesson_messages(offer)
    with httpx.Client(transport=httpx.MockTransport(respond)) as transport:
        client = openrouter.OpenRouter(api_key="local-test", client=transport)
        model = ChatOpenRouter(model="openai/gpt-6-luna", api_key="local-test", client=client)
        request = lesson.live_request(model, messages)
        args = lesson.check_request(sandwiches, request)
        result = lesson.tool_message(request, ask_supplier(sandwiches, args))
        answer = lesson.live_summary(model, messages, request, result)

    assert len(sent) == 2 and answer.text == "Simulated summary"
    assert sent[0]["tool_choice"]["function"]["name"] == "ask_supplier"
    assert "07:45" not in str(sent[0]["messages"])
    assert "tools" not in sent[1]
    returned = sent[1]["messages"][-1]
    assert returned["role"] == "tool" and returned["tool_call_id"] == "local-1"
    assert json.loads(returned["content"])["fee_cents"] == 800
