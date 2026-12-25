"""Notebook 03. One tool exchange and its sanitized offline replay."""

import json

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langsmith import tracing_context

# Keep the same import for the optional live exercises in notebooks 03 and 04.
from supplypilot.live import live_model
from supplypilot.records import Offer, Scenario
from supplypilot.supplier import INQUIRY_TOOL as TOOL
from supplypilot.supplier import Inquiry, validate_inquiry


def lesson_messages(offer: Offer):
    """Only the visible synthetic offer and the question go to the model."""
    return [
        SystemMessage(content=(
            "This is a synthetic café exercise. Request ask_supplier once for the missing "
            "arrival and fee_cents. Use the supplied IDs. Never invent terms or place an order. "
            "After the tool returns, summarize the quantity, guaranteed Dallas time and "
            "delivery fee in dollars in one sentence. State whether it meets the 08:00 cutoff."
        )),
        HumanMessage(content=(
            "Dallas needs 25 sandwiches from simulated supplier B. "
            "Here is the visible offer in cents and local time. " + offer.model_dump_json()
        )),
    ]


def example_request() -> AIMessage:
    """Validated GPT-6 Luna request from Dec 24, 2026, with a local replacement ID."""
    return AIMessage(content="", tool_calls=[{
        "name": "ask_supplier",
        "id": "example-b-01",
        "args": {
            "product_id": "P001", "supplier_id": "S002", "destination_cafe_id": "C001",
            "quantity": 25, "requested_fields": ["arrival", "fee_cents"],
        },
    }])


def check_request(scenario: Scenario, message: AIMessage) -> Inquiry:
    """Accept exactly one in-scope request. This step does not execute the tool."""
    if message.invalid_tool_calls or len(message.tool_calls) != 1:
        raise ValueError("Expected one well-formed tool call")
    call = message.tool_calls[0]
    if call["name"] != "ask_supplier" or not (call.get("id") or "").strip():
        raise ValueError("Expected ask_supplier with a call ID")
    # Pydantic checks the shape of the arguments. The next check looks up
    # the offer and verifies that the requested quantity is allowed.
    inquiry = Inquiry.model_validate(call["args"])
    validate_inquiry(scenario, inquiry)
    if (inquiry.product_id, inquiry.supplier_id, inquiry.destination_cafe_id, inquiry.quantity) != (
        "P001", "S002", "C001", 25
    ) or set(inquiry.requested_fields) != {"arrival", "fee_cents"}:
        raise ValueError("Request outside the Dallas exercise")
    return inquiry


def tool_message(request: AIMessage, reply: Offer) -> ToolMessage:
    """Match the result to the original tool call by ID."""
    return ToolMessage(
        name="ask_supplier", tool_call_id=request.tool_calls[0]["id"],
        content=reply.model_dump_json(),
    )


def example_summary(result: ToolMessage) -> AIMessage:
    """Replay the recorded Dec 24 response only for the corresponding tool result."""
    quote = json.loads(result.content)
    expected = {
        "product_id": "P001", "destination_cafe_id": "C001", "supplier_id": "S002",
        "arrival": "07:45:00", "fee_cents": 800, "capacity": 25, "unit_cents": 250,
    }
    if any(quote.get(key) != value for key, value in expected.items()):
        raise ValueError("The recorded response no longer matches the tool result")
    return AIMessage(content=(
        "The 25 sandwiches are guaranteed to arrive in Dallas at 07:45, "
        "with an $8.00 delivery fee; this meets the 08:00 cutoff."
    ))


def live_request(model, messages) -> AIMessage:
    """Require a single inquiry for this lesson. There is no autonomous tool loop."""
    try:
        bound = model.bind_tools([TOOL], tool_choice="ask_supplier", parallel_tool_calls=False)
        with tracing_context(enabled=False):
            return bound.invoke(messages, retries=None)
    except Exception:
        raise RuntimeError("OpenRouter request failed. No tool was executed.") from None


def live_summary(model, messages, request: AIMessage, result: ToolMessage) -> AIMessage:
    if result.tool_call_id != request.tool_calls[0]["id"]:
        raise ValueError("Tool result does not match the original request")
    try:
        with tracing_context(enabled=False):
            answer = model.invoke([*messages, request, result], retries=None)
    except Exception:
        raise RuntimeError("OpenRouter summary failed. The Python quote is still available.") from None
    if answer.tool_calls or answer.invalid_tool_calls or not answer.text.strip():
        raise ValueError("Expected a final text response. No further tool calls will run.")
    return answer
