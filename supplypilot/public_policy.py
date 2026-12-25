"""Check shared availability without spending. Reserve only on an explicit live run."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime

import requests
import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError

from supplypilot import live
from supplypilot.procurement import ProcurementResult
from supplypilot.records import Scenario
from supplypilot.supplier import Availability

SESSION_LIMIT = 5
MAX_DAILY_LIMIT = 10
MAX_KEY_LIMIT_USD = 5
_UNAVAILABLE = "Live API is unavailable right now. Try a saved example."
_SESSION_FULL = "This session has used all five live runs. Try a saved example."
_DAY_FULL = "Today’s shared live limit has been reached. Saved examples are still available."


@dataclass(frozen=True)
class Allowance:
    """Snapshot only. Other visitors may reserve slots before this visitor clicks."""

    session: int
    shared: int | None
    available: int
    notice: str = ""
    daily_limit: int = MAX_DAILY_LIMIT


class Unavailable(Exception):
    """Safe to show a visitor. Keep service errors out of the UI and run history."""


def _config():
    """Only the public demo's own Streamlit Secrets section can enable spending."""
    try:
        settings = dict(st.secrets["public_demo"])
        if settings.get("enable_live") is not True:
            return None
        for key in ("openrouter_api_key", "upstash_token"):
            value = settings[key]
            if not isinstance(value, str) or not value.strip():
                return None
            settings[key] = value.strip()
        if not re.fullmatch(r"https://[a-z0-9-]+(?:\.[a-z0-9-]+)*\.upstash\.io/?", settings["upstash_url"]):
            return None
        limit = settings.setdefault("daily_limit", MAX_DAILY_LIMIT)
        if type(limit) is int and 1 <= limit <= MAX_DAILY_LIMIT:
            return settings
    except (FileNotFoundError, KeyError, TypeError, ValueError, StreamlitSecretNotFoundError):
        return None


def configured() -> bool:
    """Check configuration locally without contacting any service."""
    return _config() is not None


def _today():
    return datetime.now(UTC).date().isoformat()


def remaining() -> int:
    """Session allowance, subject to the shared cap checked at reservation time."""
    if st.session_state.get("public_full_day") == _today():
        return 0
    return max(0, SESSION_LIMIT - st.session_state.get("public_attempts", 0))


def _redis(settings, command, endpoint=""):
    response = requests.post(
        settings["upstash_url"].rstrip("/") + endpoint,
        headers={"Authorization": "Bearer " + settings["upstash_token"]},
        json=command, timeout=4, allow_redirects=False,
    )
    if response.status_code != 200:
        raise ValueError
    return response.json()


def _read_count(settings, day):
    result = _redis(settings, ["GET", "supply-pilot:demo:" + day])
    if not isinstance(result, dict) or set(result) != {"result"}:
        raise ValueError
    value = result["result"]
    if value is None:  # No counter yet today.
        return 0
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"0|[1-9][0-9]{0,18}", value):
        return int(value)
    raise ValueError


def _remember_count(day, count):
    # A replica can lag the reservation or a newer read in this same session.
    state = st.session_state
    previous_day, previous_count = state.get("public_usage", (None, 0))
    if previous_day == day:
        count = max(count, previous_count)
    state["public_usage"] = (day, count)
    return count


def allowance() -> Allowance:
    """Read the UTC counter without reserving a slot or contacting OpenRouter."""
    state = st.session_state
    day = _today()
    session = max(0, SESSION_LIMIT - state.get("public_attempts", 0))
    if state.get("public_full_day") == day:
        return Allowance(session, 0, 0, _DAY_FULL)
    if session == 0:
        return Allowance(0, None, 0, _SESSION_FULL)
    settings = _config()
    if settings is None:
        return Allowance(session, None, 0, _UNAVAILABLE)
    try:
        count = _read_count(settings, day)
    except Exception:
        return Allowance(session, None, 0, "Couldn’t verify live runs left. Try a saved example.")
    shared = max(0, settings["daily_limit"] - _remember_count(day, count))
    if shared == 0:
        state["public_full_day"] = day
        return Allowance(session, 0, 0, _DAY_FULL)
    return Allowance(session, shared, min(session, shared), daily_limit=settings["daily_limit"])


def _reserve(settings, day):
    """Increment and expire one UTC counter atomically across sessions and restarts."""
    key = "supply-pilot:demo:" + day
    increment, expiry = _redis(settings, [["INCR", key], ["EXPIRE", key, 172800]], "/multi-exec")
    count = increment["result"]
    if (type(count) is not int or count < 1 or increment != {"result": count}
            or type(expiry["result"]) is not int or expiry != {"result": 1}):
        raise ValueError
    return count


def _check_budget(key):
    """Verify a funded monthly or lifetime key cap before each model request."""
    try:
        response = requests.get(
            "https://openrouter.ai/api/v1/key",
            headers={"Authorization": "Bearer " + key},
            timeout=5, allow_redirects=False,
        )
        if response.status_code == 200:
            data = response.json()["data"]
            limit, left = data["limit"], data["limit_remaining"]
            if (data["limit_reset"] in ("monthly", None)
                    and type(limit) in (int, float) and 0 < limit <= MAX_KEY_LIMIT_USD
                    and type(left) in (int, float) and 0 < left <= limit):
                return
    except Exception:
        # The planner handles ordinary model failures by using confirmed facts.
        # A failed budget check must instead stop the entire public run.
        pass
    raise Unavailable(_UNAVAILABLE)


def run(scenario: Scenario, availability: Availability) -> tuple[ProcurementResult, int]:
    """One reserved attempt covers the comparison, including failures after reservation."""
    settings = _config()
    if settings is None:
        raise Unavailable(_UNAVAILABLE)
    day = _today()
    state = st.session_state
    if state.get("public_full_day") == day:
        raise Unavailable(_DAY_FULL)
    attempts = state.get("public_attempts", 0)
    if attempts >= SESSION_LIMIT:
        raise Unavailable(_SESSION_FULL)

    try:
        count = _reserve(settings, day)
    except Exception:
        # A timeout might mean the server already reserved a slot. Never retry.
        raise Unavailable(_UNAVAILABLE) from None
    _remember_count(day, count)
    if count >= settings["daily_limit"]:
        state["public_full_day"] = day
    if count > settings["daily_limit"]:
        raise Unavailable(_DAY_FULL)
    state["public_attempts"] = attempts + 1

    key = settings["openrouter_api_key"]
    try:
        model = live.openrouter_model(key)
        return live.plan_with_model(
            scenario, availability, model, before_request=lambda: _check_budget(key)
        )
    except Exception:
        raise Unavailable(_UNAVAILABLE) from None
