"""Run with .venv/bin/python -m streamlit run app.py from the project folder."""

from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import streamlit as st
from pydantic import TypeAdapter

from supplypilot import execution, live, public_policy, workflow
from supplypilot.compare import money
from supplypilot.procurement import ProcurementResult, run_procurement
from supplypilot.records import Scenario, load_scenarios
from supplypilot.sourcing import manager_options, optimize_sourcing_plans
from supplypilot.supplier import Availability
from supplypilot.ui import map_view, views

ROOT = Path(__file__).parent
STYLES = ROOT / "supplypilot" / "ui" / "styles"
saved_result = TypeAdapter(ProcurementResult)
STEPS = ["Stock check", "Supplier quotes", "Compare plans", "Review", "Status"]
CASES = {
    "partial": ("Partial offer · Rush available", Availability(b_capacity=15)),
    "limited": ("Partial offer · No rush slot", Availability(b_capacity=15, c_rush_slot=False)),
    "full": ("Full offer from {b}", Availability()),
    "late": ("No delivery time from {b}", Availability(b_slot=False)),
}
SAVED = "Saved examples"
LIVE = "Live API"
SIMULATIONS = {
    "All confirmations arrive": "normal",
    "B confirmation is lost": "lose_b_reply",
    "B declines the order": "decline_b",
    "B quote expires": "expire",
}

# Streamlit resolves this proxy separately for each visitor, including callbacks.
s = st.session_state


# region Start or restore a simulation

def begin(case="partial", run_id=None):
    """Start offline or restore a saved result. Neither path calls OpenRouter."""
    if s.public:
        # A new simulation replaces only this session's disposable SQLite files.
        # Keep the handle alive across reruns and the quota outside that folder.
        if "sandbox" in s:
            s.sandbox.cleanup()
        s.sandbox = TemporaryDirectory(prefix="supplypilot-")
        s.folder = Path(s.sandbox.name)
        run_id = None
    # Quotes are per simulation. Starting over never resets the public quota.
    s.quotes = {}
    for key in ("fallback", "live_notice", "mode", "example", "quota"):
        s.pop(key, None)
    decision = workflow.read_review(s.folder, run_id) if run_id else None
    s.case = case
    s.availability = CASES[case][1]
    history = workflow.events(s.folder, run_id) if run_id else []
    snapshot = next((e for e in history if e["kind"] == "planning"), None)
    s.replayed = decision is not None and snapshot is None
    # Older snapshots were all offline. Store the request count, never the client.
    s.model_calls = snapshot.get("model_calls") if snapshot else None
    if snapshot:
        # Reopen the actual quotes, even if the CSVs have changed since review.
        s.initial = Scenario.model_validate(snapshot["initial"])
        s.result = saved_result.validate_python(snapshot["result"])
    else:
        original = load_scenarios()["P001"]
        s.initial = original.at(original.as_of.replace(hour=19, minute=10))
        # Stock check uses the catalog alone. Only old reviews without a
        # planning snapshot need a deterministic replay to recover their quotes.
        s.result = run_procurement(s.initial, availability=s.availability) if s.replayed else None
    s.before = s.result.before if s.result else optimize_sourcing_plans(s.initial)
    s.options = s.result.options if s.result else ()
    s.run_id = run_id or f"{case}-{uuid4().hex[:12]}"
    s.decision = decision
    s.choice = "recommended"
    s.checked_id = next((e["transaction_id"] for e in history
                         if e["kind"] == "lookup" and e["status"] == "confirmed"), None)
    s.map_open = False
    s.rejecting = False
    s.page = "Stock check"
    if decision:
        # A browser refresh restores the saved decision, never resubmits an order.
        s.choice = decision.option
        s.options = manager_options(decision.scenario)
        s.page = "Review" if decision.status == "pending" else "Status"


def restart():
    if not s.public:
        st.query_params.clear()
    begin()

# endregion


# region Supplier quotes

def use_quotes(case, mode):
    """Switch quote sets without a second run. A missing live result means setup."""
    key = (case, mode)
    availability = CASES[case][1]
    if mode == SAVED and key not in s.quotes:
        s.quotes[key] = run_procurement(s.initial, availability=availability), None
    result, calls = s.quotes.get(key, (None, None))
    if result is not s.result or case != s.case:
        s.choice = "recommended"
        s.map_open = False
        s.run_id = f"{case}-{uuid4().hex[:12]}"
    s.case, s.availability = case, availability
    s.result, s.model_calls = result, calls
    s.options = result.options if result else ()


