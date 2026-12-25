"""Opt-in OpenRouter access shared by the manager screen and notebooks."""

import tomllib

from pydantic import SecretStr

from supplypilot.procurement import ProcurementResult, live_quote_decision, run_procurement
from supplypilot.records import DATA, Scenario
from supplypilot.supplier import Availability

MODEL = "openai/gpt-6-luna"


def live_model():
    """Read the private local setting only when a live run is requested."""
    try:
        from langchain_openrouter import ChatOpenRouter

        with (DATA.parent / ".streamlit" / "secrets.toml").open("rb") as handle:
            value = tomllib.load(handle)["OPENROUTER_API_KEY"].strip()
        if not value:
            raise ValueError
        return ChatOpenRouter(
            api_key=SecretStr(value), base_url="https://openrouter.ai/api/v1",
            model=MODEL, reasoning={"effort": "none"},
            max_tokens=300, timeout=30_000, max_retries=0, cache=False,
        )
    except Exception:
        raise RuntimeError("Unable to initialize OpenRouter. Check the local settings.") from None


def plan_with_openrouter(scenario: Scenario, availability: Availability) -> tuple[ProcurementResult, int]:
    """Run one comparison. Keep the model and credentials local to this call."""
    model = live_model()
    calls = 0

    def decide(messages):
        # A preview and a quote decision can each use a request in the same round.
        nonlocal calls
        calls += 1
        return live_quote_decision(messages, model=model)

    result = run_procurement(scenario, availability=availability, decide=decide)
    return result, calls
