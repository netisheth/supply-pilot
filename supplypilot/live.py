"""Opt-in OpenRouter access shared by the manager screen and notebooks."""

import tomllib

from pydantic import SecretStr

from supplypilot.procurement import ProcurementResult, live_quote_decision, run_procurement
from supplypilot.records import DATA, Scenario
from supplypilot.supplier import Availability

MODEL = "openai/gpt-6-luna"
MAX_REQUESTS = 4


def openrouter_model(key: str):
    """Use only the explicitly supplied key, even if a local key also exists."""
    from langchain_openrouter import ChatOpenRouter

    if not key.strip():
        raise ValueError("Missing OpenRouter key")
    return ChatOpenRouter(
        api_key=SecretStr(key.strip()), base_url="https://openrouter.ai/api/v1",
        model=MODEL, reasoning={"effort": "none"},
        max_tokens=300, timeout=30_000, max_retries=0, cache=False,
    )


def live_model():
    """Read the private local setting only when a local live run is requested."""
    try:
        with (DATA.parent / ".streamlit" / "secrets.toml").open("rb") as handle:
            return openrouter_model(tomllib.load(handle)["OPENROUTER_API_KEY"])
    except Exception:
        raise RuntimeError("Unable to initialize OpenRouter. Check the local settings.") from None


def plan_with_openrouter(scenario: Scenario, availability: Availability) -> tuple[ProcurementResult, int]:
    """Local entry point. The public demo supplies a separate, capped key."""
    return plan_with_model(scenario, availability, live_model())


def plan_with_model(scenario: Scenario, availability: Availability, model, *,
                    before_request=None) -> tuple[ProcurementResult, int]:
    """Run one comparison. Keep the model and credentials local to this call."""
    calls = 0

    def decide(messages):
        # A preview and a quote decision can each use a request in the same round.
        nonlocal calls
        if calls >= MAX_REQUESTS:
            raise RuntimeError("Model request limit reached")
        if before_request is not None:
            before_request()
        calls += 1
        return live_quote_decision(messages, model=model)

    result = run_procurement(scenario, availability=availability, decide=decide)
    return result, calls