def prepare_quotes():
    """Resolve the selector before drawing the controls, so fallback is immediate."""
    previous = LIVE if s.model_calls is not None else SAVED
    case = s.get("example", s.case)
    mode = s.get("mode", previous)
    if notice := s.pop("fallback", None):
        s.live_notice = notice
        mode = SAVED
    if s.public and mode == LIVE and (case, LIVE) not in s.quotes:
        # A read does not reserve anything. Check the actual limit again on Run.
        s.quota = public_policy.allowance()
        if not s.quota.available:
            s.live_notice = s.quota.notice
            mode = SAVED
    s.mode = mode
    use_quotes(case, mode)


def live_setup():
    """Only a deliberate click in Supplier quotes can start a model request."""
    quota = s.quota if s.public else None
    views.live_offer(s.initial, quota)
    if quota and quota.shared is not None and quota.shared < quota.session:
        st.caption(f"Up to {quota.available} live {'run' if quota.available == 1 else 'runs'} available across all visitors.")
    with st.container(horizontal=True, vertical_alignment="center"):
        with st.container(gap=None):
            st.button("Use saved quotes", key="saved_quotes", icon=":material/arrow_back:",
                      type="tertiary", on_click=s.update, kwargs={"mode": SAVED})
            st.caption(f"One run sends synthetic café data and quotes to {live.MODEL} through OpenRouter "
                       f"in up to {live.MAX_REQUESTS} paid model requests.")
        if not st.button("Run with OpenRouter · 1 run", key="run_live", type="primary"):
            return
    try:
        with st.spinner("Waiting for OpenRouter to choose supplier inquiries…"):
            if s.public:
                s.quotes[s.case, LIVE] = public_policy.run(s.initial, s.availability)
                s.quota = public_policy.allowance()
            else:
                s.quotes[s.case, LIVE] = live.plan_with_openrouter(s.initial, s.availability)
    except public_policy.Unavailable as error:
        s.fallback = str(error)
    except RuntimeError:
        if not s.public:
            st.error("Could not start OpenRouter. Check OPENROUTER_API_KEY in "
                     ".streamlit/secrets.toml or choose Saved examples.")
            return
        s.fallback = "Live API is unavailable. Showing the saved example."
    st.rerun()


def supplier_quotes(expired):
    views.quote_heading(s.initial, s.before)
    if s.decision is None:
        names = list(CASES)
        supplier = views.source(s.initial, "S002")
        with st.container(key="quote_controls", horizontal=True, vertical_alignment="center"):
            st.segmented_control("Quote source", [SAVED, LIVE], key="mode", required=True,
                                 label_visibility="collapsed")
            st.space("stretch")
            st.markdown("Supplier scenario")
            st.selectbox("Supplier scenario", names, index=names.index(s.case), key="example",
                         format_func=lambda value: CASES[value][0].format(b=supplier),
                         width=310, label_visibility="collapsed")
    else:
        st.caption("Quote selection is locked for this review.")
    if notice := s.pop("live_notice", ""):
        st.caption(notice)
    if s.result is None:
        live_setup()
        return
    if s.model_calls is not None:
        views.live_summary(s.result, s.model_calls)
    views.quote_results(s.initial, s.result, expired=expired)
    with st.container(horizontal=True, vertical_alignment="center"):
        if s.model_calls is None:
            st.caption("Saved example · No live runs used")
        elif not s.public:
            st.caption("Viewing these quotes again makes no additional model requests.")
        elif s.quota.available:
            st.caption(f"{s.quota.session} session {'run' if s.quota.session == 1 else 'runs'} left · {s.quota.shared} shared today · "
                       "Viewing these quotes again uses no runs.")
        else:
            left = "0 live runs left" if s.quota.shared == 0 or s.quota.session == 0 else "Live quota unavailable"
            st.caption(f"{left} · You can finish this plan and continue with saved examples.")
        next_button("Compare plans")

# endregion


# region Navigation, manager decisions and recovery

def handle(action, *args):
    """Callbacks run before the screen is drawn. Another tab may have changed the plan."""
    try:
        action(*args)
    except ValueError as error:
        if s.public:
            s.notice = "This action could not be completed. Check the current plan before continuing."
            return
        s.notice = f"{error}. Showing the latest saved decision."
        s.pop("consent", None)
        s.pop("simulation", None)
        s.pop("run_id", None)  # Reload the saved version from the URL on this rerun.


