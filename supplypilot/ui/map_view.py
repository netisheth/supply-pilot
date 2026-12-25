"""Interactive decision map. Inspecting a step never calls a supplier or submits a plan."""

from html import escape

import streamlit as st
from pydantic_core import to_jsonable_python

from supplypilot import execution, workflow
from supplypilot.compare import money
from supplypilot.ui.decision_steps import Step, review_steps, simulation_label, status_step
from supplypilot.ui.planning_steps import planning_steps, stock_steps


def open_map():
    st.session_state.map_open = True
    st.session_state.map_selection = None


def close_map():
    st.session_state.map_open = False


def select_step(key):
    st.session_state.map_selection = key


def current_flow():
    """Use the live comparison until review, then read the saved history on each click."""
    s = st.session_state
    if s.result is None:
        return stock_steps(s.initial, s.before), None, []
    steps = planning_steps(s.initial, s.result)
    reviews, rows, events, checkpoint = [], [], [], None
    if s.decision:
        reviews = workflow.review_history(s.folder, s.run_id)
        rows = execution.transactions(s.folder, s.run_id)
        events = workflow.events(s.folder, s.run_id)
        checkpoint = workflow.checkpoint(s.folder, s.run_id)
    steps.extend(review_steps(reviews, events, rows, checkpoint))
    current = reviews[-1] if reviews else None
    if current and current.status != "pending":
        steps.append(status_step(current, rows, s.result.before.positions["C001"].usable,
                                 recovered=any(e["kind"] == "lookup" and e["status"] == "confirmed"
                                               for e in events)))
    elif current and current.release and current == s.decision:
        steps[-1].summary = ("Consent checked · Approval pending" if s.get("consent")
                             else "Explicit consent required")
    if not current or current.status == "pending":
        selected = next((o for o in s.options if o.key == s.choice), None)
        if not current and selected:
            steps[-1].title = "Plan selected"
            steps[-1].summary = f"{money(selected.plan.score.spend_cents)} · Review not started"
            steps[-1].explanation = f"{selected.label}. " + steps[-1].explanation
        if s.rejecting:
            steps.append(Step("rejecting", "Confirm rejection", "Manager", "Awaiting confirmation",
                              "", {}, {}, "No rejection has been saved yet.", "waiting"))
        elif current and s.choice != current.option and current == s.decision:
            steps.append(Step("draft", "Different plan selected", "Manager", "Not saved yet",
                              "", {}, {}, "Opening Review will save the new choice as a fresh version.", "waiting"))
    return steps, current, rows


def node(step, selected, *, compact=False):
    """Use real Streamlit buttons so the map also works from a keyboard."""
    state = "selected" if step.key == selected else "plain"
    key = f"tile_{step.status}_{state}_{step.key}"
    icons = {"Python": "inventory_2", "Planner": "calculate", "Agent": "smart_toy",
             "LangGraph": "account_tree", "Manager": "person", "Recovery": "search",
             "Status": "fact_check", "Execution": "local_shipping"}
    icon = "call_split" if step.key == "gap" else icons[step.owner]
    label = step.owner
    if step.status != "done":
        label += " · " + step.status.title()
    with st.container(key=key, horizontal=compact, gap=None, vertical_alignment="center"):
        if not compact:
            st.html(f'<div class="map-owner">{escape(label)}</div>')
        st.button(step.title, icon=f":material/{icon}:", key="map_"+step.key,
                  type="tertiary", on_click=select_step, args=(step.key,))
        st.html(f'<div class="map-value">{escape(step.summary)}</div>')


def connector(shape="down"):
    st.html(f'<div class="map-link {shape}" aria-hidden="true"></div>')


