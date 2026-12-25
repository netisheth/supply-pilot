"""Exercise the OpenRouter controls with a local model double and temporary databases."""

import json
from unittest.mock import Mock

import pytest
from langchain_core.messages import AIMessage

from supplypilot import live, public_policy, workflow
from supplypilot.execution import transactions
from tests.test_app import assert_no_quote_controls, click, open_screen, visible_html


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
    config = Mock(return_value=None)
    monkeypatch.setattr(public_policy, "_config", config)
    invoke = factory.return_value.bind_tools.return_value.invoke
    invoke.side_effect = ask_first_eligible
    yield invoke
    config.assert_not_called()


def set_mode(app, mode):
    app.segmented_control(key="mode").set_value(mode).run()
    assert not app.exception and not app.error
    assert app.segmented_control(key="mode").value == mode


def prepare_live(tmp_path):
    app = open_screen(tmp_path)
    assert_no_quote_controls(app, "Stock check")
    click(app, "next")
    assert app.segmented_control(key="mode").value == "Saved examples"
    set_mode(app, "Live API")
    assert app.session_state["page"] == "Supplier quotes"
    assert "Live runs remaining" not in visible_html(app)
    assert not app.button(key="run_live").disabled
    assert not app.button(key="saved_quotes").disabled
    assert not app.button(key="step_0").disabled
    assert all(app.button(key=f"step_{i}").disabled for i in (2, 3, 4))
    assert not any(button.key in ("next", "review") for button in app.button)
    live.live_model.assert_not_called()
    return app


def test_mode_and_case_changes_need_an_explicit_run(tmp_path, model):
    app = prepare_live(tmp_path)
    app.selectbox(key="example").select("full").run()
    app.run()
    live.live_model.assert_not_called()
    click(app, "run_live")
    assert app.session_state["page"] == "Supplier quotes"
    assert "25 of 25 offered" in visible_html(app)
    click(app, "next")
    assert_no_quote_controls(app, "Compare plans")
    assert app.button(key="review").label == "Review $196.50 plan"
    assert model.call_count == 1
    click(app, "step_0")
    assert_no_quote_controls(app, "Stock check")
    click(app, "next")
    assert app.segmented_control(key="mode").value == "Live API"
    assert app.selectbox(key="example").value == "full"
    app.selectbox(key="example").select("partial").run()
    assert app.segmented_control(key="mode").value == "Live API"
    assert app.button(key="run_live")
    click(app, "saved_quotes")
    assert app.segmented_control(key="mode").value == "Saved examples"
    click(app, "next")
    assert app.button(key="review").label == "Review $199.00 plan"
    assert model.call_count == 1


def test_unresolved_live_notes_explain_both_suppliers(tmp_path, model):
    app = prepare_live(tmp_path)
    app.selectbox(key="example").select("limited").run()
    click(app, "run_live")
    assert "Supplier B · Only 15 units available" in app.warning[0].value
    assert "Supplier C · No rush slot" in app.warning[0].value
    assert "Uncovered units in Dallas" in app.warning[0].value


def test_review_restore_and_recovery_reuse_the_live_result(tmp_path, model):
    app = prepare_live(tmp_path)
    click(app, "run_live")
    assert model.call_count == 2
    assert any("2 model requests" in item.value for item in app.caption)
    click(app, "next")
    assert app.button(key="review").label == "Review $199.00 plan"
    app.run()
    click(app, "trace")
    assert "OpenRouter" in visible_html(app) and "Offline simulation" not in visible_html(app)
    click(app, "map_close")
    click(app, "review")
    run_id = app.session_state["run_id"]
    assert transactions(tmp_path, run_id) == []
    assert workflow.events(tmp_path, run_id)[0]["model_calls"] == 2
    restored = open_screen(tmp_path, run_id)
    assert_no_quote_controls(restored, "Review")
    assert restored.session_state["model_calls"] == 2
    click(restored, "step_1")
    assert_no_quote_controls(restored, "Supplier quotes")
    assert "15 of 25 offered" in visible_html(restored)
    click(restored, "step_3")
    restored.selectbox(key="simulation").select("B confirmation is lost").run()
    click(restored, "approve")
    click(restored, "check_status")
    assert [row["source"] for row in transactions(tmp_path, run_id)] == [
        "C002", "S001", "S002", "S003",
    ]
    click(restored, "new")
    assert_no_quote_controls(restored, "Stock check")
    click(restored, "next")
    assert restored.segmented_control(key="mode").value == "Saved examples"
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
    assert app.segmented_control(key="mode").value == "Live API"
    click(app, "saved_quotes")
    click(app, "next")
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
    assert reason in app.warning[0].value
    assert "private test value" not in app.warning[0].value
    assert "No supplier inquiries" in visible_html(app)
    click(app, "next")
    assert app.button(key="review").label == "Review $126.00 plan"
    click(app, "trace")
    assert "Target reached" not in visible_html(app)
    click(app, "map_skip")
    assert "25 units still needed" in visible_html(app)
    click(app, "map_close")
    click(app, "step_1")
    set_mode(app, "Saved examples")
    click(app, "next")
    assert app.button(key="review").label == "Review $199.00 plan"
    click(app, "step_1")
    set_mode(app, "Live API")
    assert "No supplier inquiries" in visible_html(app)
    assert model.call_count == 1
    live.live_model.assert_called_once()