def go(page):
    # A visitor may jump from stock to comparison or review. Such a shortcut
    # always uses saved quotes unless an explicit live run already returned.
    if s.result is None and page in ("Compare plans", "Review"):
        if s.page == "Supplier quotes":
            return
        use_quotes(s.case, SAVED)
    s.rejecting = False
    s.map_open = False
    # Selecting a card is temporary. Opening Review saves the choice and
    # the quotes behind it so the manager can return to the same decision.
    if page == "Review":
        if s.decision is None:
            snapshot = {"initial": s.initial.model_dump(mode="json"),
                        "model_calls": s.model_calls,
                        "result": saved_result.dump_python(s.result, mode="json")}
            s.decision = workflow.start(s.folder, s.run_id, s.result.scenario,
                                        option=s.choice, snapshot=snapshot)
            if not s.public:
                st.query_params["run"] = s.run_id
        elif s.decision.option != s.choice:
            s.decision = workflow.change_option(s.folder, s.decision, s.choice)
    s.page = page


def confirm_rejection():
    go("Review")
    s.decision = workflow.resume(s.folder, s.decision, s.decision.scenario, approve=False)
    go("Status")


def submit(simulation="normal"):
    """Python checks each line and skips actions already submitted under this ID."""
    execution.execute_approved_plan(s.folder, s.decision, s.decision.scenario,
                                    simulate=simulation, availability=s.availability)
    go("Status")


def approve():
    simulation = SIMULATIONS[s.simulation] if "S002" in s.decision.deadlines else "normal"
    current = s.decision.scenario
    if simulation == "expire":
        current = current.at(s.decision.deadlines["S002"])
    s.decision = workflow.resume(s.folder, s.decision, current, approve=True,
                                 consent=s.get("consent", False), availability=s.availability)
    if s.decision.status == "approved":
        submit(simulation)
    else:
        # A changed quote invalidates the old version and its consent.
        s.options = manager_options(s.decision.scenario)
        s.choice = s.decision.option
        go("Compare plans")


def check_status(transaction_id):
    status = execution.check_transaction_status(s.folder, transaction_id)
    if status == "confirmed":
        s.checked_id = transaction_id
        # Execution skips the confirmed lines and continues with the next one.
        submit()


def replan():
    # The revised scenario already includes confirmed deliveries and their cost.
    s.decision = execution.review_remainder(s.folder, s.decision, s.decision.scenario,
                                            availability=s.availability)
    s.choice = s.decision.option
    s.options = manager_options(s.decision.scenario)
    go("Review")

# endregion


# region Buttons and screen layout

# Screen controls call the callbacks above. The read-only tables and cards
# live in views.py so drawing a screen never submits an order.
def next_button(page, label=None):
    st.button(label or page, key="review" if page == "Review" else "next",
              icon=":material/arrow_forward:", icon_position="right", type="primary",
              on_click=handle, args=(go, page))


def reject_button(replacement=False):
    st.button("Decline replacement" if replacement else "Reject all", key="reject",
              type="tertiary", on_click=s.update, kwargs={"rejecting": True})


def navigation(rows, *, preparing=False):
    # Once execution starts, earlier choices are history. They remain in the trace.
    locked = bool(rows) or s.page == "Status"
    with st.container(key="steps", horizontal=True, wrap=False):
        for i, page in enumerate(STEPS):
            active = page == s.page
            done = i < STEPS.index(s.page)
            style = "primary" if active else "tertiary" if done else "secondary"
            st.button(page, key=f"step_{i}", width="stretch", type=style,
                      disabled=active or locked or page == "Status" or (preparing and i > 1),
                      on_click=handle, args=(go, page))


def stock_check():
    views.stock(s.initial, s.before)
    with st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center"):
        st.caption("Plano keeps its reserve. No orders have been placed.")
        next_button("Supplier quotes")


def compare_plans(facts):
    selected = next(o for o in s.options if o.key == s.choice)
    views.compare_intro(facts, selected, s.result)
    with st.container(key="choices"):
        for column, option in zip(st.columns(len(s.options)), s.options):
            active = option == selected
            key = "chosen" if active else f"card_{option.key}"
            with column, st.container(key=key, border=True):
                label = {"recommended": "Recommended", "cheaper": "Lower cost",
                         "release": "Needs consent"}[option.key]
                icon = "radio_button_checked" if active else "radio_button_unchecked"
                st.button(label, key=f"select_{option.key}", width="stretch", type="tertiary",
                          icon=f":material/{icon}:", icon_position="right",
                          on_click=s.update, kwargs={"choice": option.key})
                views.card(facts, option, s.result.before.positions)
    views.explain(selected, s.options)
    with st.container(horizontal=True, vertical_alignment="center"):
        waste = all(o.plan.score.waste == 0 for o in s.options)
        st.caption("Zero expected waste across all plans" if waste else
                   f"Expected waste for this plan · {selected.plan.score.waste} units")
        reject_button()
        next_button("Review", f"Review {money(selected.plan.score.spend_cents)} plan")


