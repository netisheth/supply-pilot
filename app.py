"""Run with .venv/bin/python -m streamlit run app.py from the project folder."""

from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import streamlit as st
from pydantic import TypeAdapter

from supplypilot import execution, live, public_policy, workflow
from supplypilot.compare import money
from supplypilot.procurement import ProcurementResult, run_procurement
from supplypilot.records import Scenario, load_scenarios
from supplypilot.sourcing import manager_options
from supplypilot.supplier import Availability
from supplypilot.ui import map_view, views

ROOT = Path(__file__).parent
STYLES = ROOT / "supplypilot" / "ui" / "styles"
saved_result = TypeAdapter(ProcurementResult)
STEPS = ["Stock check", "Supplier quotes", "Compare plans", "Review", "Status"]
CASES = {
    "partial": ("B offers 15 · C can rush", Availability(b_capacity=15)),
    "full": ("B offers all 25", Availability()),
    "late": ("B cannot promise an arrival", Availability(b_slot=False)),
    "limited": ("B offers 15 · No rush slot", Availability(b_capacity=15, c_rush_slot=False)),
}
SIMULATIONS = {
    "All confirmations arrive": "normal",
    "B confirmation is lost": "lose_b_reply",
    "B declines the order": "decline_b",
    "B quote expires": "expire",
}

# Streamlit resolves this proxy separately for each visitor, including callbacks.
s = st.session_state


def saved_label():
    return "Saved examples" if s.public else "Offline"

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
    decision = workflow.read_review(s.folder, run_id) if run_id else None
    s.case = case
    s.availability = CASES[case][1]
    history = workflow.events(s.folder, run_id) if run_id else []
    snapshot = next((e for e in history if e["kind"] == "planning"), None)
    s.replayed = decision is not None and snapshot is None
    # Older snapshots were all offline. Store the request count, never the client.
    s.model_calls = snapshot.get("model_calls") if snapshot else None
    s.mode = "Live API" if s.model_calls is not None else saved_label()
    if snapshot:
        # Reopen the actual quotes, even if the CSVs have changed since review.
        s.initial = Scenario.model_validate(snapshot["initial"])
        s.result = saved_result.validate_python(snapshot["result"])
    else:
        original = load_scenarios()["P001"]
        s.initial = original.at(original.as_of.replace(hour=19, minute=10))
        s.result = run_procurement(s.initial, availability=s.availability)
    s.options = s.result.options
    s.run_id = run_id or f"{case}-{uuid4().hex[:12]}"
    s.decision = decision
    s.choice = "recommended"
    s.checked_id = next((e["transaction_id"] for e in history
                         if e["kind"] == "lookup" and e["status"] == "confirmed"), None)
    s.map_open = False
    s.rejecting = False
    s.page = "Compare plans"
    if decision:
        # A browser refresh restores the saved decision, never resubmits an order.
        s.choice = decision.option
        s.options = manager_options(decision.scenario)
        s.page = "Review" if decision.status == "pending" else "Status"


def restart():
    if not s.public:
        st.query_params.clear()
    previous = s.get("mode")
    begin(s.get("example", "partial"))
    if s.public and previous == "Live API":
        s.mode = "Live API"  # The next render checks availability before showing Run.
    s.page = "Stock check"


def change_mode():
    s.map_open = False
    if s.decision is not None or s.rejecting:
        s.mode = "Live API" if s.model_calls is not None else saved_label()
        return
    if s.mode == saved_label():
        if s.model_calls is not None:
            begin(s.case)
        elif s.public and s.get("live_example") in CASES:
            begin(s.live_example)


def change_example():
    # Changing supplier availability requires its own opt-in for a live run.
    if s.decision is not None or s.rejecting:
        return
    mode, page = s.mode, s.page
    restart()
    s.mode = mode
    if s.public:
        s.page = page


def public_mode(first_visit):
    """Check the shared counter on entry, live setup and after a run, never on review."""
    fallback = s.pop("fallback", None)
    if fallback:
        case, s.live_notice = fallback
        begin(case)
    preparing = s.mode == "Live API" and s.model_calls is None
    if s.pop("refresh_limit", False) or first_visit or preparing:
        s.quota = public_policy.allowance()
    # Keep a completed live comparison through approval, even on the last slot.
    if first_visit or preparing:
        if preparing and not s.quota.available and s.get("live_example") in CASES:
            begin(s.live_example)
        s.mode = "Live API" if s.quota.available else saved_label()


def quota_caption():
    quota = s.quota
    if not quota.available:
        if s.model_calls is None:
            prefix = "**0 live runs left** · " if quota.session == 0 or quota.shared == 0 else ""
            st.caption(prefix + quota.notice)
        else:
            prefix = "**0 live runs left**" if quota.session == 0 or quota.shared == 0 else "Live quota unavailable"
            st.caption(f"{prefix} · Finish this plan, then continue with saved examples.")
        return
    runs = "run" if quota.available == 1 else "runs"
    st.caption(f"**{quota.available} live {runs} left** · Session remaining {quota.session} of "
               f"{public_policy.SESSION_LIMIT} · Shared daily pool remaining {quota.shared} · Resets at 00:00 UTC")


def example_picker():
    names = list(CASES)
    st.selectbox("Saved supplier scenario" if s.public and s.model_calls is None else
                 "Simulated supplier availability", names, index=names.index(s.case),
                 format_func=lambda case: CASES[case][0], key="example",
                 on_change=change_example, disabled=s.decision is not None or s.rejecting)


