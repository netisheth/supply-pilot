"""Public Streamlit entry point. No real provider, quota store or visitor files."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from langchain_core.messages import AIMessage
from streamlit.testing.v1 import AppTest

from supplypilot import live, public_policy as policy
from supplypilot.execution import transactions
from tests.test_app import click, visible_html
from tests.test_app_modes import ask_first_eligible
from tests.test_public_policy import budget, quota, reply


def open_demo(**query):
    page = AppTest.from_file(Path(__file__).parents[1] / "streamlit_app.py", default_timeout=20)
    page.query_params.update(query)
    page.run()
    assert not page.exception and not page.error
    return page


def messages(page):
    notices = [*page.caption, *page.warning, *page.info, *page.markdown]
    return " ".join(item.value for item in notices).replace("**", "")


@pytest.fixture(autouse=True)
def provider(monkeypatch):
    state = SimpleNamespace(count=0, reservations=0, enabled=True, lost_race=False)
    settings = dict(openrouter_api_key="public-test", upstash_url="https://test.upstash.io",
                    upstash_token="test-token", daily_limit=10)
    monkeypatch.setattr(policy, "_config", lambda: settings if state.enabled else None)
    monkeypatch.setattr(live, "live_model", Mock(side_effect=AssertionError("Local key access")))
    state.factory = Mock()
    state.invoke = state.factory.return_value.bind_tools.return_value.invoke
    state.invoke.side_effect = ask_first_eligible
    monkeypatch.setattr(live, "openrouter_model", state.factory)

    def redis(url, **kwargs):
        if url.endswith("/multi-exec"):
            state.reservations += 1
            state.count += 2 if state.lost_race else 1
            return quota(state.count)
        assert kwargs["json"][0] == "GET"
        return reply({"result": str(state.count)})

    state.http = Mock()
    state.http.post.side_effect = redis
    state.http.get.return_value = budget(limit_reset=None)
    monkeypatch.setattr(policy, "requests", state.http)
    yield state
    live.live_model.assert_not_called()


def assert_outside_quotes(app, step):
    assert app.session_state["page"] == step
    assert not app.radio and not app.segmented_control
    assert not any(box.key in ("example", "live_example") for box in app.selectbox)
    assert not any(button.key == "run_live" for button in app.button)


def assert_quotes(app, mode, case):
    assert not app.exception and not app.error
    assert app.session_state["page"] == "Supplier quotes"
    assert not app.radio and len(app.segmented_control) == 1
    selector = app.segmented_control(key="mode")
    assert set(selector.options) == {"Saved examples", "Live API"}
    assert selector.value == mode
    assert [box.key for box in app.selectbox] == ["example"]
    assert app.selectbox(key="example").value == case


def set_mode(app, mode):
    app.segmented_control(key="mode").set_value(mode).run()
    assert not app.exception and not app.error


def assert_pending_run(app, session=5, shared=10):
    offer = visible_html(app)
    assert all(text in offer for text in (
        'class="live-offer"', "Let the agent request quotes", "Live runs remaining",
        f"{session} / 5", f"{shared} / 10", "This session", "Shared today",
    ))
    assert 'class="ledger quote-table"' not in offer
    assert not app.button(key="step_0").disabled
    assert not app.button(key="saved_quotes").disabled
    assert not app.button(key="run_live").disabled
    assert all(app.button(key=f"step_{i}").disabled for i in (2, 3, 4))
    assert not any(b.key in ("next", "review") and not b.disabled for b in app.button)


def assert_partial_quotes(app):
    html = visible_html(app)
    assert all(text in html for text in (
        'class="intro quote-heading"', "How can Dallas cover the last 25?", "100 / 125",
        'class="ledger quote-table"', "15 of 25 offered", "10 still needed", "Gap covered",
        "7:45 AM", "$45.50", "$27.50", "125 of 125 sandwiches projected",
        "$199.00 total including Plano and Supplier A",
    ))


def test_stock_and_its_map_do_not_request_quotes_or_credentials(monkeypatch, provider):
    import app as manager

    planner = Mock(wraps=manager.run_procurement)
    config = Mock(return_value=None)
    monkeypatch.setattr(manager, "run_procurement", planner)
    monkeypatch.setattr(policy, "_config", config)
    app = open_demo()
    click(app, "trace")
    assert "No quotes requested" in visible_html(app)
    assert "get_inventory_position" in visible_html(app)
    assert not any(button.key in ("map_b", "map_c", "map_rank") for button in app.button)
    click(app, "map_base")
    assert "optimize_sourcing_plans" in visible_html(app)
    click(app, "map_close")
    assert_outside_quotes(app, "Stock check")
    planner.assert_not_called()
    click(app, "next")
    assert_quotes(app, "Saved examples", "partial")
    planner.assert_called_once()
    config.assert_not_called()
    provider.factory.assert_not_called()
    assert not provider.http.mock_calls


@pytest.mark.parametrize("step, page", [("step_2", "Compare plans"), ("step_3", "Review")])
def test_shortcut_from_stock_uses_saved_results_only(provider, step, page):
    app = open_demo(mode="Live API")
    click(app, step)
    assert_outside_quotes(app, page)
    key = "review" if page == "Compare plans" else "approve"
    assert "$199.00" in app.button(key=key).label
    assert not provider.http.mock_calls
    provider.factory.assert_not_called()


def test_stock_first_then_one_scenario_picker_on_quotes(provider):
    app = open_demo(mode="Live API", public="false", example="full")
    assert_outside_quotes(app, "Stock check")
    stock = next(item.proto.body for item in app.get("html") if "<table>" in item.proto.body)
    assert all(term in stock for term in ("Dallas", "Plano", "Allen", "Usable", "Short 105"))
    click(app, "next")
    assert_quotes(app, "Saved examples", "partial")
    assert_partial_quotes(app)
    assert set(app.selectbox(key="example").options) == {
        "Partial offer · Rush available", "Partial offer · No rush slot",
        "Full offer from Supplier B", "No delivery time from Supplier B",
    }
    app.selectbox(key="example").select("limited").run()
    assert "15 of 25 offered" in visible_html(app) and "No rush slot" in visible_html(app)
    click(app, "next")
    assert_outside_quotes(app, "Compare plans")
    assert "Stop after Supplier B" in visible_html(app)
    click(app, "step_1")
    assert_quotes(app, "Saved examples", "limited")
    assert not provider.http.mock_calls
    provider.factory.assert_not_called()

    set_mode(app, "Live API")
    assert_quotes(app, "Live API", "limited")
    assert_pending_run(app)
    click(app, "trace")
    assert not any(button.key in ("map_b", "map_c", "map_rank") for button in app.button)
    click(app, "map_close")
    app.selectbox(key="example").select("full").run()
    assert_quotes(app, "Live API", "full")
    assert_pending_run(app)
    click(app, "saved_quotes")
    assert_quotes(app, "Saved examples", "full")
    click(app, "step_2")
    assert app.button(key="review").label == "Review $196.50 plan"
    assert provider.http.post.called and not provider.reservations
    provider.http.get.assert_not_called()
    provider.factory.assert_not_called()


def test_live_comparison_recovery_and_new_simulation(provider):
    provider.count = 7
    app = open_demo()
    click(app, "step_1")
    set_mode(app, "Live API")
    assert_pending_run(app, shared=3)
    click(app, "run_live")
    assert_quotes(app, "Live API", "partial")
    assert "4 session runs left" in messages(app) and "2 shared today" in messages(app)
    assert "OpenRouter" in messages(app)
    assert_partial_quotes(app)
    click(app, "next")
    assert_outside_quotes(app, "Compare plans")
    assert app.button(key="review").label == "Review $199.00 plan"
    app.run()
    click(app, "trace")
    assert "OpenRouter" in visible_html(app)
    click(app, "map_close")
    click(app, "review")
    assert_outside_quotes(app, "Review")
    assert "run" not in app.query_params
    assert "Supplier B’s confirmation is lost" in app.selectbox(key="simulation").options
    app.selectbox(key="simulation").select("B confirmation is lost").run()
    click(app, "approve")
    assert_outside_quotes(app, "Status")
    folder, run_id = app.session_state["folder"], app.session_state["run_id"]
    before = transactions(folder, run_id)
    assert [row["status"] for row in before] == ["confirmed", "confirmed", "unknown"]
    click(app, "check_status")
    rows = transactions(folder, run_id)
    assert [row["source"] for row in rows] == ["C002", "S001", "S002", "S003"]
    assert rows[2] == dict(before[2], status="confirmed")
    click(app, "new")
    assert_outside_quotes(app, "Stock check")
    assert not folder.exists() and app.session_state["model_calls"] is None
    click(app, "next")
    assert_quotes(app, "Saved examples", "partial")
    set_mode(app, "Live API")
    assert_pending_run(app, session=4, shared=2)
    assert provider.reservations == 1 and provider.invoke.call_count == 2


def test_saved_live_switching_and_backtracking_preserve_distinct_results(provider):
    # The model explicitly skips inquiries so an accidental saved replay is visible.
    provider.invoke.side_effect = None
    provider.invoke.return_value = AIMessage(content="SKIP")
    app = open_demo()
    click(app, "next")
    app.selectbox(key="example").select("full").run()
    set_mode(app, "Live API")
    click(app, "run_live")
    assert "No supplier inquiries" in visible_html(app)
    click(app, "step_2")
    assert app.button(key="review").label == "Review $126.00 plan"
    click(app, "step_0")
    assert_outside_quotes(app, "Stock check")
    click(app, "next")
    assert_quotes(app, "Live API", "full")
    set_mode(app, "Saved examples")
    assert_quotes(app, "Saved examples", "full")
    assert "25 of 25 offered" in visible_html(app)
    click(app, "next")
    assert app.button(key="review").label == "Review $196.50 plan"
    click(app, "step_1")
    set_mode(app, "Live API")
    assert_quotes(app, "Live API", "full")
    assert "No supplier inquiries" in visible_html(app)
    click(app, "next")
    assert app.button(key="review").label == "Review $126.00 plan"
    assert provider.invoke.call_count == provider.reservations == 1


def test_only_uncached_scenarios_need_a_new_run(provider):
    app = open_demo()
    click(app, "step_1")
    set_mode(app, "Live API")
    click(app, "run_live")
    app.selectbox(key="example").select("full").run()
    assert_quotes(app, "Live API", "full")
    assert_pending_run(app, session=4, shared=9)
    assert provider.reservations == 1
    click(app, "run_live")
    assert "25 of 25 offered" in visible_html(app)
    app.selectbox(key="example").select("partial").run()
    assert_quotes(app, "Live API", "partial")
    assert_partial_quotes(app)
    click(app, "next")
    assert app.button(key="review").label == "Review $199.00 plan"
    assert provider.reservations == 2 and provider.invoke.call_count == 3


@pytest.mark.parametrize("case, price", [
    ("partial", "199.00"), ("full", "196.50"), ("late", "153.50"), ("limited", "171.50")
])
def test_all_examples_without_secrets_or_network(provider, case, price):
    provider.enabled = False
    app = open_demo(mode="Live API", public="false")
    click(app, "next")
    app.selectbox(key="example").select(case).run()
    set_mode(app, "Live API")
    assert_quotes(app, "Saved examples", case)
    assert "unavailable" in messages(app)
    assert not any(b.key == "run_live" for b in app.button)
    click(app, "step_2")
    assert app.button(key="review").label == f"Review ${price} plan"
    assert not provider.http.mock_calls and not provider.invoke.called


def test_isolated_review_cannot_be_reopened_or_reconfigured(provider):
    provider.count = 10
    first = open_demo()
    click(first, "step_1")
    set_mode(first, "Live API")
    assert_quotes(first, "Saved examples", "partial")
    assert "shared" in messages(first)
    click(first, "step_2")
    click(first, "select_release")
    click(first, "review")
    assert first.button(key="approve").disabled
    if not first.button(key="step_1").disabled:
        click(first, "step_1")
        assert not first.segmented_control and not first.radio and not first.selectbox
        assert not any(b.key == "run_live" for b in first.button)
        click(first, "step_3")
    second = open_demo(run=first.session_state["run_id"])
    assert_outside_quotes(second, "Stock check")
    assert second.session_state["folder"] != first.session_state["folder"]
    assert second.session_state["decision"] is None
    click(second, "next")
    click(second, "next")
    assert second.button(key="review").label == "Review $199.00 plan"
    first.checkbox(key="consent").check().run()
    click(first, "approve")
    assert second.session_state["decision"] is None
    assert not provider.reservations


def test_last_global_run_keeps_result_then_falls_back_for_new_simulation(provider):
    provider.count = 9
    app = open_demo()
    click(app, "next")
    set_mode(app, "Live API")
    assert_pending_run(app, shared=1)
    click(app, "run_live")
    assert_quotes(app, "Live API", "partial")
    assert "0 live runs left" in messages(app)
    click(app, "next")
    click(app, "review")
    click(app, "approve")
    click(app, "new")
    assert_outside_quotes(app, "Stock check")
    click(app, "next")
    app.selectbox(key="example").select("limited").run()
    set_mode(app, "Live API")
    assert_quotes(app, "Saved examples", "limited")
    assert "shared" in messages(app)
    assert provider.reservations == 1 and provider.invoke.call_count == 2


def test_session_limit_survives_new_simulations(provider):
    app = open_demo()
    for runs in range(5, 0, -1):
        assert_outside_quotes(app, "Stock check")
        click(app, "next")
        app.selectbox(key="example").select("full").run()
        set_mode(app, "Live API")
        assert_pending_run(app, session=runs, shared=runs + 5)
        click(app, "run_live")
        click(app, "next")
        assert app.button(key="review").label == "Review $196.50 plan"
        click(app, "review")
        click(app, "approve")
        click(app, "new")
    click(app, "step_1")
    set_mode(app, "Live API")
    assert_quotes(app, "Saved examples", "partial")
    assert "session has used" in messages(app)
    assert provider.invoke.call_count == provider.reservations == 5


@pytest.mark.parametrize("race", [True, False])
def test_quota_race_or_budget_error_falls_back_to_requested_case(provider, race):
    provider.count = 9 if race else 0
    provider.lost_race = race
    provider.http.get.side_effect = TimeoutError("private error")
    app = open_demo()
    click(app, "next")
    set_mode(app, "Live API")
    app.selectbox(key="example").select("full").run()
    click(app, "run_live")
    assert_quotes(app, "Saved examples", "full")
    assert ("shared" if race else "unavailable") in messages(app)
    assert "private error" not in messages(app) + visible_html(app)
    click(app, "step_2")
    assert app.button(key="review").label == "Review $196.50 plan"
    assert provider.reservations == 1 and not provider.invoke.called