def review_plan(rows):
    review = s.decision
    views.review_details(review, s.initial, rows)
    if not review.plan.actions:
        st.button("Close without new orders", type="primary", on_click=handle, args=(confirm_rejection,))
        return

    consent = False
    if review.release:
        plano = review.scenario.cafe_names["C002"]
        consent = st.checkbox(f"I authorize releasing {review.release} protected sandwiches "
                              f"from {plano}.", key="consent")
    if "S002" in review.deadlines:
        st.selectbox("Simulate on approval", list(SIMULATIONS), key="simulation",
                     format_func=partial(views.simulation_label, s.initial))
    with st.container(horizontal=True, vertical_alignment="center"):
        if not rows:
            st.button("Compare plans", icon=":material/arrow_back:", key="back",
                      type="tertiary", on_click=go, args=("Compare plans",))
        else:
            st.caption("Previous commitments stay in place.")
        reject_button(bool(rows))
        price = money(review.plan.score.spend_cents)
        st.button(f"Approve {'extra ' if rows else ''}{price}", icon=":material/check:",
                  key="approve", type="primary", disabled=bool(review.release and not consent),
                  on_click=handle, args=(approve,))


def status(rows):
    views.status(s.initial, s.decision, rows, s.checked_id)
    current = [r for r in rows if r["version"] == s.decision.version]
    with st.container(horizontal=True, horizontal_alignment="right"):
        if current and current[-1]["status"] == "unknown":
            st.button("Check original order", key="check_status", type="primary",
                      icon=":material/search:", on_click=handle,
                      args=(check_status, current[-1]["transaction_id"]))
        elif current and current[-1]["status"] == "declined":
            st.button("Review remaining need", key="replan", type="primary",
                      on_click=handle, args=(replan,))
        elif s.decision.status == "approved" and len(current) < len(s.decision.plan.actions):
            st.button("Continue approved plan", type="primary", on_click=handle, args=(submit,))
        else:
            st.button("New simulation", key="new", icon=":material/refresh:",
                      type="primary", on_click=restart)

# endregion


# region Render the current step

def main():
    st.html(STYLES / "app.css")
    if "run_id" not in s or "quotes" not in s:
        run_id = None if s.public else st.query_params.get("run")
        if run_id:
            case = run_id.split("-")[0]
            if case not in CASES:
                raise ValueError("Unknown simulation")
            begin(case, run_id)
        else:
            begin()

    if s.page == "Supplier quotes" and s.decision is None:
        prepare_quotes()
    active = s.decision or s.result
    facts = active.scenario if active else s.initial
    rows = execution.transactions(s.folder, s.run_id) if s.decision else []
    views.header(s.initial, facts.as_of)
    navigation(rows, preparing=s.page == "Supplier quotes" and s.result is None)
    if "notice" in s:
        st.warning(s.pop("notice"))
    with st.container(key="workspace", border=True):
        if s.page in STEPS[2:]:
            source = "Live API · Simulated suppliers" if s.model_calls is not None else "Saved example"
            st.badge(source, icon=":material/bolt:" if s.model_calls is not None else ":material/layers:",
                     color="green" if s.model_calls is not None else "gray")
        if s.rejecting:
            views.rejection(rows)
            with st.container(horizontal=True, horizontal_alignment="right"):
                st.button("Go back", on_click=s.update, kwargs={"rejecting": False})
                st.button("Confirm rejection", key="confirm_reject", type="primary",
                          on_click=handle, args=(confirm_rejection,))
        elif s.page == "Stock check":
            stock_check()
        elif s.page == "Supplier quotes":
            supplier_quotes(expired=facts.as_of > s.initial.as_of)
        elif s.page == "Compare plans":
            compare_plans(facts)
        elif s.page == "Review":
            review_plan(rows)
        else:
            status(rows)
    if s.public:
        st.caption("Simulation only · All times in Dallas · Refreshing starts over · "
                   "[View source on GitHub](https://github.com/netisheth/supply-pilot/tree/demo/streamlit-public)")
    else:
        version = s.decision.version if s.decision else 1
        st.caption(f"Simulation only · All times in Dallas · Version {version} · Reviews saved locally")
    if s.get("map_open"):
        st.html(STYLES / "decision_map.css")
        map_view.show_map()

# endregion


def render(*, public=False):
    """The server entry point chooses the policy. URL parameters cannot change it."""
    st.set_page_config(page_title="SupplyPilot · Dallas", page_icon="🥪", layout="wide")
    s.public = public
    if not public:
        s.setdefault("folder", ROOT / ".supplypilot")
    try:
        main()
    except ValueError as error:
        st.error("Unable to open this simulation." if public else str(error))
        st.button("Start a new simulation", on_click=restart)


if __name__ == "__main__":
    render()