def live_setup():
    """Only this button can start a paid run. Ordinary reruns just draw the form."""
    with st.container(key="workspace", border=True):
        if s.public:
            stock = s.result.before.positions["C001"]
            views.intro("Can Dallas cover tomorrow’s sandwich orders?",
                        f"Dallas has {stock.usable} sandwiches and needs {stock.demand + stock.buffer}. "
                        "Choose a scenario and let the agent ask for quotes. You decide which plan to approve.",
                        "Simulated suppliers")
            quota_caption()
        else:
            views.intro("Let OpenRouter choose which quotes to request",
                        "Python validates each request and ranks the plans. Suppliers and orders stay simulated.",
                        "Up to 4 paid requests", warn=True)
        case = st.selectbox("Simulated supplier availability", list(CASES),
                            index=list(CASES).index(s.case),
                            format_func=lambda case: CASES[case][0], key="live_example")
        st.caption(f"This sends synthetic café data and quote details to {live.MODEL} through OpenRouter. "
                   f"One run uses up to {live.MAX_REQUESTS} paid model requests. "
                   f"Choose {saved_label()} to explore without using a run.")
        if not st.button("Run with OpenRouter", key="run_live", type="primary"):
            return
        availability = CASES[case][1]
        try:
            with st.spinner("Waiting for OpenRouter to choose supplier inquiries…"):
                if s.public:
                    result, calls = public_policy.run(s.initial, availability)
                else:
                    result, calls = live.plan_with_openrouter(s.initial, availability)
        except public_policy.Unavailable as error:
            # Change the radio before it is created on the next rerun.
            s.fallback = (case, str(error))
            s.refresh_limit = True
            st.rerun()
        except RuntimeError:
            if s.public:
                s.fallback = (case, "Live API is unavailable. Showing the saved example.")
                s.refresh_limit = True
                st.rerun()
            st.error("Could not start OpenRouter. Check OPENROUTER_API_KEY in "
                     ".streamlit/secrets.toml or select Offline.")
            return

    # Replace the offline comparison only after the live run returns.
    s.case, s.availability = case, availability
    s.run_id = f"{case}-{uuid4().hex[:12]}"
    s.result, s.options, s.model_calls = result, result.options, calls
    if s.public:
        s.refresh_limit = True
    s.choice = "recommended"
    s.page = "Compare plans"
    st.rerun()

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


def navigation(rows):
    # Once execution starts, earlier choices are history. They remain in the trace.
    locked = bool(rows) or s.page == "Status"
    with st.container(key="steps", horizontal=True, wrap=False):
        for i, page in enumerate(STEPS):
            active = page == s.page
            done = i < STEPS.index(s.page)
            style = "primary" if active else "tertiary" if done else "secondary"
            st.button(page, key=f"step_{i}", width="stretch", type=style,
                      disabled=active or locked or page == "Status",
                      on_click=handle, args=(go, page))


def stock_check():
    views.stock(s.initial, s.result.before)
    example_picker()
    with st.container(horizontal=True, horizontal_alignment="right"):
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
        st.selectbox("Simulate on approval", list(SIMULATIONS), key="simulation")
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
    first_visit = "run_id" not in s
    if first_visit:
        run_id = None if s.public else st.query_params.get("run")
        if run_id:
            case = run_id.split("-")[0]
            if case not in CASES:
                raise ValueError("Unknown simulation")
            begin(case, run_id)
        else:
            begin()

    if s.public:
        public_mode(first_visit)
    facts = s.decision.scenario if s.decision else s.result.scenario
    rows = execution.transactions(s.folder, s.run_id) if s.decision else []
    preparing = s.get("mode") == "Live API" and s.model_calls is None and s.decision is None
    views.header(s.initial, facts.as_of, locked=s.decision is not None or s.rejecting,
                 preparing=preparing, on_mode_change=change_mode, saved_label=saved_label())
    if preparing:
        live_setup()
        return
    if s.public and s.model_calls is None:
        notice = s.pop("live_notice", "")
        if notice and s.quota.available:
            st.caption(notice)
        elif not s.quota.available:
            quota_caption()
    navigation(rows)
    if "notice" in s:
        st.warning(s.pop("notice"))
    if s.model_calls is not None:
        views.live_summary(s.result, s.model_calls)
        if s.public:
            quota_caption()
    with st.container(key="workspace", border=True):
        if s.rejecting:
            views.rejection(rows)
            with st.container(horizontal=True, horizontal_alignment="right"):
                st.button("Go back", on_click=s.update, kwargs={"rejecting": False})
                st.button("Confirm rejection", key="confirm_reject", type="primary",
                          on_click=handle, args=(confirm_rejection,))
        elif s.page == "Stock check":
            stock_check()
        elif s.page == "Supplier quotes":
            views.quotes(s.initial, s.result, expired=facts.as_of > s.initial.as_of)
            with st.container(horizontal=True, horizontal_alignment="right"):
                next_button("Compare plans")
        elif s.page == "Compare plans":
            if s.public and s.model_calls is None and s.decision is None:
                example_picker()
            compare_plans(facts)
        elif s.page == "Review":
            review_plan(rows)
        else:
            status(rows)
    version = s.decision.version if s.decision else 1
    mode = "Saved example · Rule-based simulation" if s.public else "Offline simulation"
    if s.model_calls is not None:
        mode = "Live API · Simulated suppliers"
    st.caption(f"{mode} · No real orders  ·  Version {version}  ·  All times in Dallas")
    if s.public:
        st.caption("This simulation stays in this session. Refreshing starts over. "
                   "[View source on GitHub](https://github.com/netisheth/supply-pilot/tree/demo/streamlit-public)")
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