def diagram(steps, selected):
    if len(steps) == 2:
        with st.container(key="flow", gap=None):
            node(steps[0], selected, compact=True)
            connector("down")
            node(steps[1], selected, compact=True)
        return
    # planning_steps() always supplies both sides of the rush decision.
    # The manager's reviews and order history can grow below those seven steps.
    stock, base, b, gap, c, skip, rank = steps[:7]
    with st.container(key="flow", gap=None):
        with st.container(key="first_row"):
            for col, step in zip(st.columns(3, gap=None), [stock, base, b]):
                with col:
                    node(step, selected)
        connector("bend")
        with st.container(key="question"):
            node(gap, selected, compact=True)
        path = "right" if c.status == "skipped" else "left"
        st.html(f'<div class="fork {path}"><span>Yes</span><span>No</span></div>')
        with st.container(key="branches"):
            for col, step in zip(st.columns(2, gap=None, wrap=False), [c, skip]):
                with col:
                    node(step, selected)
        connector("join "+path)
        node(rank, selected, compact=True)
        for step in steps[7:]:
            connector()
            node(step, selected, compact=True)


def inspector(steps, selected):
    index = next(i for i, step in enumerate(steps) if step.key == selected)
    step = steps[index]
    with st.container(key="step_detail", gap="small"):
        with st.container(horizontal=True, vertical_alignment="center"):
            st.caption(f"Step {index+1} of {len(steps)} · {step.owner}")
            st.button("Previous", key="map_prev", disabled=index == 0, on_click=select_step,
                      args=(steps[index-1].key,))
            st.button("Next", key="map_next", disabled=index == len(steps)-1, on_click=select_step,
                      args=(steps[min(index+1, len(steps)-1)].key,))
        st.html(f'<div class="map-info"><h3>{escape(step.title)}</h3>'
                f'<b>{escape(step.summary)}</b><p>{escape(step.explanation)}</p></div>')
        if not step.function:
            st.caption("No tool was called. There is no request or result for this step.")
            return
        st.html(f'<div class="map-call">Tool or function<br><code>{escape(step.function)}</code></div>')
        st.markdown("**What went in**")
        st.json(to_jsonable_python(step.inputs), expanded=1)
        st.markdown("**What came back**")
        st.json(to_jsonable_python(step.output), expanded=2 if step.owner == "Agent" else 1)


@st.dialog("Behind the scenes", width="large", on_dismiss=close_map)
def show_map():
    s = st.session_state
    steps, current, rows = current_flow()
    latest = steps[-1]
    default = {"Stock check": "stock", "Supplier quotes": "b", "Compare plans": "rank"}
    selected = s.map_selection
    # An earlier selection may have disappeared after a new decision.
    if selected not in {step.key for step in steps}:
        selected = latest.key if current or s.rejecting else default.get(s.page, latest.key)
        if s.result is None and s.page == "Supplier quotes":
            selected = "base"
    confirmed = sum(r["cents"] for r in rows if r["status"] == "confirmed")
    state = latest.summary if latest.status == "waiting" else latest.title
    mode = "Saved example · Rule-based simulation" if s.public else "Offline simulation"
    if s.result is None:
        mode = "Stock and catalog · No quotes requested"
    elif s.model_calls is not None:
        mode = "OpenRouter · Simulated suppliers"
    with st.container(key="decision_map", gap="small"):
        st.html(f'<div class="map-banner"><div><b>Dallas · Sandwiches</b>'
                f'<div>{mode} · {escape(s.page)} · {money(confirmed)} confirmed</div></div>'
                f'<strong class="{latest.status}">{escape(state)}</strong></div>')
        if s.get("replayed"):
            st.caption("Older run · Planning was replayed from demo data. Only saved reviews and actions are shown afterward.")
        if current and current != s.decision:
            st.warning("A different tab changed this run. This map shows the latest saved decision.")
        elif current and current.status == "pending" and s.page == "Review" and "simulation" in s:
            label = simulation_label(s.initial, s.simulation)
            st.caption(f"Selected simulation · {label} · Runs only on approval")
        with st.container(key="map_body", gap=None):
            left, right = st.columns([1.55, 1], gap=None)
            with left:
                diagram(steps, selected)
            with right:
                inspector(steps, selected)
        with st.container(horizontal=True, vertical_alignment="center"):
            if s.result is None:
                st.caption("Open Supplier quotes to see how the remaining shortage is handled.")
            else:
                st.caption("Solid lines show the path taken. Dashed lines show the skipped branch.")
            if st.button("Back to " + s.page.lower(), key="map_close", icon=":material/arrow_back:"):
                close_map()
                st.rerun()
