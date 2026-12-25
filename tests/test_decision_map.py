"""Follow the manager's decision map without repeating any business actions."""

import json

from supplypilot.execution import transactions
from supplypilot.workflow import events
from tests.test_app import click, open_comparison, open_screen, visible_html


def inspect_step(app, key):
    click(app, key)
    inputs, output = [json.loads(item.value) for item in app.json]
    return inputs, output


def test_partial_quote_leads_to_rush_inquiry(tmp_path):
    app = open_comparison(tmp_path)
    click(app, "trace")
    assert app.button(key="map_base").label == "Plano + Supplier A"
    assert app.button(key="map_b").label == "Ask Supplier B for 25"
    assert app.button(key="map_c").label == "Ask Supplier C for rush"
    request, reply = inspect_step(app, "map_b")
    assert "request_supplier_quote" in visible_html(app)
    assert request["supplier_id"] == "S002" and request["quantity"] == 25
    assert reply["status"] == "partial" and reply["offer"]["capacity"] == 15
    request, reply = inspect_step(app, "map_c")
    assert request["supplier_id"] == "S003" and request["quantity"] == 10
    assert request["service_level"] == "rush" and reply["status"] == "full"
    _, ranked = inspect_step(app, "map_rank")
    assert len(ranked["options"]) == 3
    click(app, "map_close")
    assert app.button(key="review").label == "Review $199.00 plan"


def test_full_quote_stops_inquiries(tmp_path):
    app = open_screen(tmp_path)
    click(app, "step_1")
    app.selectbox(key="example").select("full").run()
    click(app, "trace")
    click(app, "map_c")
    assert not app.json
    assert any("No tool was called" in c.value for c in app.caption)
    inputs, result = inspect_step(app, "map_skip")
    assert inputs["uncovered_units"] == 0 and result["stop_inquiries"]


def test_manager_consent_is_recorded_for_the_selected_plan(tmp_path):
    app = open_comparison(tmp_path)
    click(app, "select_release")
    click(app, "review")
    app.checkbox(key="consent").check().run()
    click(app, "approve")
    click(app, "trace")
    inputs, decision = inspect_step(app, "map_v1_decision")
    assert inputs["option"] == "release" and inputs["consent"]
    assert decision["status"] == "approved" and decision["consent"]


def test_rejection_has_no_execution_steps(tmp_path):
    app = open_comparison(tmp_path)
    click(app, "reject")
    click(app, "confirm_reject")
    click(app, "trace")
    inputs, decision = inspect_step(app, "map_v1_decision")
    assert not inputs["approve"] and decision["status"] == "rejected"
    assert not any(b.key and b.key.startswith("map_v1_action_") for b in app.button)


def test_expired_quote_shows_second_pause_without_orders(tmp_path):
    app = open_comparison(tmp_path)
    click(app, "review")
    run_id = app.session_state["run_id"]
    click(app, "trace")
    _, pause = inspect_step(app, "map_v1_review")
    assert pause["status"] == "pending" and pause["checkpoint"]
    click(app, "map_close")
    app.selectbox(key="simulation").select("B quote expires").run()
    click(app, "approve")
    click(app, "trace")
    _, decision = inspect_step(app, "map_v1_decision")
    assert decision["reason"] == "quote_expired" and decision["version"] == 2
    _, pause = inspect_step(app, "map_v2_review")
    assert pause["status"] == "pending"
    assert not transactions(tmp_path, run_id)


def test_decline_keeps_original_decision_and_replacement_separate(tmp_path):
    app = open_comparison(tmp_path)
    click(app, "review")
    app.selectbox(key="simulation").select("B declines the order").run()
    click(app, "approve")
    click(app, "replan")
    click(app, "trace")
    _, decision = inspect_step(app, "map_v1_decision")
    assert decision["status"] == "approved"
    _, order = inspect_step(app, "map_v1_action_2")
    assert order["transaction"]["status"] == "declined"
    _, replacement = inspect_step(app, "map_v2_review")
    assert replacement["status"] == "pending"
    assert replacement["plan"]["score"]["spend_cents"] == 2_750


def test_recovered_order_shows_original_lost_reply_after_reload(tmp_path, monkeypatch):
    app = open_comparison(tmp_path)
    click(app, "review")
    app.selectbox(key="simulation").select("B confirmation is lost").run()
    click(app, "approve")
    run_id = app.session_state["run_id"]
    click(app, "trace")
    assert "Confirmation missing" in visible_html(app)
    assert app.button(key="map_v1_hold_S003").label == "Supplier C on hold"
    assert not any(b.key and "lookup" in b.key for b in app.button)
    click(app, "map_close")
    click(app, "check_status")
    saved_rows = transactions(tmp_path, run_id)
    saved_events = events(tmp_path, run_id)

    def no_replay(*args, **kwargs):
        raise AssertionError("Restoring or inspecting a saved run must not repeat procurement")

    monkeypatch.setattr("supplypilot.procurement.run_procurement", no_replay)
    monkeypatch.setattr("supplypilot.supplier.request_supplier_quote", no_replay)
    app = open_screen(tmp_path, run_id)
    click(app, "trace")
    assert "Order recovered" in visible_html(app)
    assert app.button(key="map_v1_action_3").label == "Order from Supplier C"
    _, order = inspect_step(app, "map_v1_action_2")
    assert order["transaction"]["status"] == "unknown"
    lookups = [b.key for b in app.button if b.key and b.key.startswith("map_v1_lookup_")]
    assert len(lookups) == 1
    request, reply = inspect_step(app, lookups[0])
    assert request["transaction_id"] == order["transaction"]["transaction_id"]
    assert reply["status"] == "confirmed"
    click(app, "map_status")
    click(app, "map_close")
    assert transactions(tmp_path, run_id) == saved_rows
    assert events(tmp_path, run_id) == saved_events


def test_pending_approval_keeps_checkbox_and_simulation_separate_from_execution(tmp_path):
    app = open_comparison(tmp_path)
    click(app, "select_release")
    click(app, "review")
    app.selectbox(key="simulation").select("B declines the order").run()
    click(app, "trace")
    assert "Explicit consent required" in visible_html(app)
    assert any("Supplier B declines the order" in item.value for item in app.caption)
    assert not any(b.key and "action_" in b.key for b in app.button)
    click(app, "map_close")
    app.checkbox(key="consent").check().run()
    click(app, "trace")
    assert "Consent checked" in visible_html(app)
    click(app, "map_close")
    assert app.checkbox(key="consent").value
    assert app.selectbox(key="simulation").value == "B declines the order"
    assert not transactions(tmp_path, app.session_state["run_id"])


def test_new_c_quote_and_rejected_replacement_do_not_change_confirmations(tmp_path):
    app = open_screen(tmp_path)
    click(app, "step_1")
    app.selectbox(key="example").select("full").run()
    click(app, "step_3")
    app.selectbox(key="simulation").select("B declines the order").run()
    click(app, "approve")
    run_id = app.session_state["run_id"]
    original = transactions(tmp_path, run_id)
    click(app, "replan")
    click(app, "reject")
    click(app, "confirm_reject")
    click(app, "trace")
    assert app.button(key="map_v2_quote_0").label == "Ask Supplier C for a replacement"
    inputs, reply = inspect_step(app, "map_v2_quote_0")
    assert inputs["supplier_id"] == "S003" and reply["status"] == "full"
    _, status = inspect_step(app, "map_status")
    assert "Replacement declined" in visible_html(app)
    assert status["transactions"] == original
