"""Exercise the OpenRouter controls with a local model double and temporary databases."""

import json
from unittest.mock import Mock

import pytest
from langchain_core.messages import AIMessage

from supplypilot import live, workflow
from supplypilot.execution import transactions
from tests.test_app import click, open_screen, visible_html


def ask_first_eligible(messages, **kwargs):
    facts = json.loads(messages[1].content)
    return AIMessage(content="", tool_calls=[{
        "name": "request_supplier_quote", "id": "local", "args": facts["eligible_requests"][0],
    }])


@pytest.fixture
def model(monkeypatch):
    # Intercept construction before any credential lookup or network access.
    factory = Mock()
    monkeypatch.setattr(live, "live_model", factory)
    invoke = factory.return_value.bind_tools.return_value.invoke
    invoke.side_effect = ask_first_eligible
    return invoke


def prepare_live(tmp_path):
    app = open_screen(tmp_path)
    assert app.radio(key="mode").value == "Offline"
    app.radio(key="mode").set_value("Live API").run()
    assert not app.exception
    assert "Up to 4 paid requests" in visible_html(app)
    assert app.button(key="trace").disabled
    assert not any(button.key == "review" for button in app.button)
    return app


def test_mode_and_case_changes_need_an_explicit_run(tmp_path, model):
    app = prepare_live(tmp_path)
    app.selectbox(key="live_example").select("full").run()
    app.run()
    live.live_model.assert_not_called()
    click(app, "run_live")
    assert app.button(key="review").label == "Review $196.50 plan"
    assert model.call_count == 1
    click(app, "step_0")
    app.selectbox(key="example").select("partial").run()
    assert app.radio(key="mode").value == "Live API"
    assert app.button(key="run_live")
    app.radio(key="mode").set_value("Offline").run()
    click(app, "next")
    click(app, "next")
    assert app.button(key="review").label == "Review $199.00 plan"
    assert model.call_count == 1


def test_unresolved_live_notes_explain_both_suppliers(tmp_path, model):
    app = prepare_live(tmp_path)
    app.selectbox(key="live_example").select("limited").run()
    click(app, "run_live")
    assert "Supplier B · Only 15 units available" in app.warning[0].value
    assert "Supplier C · No rush slot" in app.warning[0].value
    assert "Uncovered units in Dallas" in app.warning[0].value


def test_review_restore_and_recovery_reuse_the_live_result(tmp_path, model):
    app = prepare_live(tmp_path)
    click(app, "run_live")
    assert model.call_count == 2
    assert app.button(key="review").label == "Review $199.00 plan"
    assert any("2 model requests" in item.value for item in app.caption)
    app.run()
    click(app, "trace")
    assert "OpenRouter" in visible_html(app) and "Offline simulation" not in visible_html(app)
    click(app, "map_close")
    click(app, "review")
    run_id = app.session_state["run_id"]
    assert transactions(tmp_path, run_id) == []
    assert workflow.events(tmp_path, run_id)[0]["model_calls"] == 2
    restored = open_screen(tmp_path, run_id)
    assert restored.radio(key="mode").disabled
    assert restored.radio(key="mode").value == "Live API"
    restored.selectbox(key="simulation").select("B confirmation is lost").run()
    click(restored, "approve")
    click(restored, "check_status")
    assert [row["source"] for row in transactions(tmp_path, run_id)] == [
        "C002", "S001", "S002", "S003",
    ]
    click(restored, "new")
    assert restored.radio(key="mode").value == "Offline"
    assert model.call_count == 2
    live.live_model.assert_called_once()


def test_missing_key_stays_on_setup_without_exposing_credentials(tmp_path, model):
    live.live_model.side_effect = RuntimeError("private test value")
    app = prepare_live(tmp_path)
    app.button(key="run_live").click().run()
    assert not app.exception
    assert "OPENROUTER_API_KEY" in app.error[0].value
    assert "private test value" not in app.error[0].value
    app.run()
    app.radio(key="mode").set_value("Offline").run()
    assert app.button(key="review").label == "Review $199.00 plan"
    live.live_model.assert_called_once()
    model.assert_not_called()


@pytest.mark.parametrize("response, reason", [
    (AIMessage(content="SKIP"), "skipped"),
    (TimeoutError("private test value"), "timed out"),
    (RuntimeError("private test value"), "failed"),
    (AIMessage(content="unexpected"), "blocked"),
])
def test_no_quote_does_not_silently_run_the_offline_policy(tmp_path, model, response, reason):
    model.side_effect = [response]
    app = prepare_live(tmp_path)
    click(app, "run_live")
    assert app.button(key="review").label == "Review $126.00 plan"
    assert reason in app.warning[0].value
    assert "private test value" not in app.warning[0].value
    click(app, "step_1")
    assert "No supplier inquiries" in visible_html(app)
    click(app, "trace")
    assert "Target reached" not in visible_html(app)
    click(app, "map_skip")
    assert "25 units still needed" in visible_html(app)
    click(app, "map_close")
    app.radio(key="mode").set_value("Offline").run()
    assert app.button(key="review").label == "Review $199.00 plan"
    assert model.call_count == 1
