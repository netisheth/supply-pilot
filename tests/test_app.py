"""Use the manager's controls with a fresh, offline database for each test."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from supplypilot import live, public_policy
from supplypilot.execution import transactions
from supplypilot.workflow import read_review, start


def open_screen(tmp_path, run_id=None):
    page = AppTest.from_file(Path(__file__).parents[1] / "app.py", default_timeout=20)
    page.session_state["folder"] = tmp_path
    if run_id:
        page.query_params["run"] = run_id
    page.run()
    assert not page.exception and not page.error
    return page


def open_comparison(tmp_path):
    app = open_screen(tmp_path)
    click(app, "step_2")
    return app


@pytest.fixture(autouse=True)
def offline_only(monkeypatch):
    def unexpected_call(*args, **kwargs):
        pytest.fail("Saved examples must not access the model or public quota")

    monkeypatch.setattr(live, "live_model", unexpected_call)
    monkeypatch.setattr(public_policy, "_config", unexpected_call)


@pytest.fixture
def app(tmp_path):
    return open_comparison(tmp_path)


def click(app, key):
    app.button(key=key).click().run()
    assert not app.exception
    assert not app.error


def visible_html(app):
    return " ".join(item.proto.body for item in app.get("html"))


def assert_no_quote_controls(app, step):
    assert app.session_state["page"] == step
    assert not app.radio and not app.segmented_control
    assert not any(box.key in ("example", "live_example") for box in app.selectbox)
    assert not any(button.key == "run_live" for button in app.button)


def test_stock_first_then_saved_quotes_and_persistent_review(tmp_path):
    app = open_screen(tmp_path)
    assert_no_quote_controls(app, "Stock check")
    assert app.session_state["result"] is None
    assert [app.button(key=f"step_{i}").label for i in range(5)] == [
        "Stock check", "Supplier quotes", "Compare plans", "Review", "Status",
    ]
    assert all(term in visible_html(app) for term in (
        "Short 105", "from Plano", "from Supplier A", "Still needed",
    ))
    click(app, "trace")
    assert "No quotes requested" in visible_html(app)
    click(app, "map_close")
    click(app, "next")
    assert app.segmented_control(key="mode").value == "Saved examples"
    assert app.selectbox(key="example").value == "partial"
    assert "15 of 25 offered" in visible_html(app) and "10 of 10 offered" in visible_html(app)
    click(app, "next")
    assert_no_quote_controls(app, "Compare plans")
    assert "run" not in app.query_params
    click(app, "review")
    assert_no_quote_controls(app, "Review")
    run_id = app.session_state["run_id"]
    assert run_id in app.query_params["run"]
    restored = open_screen(tmp_path, run_id)
    assert_no_quote_controls(restored, "Review")
    click(restored, "approve")
    assert_no_quote_controls(restored, "Status")
    rows = transactions(tmp_path, run_id)
    assert len(rows) == 4
    reopened = open_screen(tmp_path, run_id)
    assert_no_quote_controls(reopened, "Status")
    click(reopened, "new")
    assert_no_quote_controls(reopened, "Stock check")
    assert "run" not in reopened.query_params
    assert transactions(tmp_path, run_id) == rows


def test_legacy_review_without_snapshot_replays_saved_quotes_only(app, tmp_path):
    run_id = "partial-legacy"
    start(tmp_path, run_id, app.session_state["result"].scenario)
    restored = open_screen(tmp_path, run_id)
    assert_no_quote_controls(restored, "Review")
    click(restored, "step_1")
    assert_no_quote_controls(restored, "Supplier quotes")
    assert "15 of 25 offered" in visible_html(restored)
    click(restored, "next")
    assert restored.button(key="review").label == "Review $199.00 plan"
    assert transactions(tmp_path, run_id) == []


@pytest.mark.parametrize("choice, units, cents", [
    ("recommended", [20, 60, 15, 10], 19_900),
    ("cheaper", [20, 60, 15], 17_150),
    ("release", [25, 60, 15], 17_150),
])
def test_approve_selected_plan(app, tmp_path, choice, units, cents):
    if choice != "recommended":
        click(app, f"select_{choice}")
    click(app, "review")
    run_id = app.session_state["run_id"]
    assert transactions(tmp_path, run_id) == []
    if choice == "release":
        assert app.button(key="approve").disabled
        app.checkbox(key="consent").check().run()
    assert not app.button(key="approve").disabled
    click(app, "approve")
    saved = read_review(tmp_path, run_id)
    assert saved.option == choice and saved.status == "approved"
    assert saved.consent == (choice == "release")
    rows = transactions(tmp_path, run_id)
    assert [r["units"] for r in rows] == units
    assert sum(r["cents"] for r in rows) == cents
    assert all(r["status"] == "confirmed" for r in rows)
    app.run()
    assert not app.exception and transactions(tmp_path, run_id) == rows


def test_reject_sends_nothing(app, tmp_path):
    click(app, "reject")
    click(app, "confirm_reject")
    run_id = app.session_state["run_id"]
    assert read_review(tmp_path, run_id).status == "rejected"
    assert transactions(tmp_path, run_id) == []


def test_lost_reply_checks_b_before_sending_c(app, tmp_path):
    click(app, "review")
    app.selectbox(key="simulation").select("B confirmation is lost").run()
    click(app, "approve")
    run_id = app.session_state["run_id"]
    before = transactions(tmp_path, run_id)
    assert [r["status"] for r in before] == ["confirmed", "confirmed", "unknown"]
    assert "On hold" in visible_html(app)
    assert "Did Supplier B receive the order?" in visible_html(app)
    app = open_screen(tmp_path, run_id)
    assert transactions(tmp_path, run_id) == before
    click(app, "check_status")
    assert "Supplier B’s order was found" in visible_html(app)
    after = transactions(tmp_path, run_id)
    assert [r["source"] for r in after] == ["C002", "S001", "S002", "S003"]
    assert after[2] == dict(before[2], status="confirmed")
    assert all(r["status"] == "confirmed" for r in after)


def test_decline_requires_approval_for_replacement(app, tmp_path):
    click(app, "review")
    app.selectbox(key="simulation").select("B declines the order").run()
    click(app, "approve")
    run_id = app.session_state["run_id"]
    before = transactions(tmp_path, run_id)
    assert [r["status"] for r in before] == ["confirmed", "confirmed", "declined"]
    click(app, "replan")
    revised = read_review(tmp_path, run_id)
    assert revised.version == 2 and revised.status == "pending"
    assert transactions(tmp_path, run_id) == before
    click(app, "approve")
    after = transactions(tmp_path, run_id)
    assert after[:-1] == before
    assert after[-1]["source"] == "S003" and after[-1]["status"] == "confirmed"


def test_expired_quote_pauses_without_spending(app, tmp_path):
    click(app, "review")
    app.selectbox(key="simulation").select("B quote expires").run()
    click(app, "approve")
    run_id = app.session_state["run_id"]
    revised = read_review(tmp_path, run_id)
    assert revised.version == 2 and revised.status == "pending"
    assert "S002" not in revised.deadlines
    assert transactions(tmp_path, run_id) == []
    click(app, "step_1")
    assert "Supplier B’s quote has expired" in visible_html(app)
    click(app, "next")
    click(app, "review")
    click(app, "approve")
    assert [r["source"] for r in transactions(tmp_path, run_id)] == ["C002", "S001", "S003"]


def test_revisit_stock_and_inspect_quote_history(app):
    click(app, "trace")
    for text in ("100 projected · $126.00", "115 projected · $171.50", "125 projected · $199.00"):
        assert text in visible_html(app)
    click(app, "step_0")
    assert all(name in visible_html(app) for name in ("Dallas", "Plano", "Allen"))
    click(app, "next")
    app.selectbox(key="example").select("full").run()
    assert "Ask Supplier B" in visible_html(app) and "Ask Supplier C" not in visible_html(app)
    assert "60 from Supplier A" in visible_html(app)
    assert any("Supplier D · No Dallas sandwich offer" in line.value for line in app.text)
    click(app, "next")
    assert app.button(key="review").label == "Review $196.50 plan"
    assert "Needs consent" not in [button.label for button in app.button]


def test_switch_option_blocks_approval_from_an_old_tab(app, tmp_path):
    click(app, "review")
    run_id = app.session_state["run_id"]
    other_tab = open_screen(tmp_path, run_id)
    click(app, "back")
    click(app, "select_release")
    click(app, "review")
    click(other_tab, "approve")
    assert other_tab.warning and other_tab.button(key="approve").disabled
    assert transactions(tmp_path, run_id) == []
    assert read_review(tmp_path, run_id).version == 2
    app.checkbox(key="consent").check().run()
    click(app, "approve")
    assert read_review(tmp_path, run_id).consent


def test_no_replacement_when_rush_slot_is_unavailable(app, tmp_path):
    click(app, "step_1")
    app.selectbox(key="example").select("limited").run()
    click(app, "step_3")
    app.selectbox(key="simulation").select("B declines the order").run()
    click(app, "approve")
    before = transactions(tmp_path, app.session_state["run_id"])
    click(app, "replan")
    assert "No eligible replacement" in visible_html(app)
    assert transactions(tmp_path, app.session_state["run_id"]) == before
