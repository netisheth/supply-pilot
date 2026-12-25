"""Exercise public limits with in-memory credentials and no network access."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from langchain_core.messages import AIMessage

from supplypilot import live, public_policy as policy
from supplypilot.records import load_scenarios
from supplypilot.supplier import Availability
from tests.test_app_modes import ask_first_eligible


def reply(body, status=200):
    response = Mock(status_code=status)
    response.json.return_value = body
    return response


def quota(count):
    return reply([{"result": count}, {"result": 1}])


def budget(**changes):
    data = {"limit": 5, "limit_remaining": 1.45, "limit_reset": "monthly"}
    return reply({"data": data | changes})


@pytest.fixture
def demo(monkeypatch):
    settings = {
        "enable_live": True, "openrouter_api_key": "public-test",
        "upstash_url": "https://test.upstash.io/", "upstash_token": "redis-test",
    }
    streamlit = SimpleNamespace(
        secrets={"public_demo": settings, "OPENROUTER_API_KEY": "private-test"}, session_state={}
    )
    monkeypatch.setattr(policy, "st", streamlit)
    monkeypatch.setattr(policy, "_today", lambda: "2026-12-25")
    http = Mock()
    http.post.return_value = quota(1)
    http.get.return_value = budget()
    monkeypatch.setattr(policy, "requests", http)
    monkeypatch.setattr(live, "live_model", Mock(side_effect=AssertionError("Local key access")))
    factory = Mock()
    monkeypatch.setattr(live, "openrouter_model", factory)
    invoke = factory.return_value.bind_tools.return_value.invoke
    invoke.side_effect = ask_first_eligible
    sandwich = load_scenarios()["P001"]
    return SimpleNamespace(
        settings=settings, http=http, factory=factory, invoke=invoke,
        run=lambda: policy.run(sandwich, Availability(b_capacity=15)),
    )


def test_one_reserved_run_verifies_each_model_request(demo):
    assert policy.configured() and policy.remaining() == 5
    assert not demo.http.mock_calls
    demo.http.get.side_effect = [budget(limit_reset=None), budget(limit=2.0)]
    result, count = demo.run()
    assert result.after.best.score.spend_cents == 19_900
    assert count == demo.invoke.call_count == demo.http.get.call_count == 2
    assert policy.remaining() == 4
    key = "supply-pilot:demo:2026-12-25"
    demo.http.post.assert_called_once_with(
        "https://test.upstash.io/multi-exec", headers={"Authorization": "Bearer redis-test"},
        json=[["INCR", key], ["EXPIRE", key, 172800]], timeout=4, allow_redirects=False,
    )
    demo.http.get.assert_called_with(
        "https://openrouter.ai/api/v1/key", headers={"Authorization": "Bearer public-test"},
        timeout=5, allow_redirects=False,
    )
    demo.factory.assert_called_once_with("public-test")
    live.live_model.assert_not_called()
    assert "public-test" not in str(policy.st.session_state)
    assert "public-test" not in str(result)


@pytest.mark.parametrize("change", [
    {"enable_live": False}, {"enable_live": 1}, {"upstash_token": "  "},
    {"openrouter_api_key": ""}, {"upstash_url": "http://test.upstash.io"},
    {"upstash_url": "https://test.upstash.io.evil.invalid"},
    {"upstash_url": "https://test.upstash.io/?url=another"},
    {"daily_limit": 0}, {"daily_limit": 11}, {"daily_limit": True}, {"daily_limit": 5.0},
])
def test_invalid_settings_do_not_fall_back_to_private_key(demo, change):
    demo.settings.update(change)
    assert not policy.configured()
    with pytest.raises(policy.Unavailable):
        demo.run()
    assert not demo.http.mock_calls
    demo.factory.assert_not_called()
    live.live_model.assert_not_called()


def test_missing_public_section_disables_live(monkeypatch):
    monkeypatch.setattr(policy.st, "secrets", {"OPENROUTER_API_KEY": "private-test"})
    assert not policy.configured()


def test_failed_attempts_consume_session_allowance(demo):
    demo.factory.side_effect = RuntimeError("public-test")
    for _ in range(5):
        with pytest.raises(policy.Unavailable, match="unavailable") as error:
            demo.run()
        assert "public-test" not in str(error.value)
    assert policy.remaining() == 0
    with pytest.raises(policy.Unavailable, match="session"):
        demo.run()
    assert demo.http.post.call_count == demo.factory.call_count == 5


def test_global_limit_survives_new_sessions_and_resets_on_utc_day(demo, monkeypatch):
    demo.http.post.side_effect = [quota(10), quota(11), quota(1)]
    demo.run()
    assert policy.remaining() == 0
    policy.st.session_state.clear()
    for _ in range(2):
        with pytest.raises(policy.Unavailable, match="shared"):
            demo.run()
    assert policy.remaining() == 0
    assert demo.http.post.call_count == 2 and demo.factory.call_count == 1
    monkeypatch.setattr(policy, "_today", lambda: "2026-12-26")
    assert policy.remaining() == 5
    demo.run()
    assert demo.http.post.call_args.kwargs["json"][0][1] == "supply-pilot:demo:2026-12-26"


def test_owner_can_reduce_shared_limit(demo):
    demo.settings["daily_limit"] = 4
    demo.http.post.return_value = quota(5)
    with pytest.raises(policy.Unavailable, match="shared"):
        demo.run()
    assert policy.remaining() == 0
    demo.factory.assert_not_called()


@pytest.mark.parametrize("response", [
    TimeoutError("redis-test"), reply([], status=307), reply({"error": "redis-test"}),
    quota(True), quota(0), quota(1.5), reply([{"result": 1}, {"result": False}]),
    reply([{"result": 1, "error": "redis-test"}, {"result": 1}]),
])
def test_unverified_reservation_never_falls_back_or_retries(demo, response):
    demo.http.post.side_effect = [response]
    with pytest.raises(policy.Unavailable) as error:
        demo.run()
    assert "redis-test" not in str(error.value)
    demo.http.post.assert_called_once()
    demo.http.get.assert_not_called()
    demo.factory.assert_not_called()


@pytest.mark.parametrize("response", [
    TimeoutError("public-test"), reply({}, status=302), reply({"data": {}}),
    budget(limit=None), budget(limit=5.01), budget(limit=True),
    budget(limit_remaining=-1), budget(limit_remaining=0), budget(limit_remaining=5.01),
    budget(limit_remaining="1"), budget(limit_reset="daily"), budget(limit_reset="weekly"),
])
def test_unsafe_or_unverified_key_stops_before_first_paid_call(demo, response):
    demo.http.get.side_effect = [response]
    with pytest.raises(policy.Unavailable) as error:
        demo.run()
    assert "public-test" not in str(error.value)
    assert policy.remaining() == 4
    demo.http.get.assert_called_once()
    demo.invoke.assert_not_called()


def test_key_exhaustion_mid_run_blocks_next_request(demo):
    demo.http.get.side_effect = [budget(), budget(limit_remaining=0)]
    with pytest.raises(policy.Unavailable):
        demo.run()
    demo.invoke.assert_called_once()
    demo.http.post.assert_called_once()
    assert policy.remaining() == 4


def test_request_ceiling_survives_a_longer_agent_loop(demo, monkeypatch):
    def excessive_calls(scenario, *, availability, decide):
        for _ in range(5):
            decide([])

    monkeypatch.setattr(live, "run_procurement", excessive_calls)
    demo.invoke.side_effect = None
    demo.invoke.return_value = AIMessage(content="SKIP")
    with pytest.raises(policy.Unavailable):
        demo.run()
    assert demo.invoke.call_count == demo.http.get.call_count == 4
    assert all(call.kwargs["retries"] is None for call in demo.invoke.call_args_list)


def test_public_model_uses_only_the_selected_key_and_bounded_settings(monkeypatch):
    import langchain_openrouter

    constructor = Mock()
    monkeypatch.setattr(langchain_openrouter, "ChatOpenRouter", constructor)
    monkeypatch.setenv("OPENROUTER_API_KEY", "local-test")
    with pytest.raises(ValueError):
        live.openrouter_model("  ")
    constructor.assert_not_called()
    live.openrouter_model("public-test")
    args = constructor.call_args.kwargs
    assert args["api_key"].get_secret_value() == "public-test"
    assert "public-test" not in repr(args)
    assert args["max_tokens"] == 300 and args["timeout"] == 30_000
    assert args["max_retries"] == 0 and not args["cache"]


def test_provider_timeout_is_safe_and_does_not_retry(demo):
    demo.invoke.side_effect = TimeoutError("public-test")
    result, calls = demo.run()
    assert calls == 1 and policy.remaining() == 4
    assert "timed out" in str(result.notes) and "public-test" not in str(result)
    demo.http.post.assert_called_once()
    demo.invoke.assert_called_once()


@pytest.mark.parametrize("count, shared", [(None, 10), ("0", 10), (1, 9), ("8", 2)])
def test_allowance_reads_shared_counter_without_reserving_or_calling_model(demo, count, shared):
    demo.http.post.return_value = reply({"result": count})
    snapshot = policy.allowance()
    assert snapshot == policy.Allowance(5, shared, min(5, shared), "")
    with pytest.raises(AttributeError):
        snapshot.shared = 0
    demo.http.post.assert_called_once_with(
        "https://test.upstash.io", headers={"Authorization": "Bearer redis-test"},
        json=["GET", "supply-pilot:demo:2026-12-25"], timeout=4, allow_redirects=False,
    )
    assert policy.remaining() == 5
    demo.http.get.assert_not_called()
    demo.factory.assert_not_called()


def test_allowance_honors_lower_limit_and_remembers_exhaustion_until_utc_midnight(demo, monkeypatch):
    demo.settings["daily_limit"] = 3
    demo.http.post.side_effect = [reply({"result": "2"}), reply({"result": "4"}), reply({"result": None})]
    assert policy.allowance() == policy.Allowance(5, 1, 1, daily_limit=3)
    empty = policy.allowance()
    assert empty.shared == empty.available == 0 and "shared" in empty.notice
    assert policy.allowance() == empty
    with pytest.raises(policy.Unavailable, match="shared"):
        demo.run()
    assert demo.http.post.call_count == 2
    monkeypatch.setattr(policy, "_today", lambda: "2026-12-26")
    assert policy.allowance() == policy.Allowance(5, 3, 3, daily_limit=3)
    assert demo.http.post.call_args.kwargs["json"] == ["GET", "supply-pilot:demo:2026-12-26"]
    demo.http.get.assert_not_called()


def test_stale_replica_read_cannot_undo_a_reservation_or_a_newer_read(demo, monkeypatch):
    demo.http.post.side_effect = [
        quota(7), reply({"result": None}), reply({"result": "9"}), reply({"result": "6"}),
        reply({"result": None}),
    ]
    demo.run()
    assert policy.allowance() == policy.Allowance(4, 3, 3)
    assert policy.allowance() == policy.Allowance(4, 1, 1)
    assert policy.allowance() == policy.Allowance(4, 1, 1)
    monkeypatch.setattr(policy, "_today", lambda: "2026-12-26")
    assert policy.allowance() == policy.Allowance(4, 10, 4)


@pytest.mark.parametrize("response", [
    TimeoutError("redis-test"), reply({"result": None}, status=302), reply({}), reply([]),
    reply({"result": 0, "error": "redis-test"}), reply({"result": True}), reply({"result": -1}),
    reply({"result": "-1"}), reply({"result": 1.0}), reply({"result": ""}), reply({"result": "9.5"}),
])
def test_unknown_shared_allowance_disables_live_without_using_a_slot(demo, response):
    demo.http.post.side_effect = [response, reply({"result": "1"})]
    status = policy.allowance()
    assert status.session == 5 and status.shared is None and status.available == 0
    assert status.notice and "redis-test" not in status.notice
    assert policy.allowance() == policy.Allowance(5, 9, 5)
    demo.http.get.assert_not_called()
    demo.factory.assert_not_called()


def test_missing_config_or_empty_session_needs_no_network(demo):
    demo.settings.pop("upstash_token")
    unavailable = policy.allowance()
    assert unavailable.session == 5 and unavailable.shared is None
    assert unavailable.available == 0 and "unavailable" in unavailable.notice
    demo.settings["upstash_token"] = "redis-test"
    policy.st.session_state["public_attempts"] = 5
    empty = policy.allowance()
    assert empty.session == empty.available == 0 and "session" in empty.notice
    assert not demo.http.mock_calls


def test_last_slot_can_disappear_between_snapshot_and_click(demo):
    demo.http.post.side_effect = [reply({"result": "9"}), quota(11)]
    assert policy.allowance().available == 1
    with pytest.raises(policy.Unavailable, match="shared"):
        demo.run()
    assert policy.allowance().available == 0
    assert demo.http.post.call_count == 2
    demo.http.get.assert_not_called()
    demo.factory.assert_not_called()
