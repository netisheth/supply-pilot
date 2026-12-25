"""Public Streamlit entry point. No real provider, quota store or visitor files."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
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


def captions(page):
    return " ".join(item.value for item in page.caption)


@pytest.fixture(autouse=True)
def provider(monkeypatch):
    state = SimpleNamespace(count=0, reservations=0, enabled=True, lost_race=False)
    settings = dict(openrouter_api_key="public-test", upstash_url="https://test.upstash.io",
                    upstash_token="test-token", daily_limit=10)
    monkeypatch.setattr(policy, "_config", lambda: settings if state.enabled else None)
    monkeypatch.setattr(live, "live_model", Mock(side_effect=AssertionError("Local key access")))
    factory = Mock()
    state.invoke = factory.return_value.bind_tools.return_value.invoke
    state.invoke.side_effect = ask_first_eligible
    monkeypatch.setattr(live, "openrouter_model", factory)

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


def test_landing_reads_lower_limit_without_running_and_preserves_live_recovery(provider):
    provider.count = 7
    app = open_demo()
    assert app.radio(key="mode").value == "Live API"
    assert "3 live runs left" in captions(app)
    app.selectbox(key="live_example").select("full").run()
    app.selectbox(key="live_example").select("partial").run()
    assert not provider.reservations and not provider.invoke.called and not provider.http.get.called
    click(app, "run_live")
    assert "2 live runs left" in captions(app)
    assert app.button(key="review").label == "Review $199.00 plan"
    app.run()
    click(app, "trace")
    assert "OpenRouter" in visible_html(app)
    click(app, "map_close")
    click(app, "review")
    assert app.radio(key="mode").disabled
    assert "run" not in app.query_params
    app.selectbox(key="simulation").select("B confirmation is lost").run()
    click(app, "approve")
    click(app, "check_status")
    folder = app.session_state["folder"]
    rows = transactions(folder, app.session_state["run_id"])
    assert [row["source"] for row in rows] == ["C002", "S001", "S002", "S003"]
    click(app, "new")
    assert not folder.exists()
    assert "2 live runs left" in captions(app)
    assert provider.reservations == 1 and provider.invoke.call_count == 2


@pytest.mark.parametrize("case, price", [
    ("partial", "199.00"), ("full", "196.50"), ("late", "153.50"), ("limited", "171.50")
])
def test_all_examples_without_secrets_or_network(provider, case, price):
    provider.enabled = False
    app = open_demo(mode="Live API", public="false")
    assert app.radio(key="mode").value == "Saved examples"
    app.selectbox(key="example").select(case).run()
    assert app.button(key="review").label == f"Review ${price} plan"
    app.radio(key="mode").set_value("Live API").run()
    assert app.radio(key="mode").value == "Saved examples"
    assert not any(b.key == "run_live" for b in app.button)
    assert not provider.http.mock_calls and not provider.invoke.called


def test_isolated_review_cannot_be_reopened_by_url(provider):
    provider.count = 10
    first = open_demo()
    assert "shared" in captions(first)
    click(first, "select_release")
    click(first, "review")
    assert first.button(key="approve").disabled
    second = open_demo(run=first.session_state["run_id"])
    assert second.session_state["folder"] != first.session_state["folder"]
    assert second.session_state["decision"] is None
    assert second.button(key="review").label == "Review $199.00 plan"
    first.checkbox(key="consent").check().run()
    click(first, "approve")
    assert second.session_state["decision"] is None
    assert not provider.reservations


def test_last_global_run_keeps_result_then_defaults_to_saved(provider):
    provider.count = 9
    app = open_demo()
    assert "1 live run left" in captions(app)
    click(app, "run_live")
    assert app.radio(key="mode").value == "Live API"
    assert "0 live runs left" in captions(app)
    click(app, "review")
    click(app, "approve")
    click(app, "new")
    assert app.radio(key="mode").value == "Saved examples"
    assert provider.reservations == 1 and provider.invoke.call_count == 2


def test_session_limit_survives_mode_changes_and_new_simulations(provider):
    app = open_demo()
    for runs in range(5, 0, -1):
        assert f"{runs} live run" in captions(app)
        app.selectbox(key="live_example").select("full").run()
        click(app, "run_live")
        assert app.button(key="review").label == "Review $196.50 plan"
        app.radio(key="mode").set_value("Saved examples").run()
        assert app.selectbox(key="example").value == "full"
        app.radio(key="mode").set_value("Live API").run()
    assert app.radio(key="mode").value == "Saved examples"
    assert "session" in captions(app)
    assert provider.invoke.call_count == provider.reservations == 5


@pytest.mark.parametrize("race", [True, False])
def test_quota_race_or_budget_error_falls_back_to_requested_case(provider, race):
    provider.count = 9 if race else 0
    provider.lost_race = race
    provider.http.get.side_effect = TimeoutError("private error")
    app = open_demo()
    app.selectbox(key="live_example").select("full").run()
    click(app, "run_live")
    assert app.radio(key="mode").value == "Saved examples"
    assert app.button(key="review").label == "Review $196.50 plan"
    assert provider.reservations == 1 and not provider.invoke.called
    assert "private error" not in captions(app)
    assert ("shared" if race else "unavailable") in captions(app)
