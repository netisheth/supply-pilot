"""Read-only parts of the manager screen. Prices and plans come from Python."""

from html import escape

import streamlit as st

from supplypilot.compare import money
from supplypilot.procurement import dallas_gap
from supplypilot.records import Offer
from supplypilot.ui.map_view import open_map

DALLAS, PLANO = "C001", "C002"
A, B, C = "S001", "S002", "S003"

# region Shared formatting and layout

def clock(value):
    return value.strftime("%I:%M %p").lstrip("0")


def source(facts, key):
    return (facts.cafe_names | facts.supplier_names)[key]


def header(initial, now, *, locked, preparing, on_mode_change, saved_label="Offline"):
    st.html(f"""
    <div class="brand">
      <strong>SupplyPilot</strong><span>Manager workspace</span>
      <small>● &nbsp; Simulation</small>{now:%b %d} · {clock(now)} CT
    </div>""")
    with st.container(key="heading", horizontal=True, vertical_alignment="center"):
        st.html(f"""
        <div class="title">
          <div><h1>{escape(initial.product_name)} for {escape(initial.cafe_names[DALLAS])}</h1>
          {initial.day:%a, %b %d} &nbsp; · &nbsp; By {clock(initial.cutoff)} CT
          &nbsp; · &nbsp; ${initial.budget_cents / 100:g} budget</div>
        </div>""")
        st.radio("Planning mode", [saved_label, "Live API"], key="mode", horizontal=True,
                 label_visibility="collapsed", disabled=locked, on_change=on_mode_change)
        st.button("Behind the scenes", icon=":material/account_tree:", key="trace",
                  disabled=preparing, on_click=open_map)


def live_summary(result, calls):
    # Supplier inquiries and model requests are different counts. A model
    # can preview a plan or skip a question without contacting the simulator.
    count = f"{calls} model request{'s' if calls != 1 else ''}"
    label = f"Initial comparison · OpenRouter · {count} · Simulated suppliers"
    if dallas_gap(result.after):
        st.warning(label + "  \n" + " ".join(result.notes[1:]))
    else:
        st.caption(label)


def intro(title, detail, badge="", warn=False):
    color = "amber" if warn else "mint"
    tag = f'<span class="chip {color}">{escape(badge)}</span>' if badge else ""
    st.html(f'<div class="intro"><div><h2>{escape(title)}</h2>{escape(detail)}</div>{tag}</div>')


def note(title, detail, warn=False):
    color = "amber" if warn else "mint"
    st.html(f'<div class="note {color}"><b>{escape(title)}</b> {escape(detail)}</div>')


def table(headings, rows):
    head = "".join(f"<th>{escape(h)}</th>" for h in headings)
    body = ""
    for row in rows:
        cells = "".join(f"<td>{escape(str(value))}</td>" for value in row)
        body += f"<tr>{cells}</tr>"
    st.html(f'<div class="ledger"><table><thead><tr>{head}</tr></thead>'
            f'<tbody>{body}</tbody></table></div>')


def totals(label, cost, budget, pending=0):
    right = "Budget after setting aside pending orders" if pending else "Budget left"
    st.html(f'<div class="totals"><span>{label} <b>{money(cost)}</b></span>'
            f'<span>{right} <b>{money(budget - cost - pending)}</b></span></div>')

# endregion


# region Stock check and supplier quotes

def stock(initial, before):
    dallas, plano = before.positions[DALLAS], before.positions[PLANO]
    intro(f"Dallas needs {dallas.gap} more sandwiches",
          f"{dallas.demand} forecast sales + {dallas.buffer} in reserve − {dallas.usable} usable today.",
          f"{len(before.positions)} cafés")
    rows = []
    for key, p in before.positions.items():
        position = f"Short {p.gap}" if p.gap else f"Can spare {p.surplus}" if p.surplus else "Covered"
        on_hand = sum(lot.quantity for lot in initial.inventory if lot.cafe_id == key)
        rows.append([source(initial, key), on_hand, p.usable, p.demand, p.buffer, position])
    table(["Café", "On hand", "Usable", "Forecast", "Buffer", "Position"], rows)
    for action in before.best.actions:
        if action.source_id == PLANO:
            lots = ", ".join(lot for lot, units in action.lots)
            note("Move the stock that expires first.",
                 f"Plano can send {action.units} from lot {lots} for {money(action.cost_cents)} "
                 f"and keep {plano.usable - action.units}. Dallas still needs "
                 f"{dallas.gap - action.units} from suppliers.")


def event(title, detail, result):
    st.html(f'<div class="event"><div><b>{escape(title)}</b><strong>{escape(result)}</strong>'
            f'</div>{escape(detail)}</div>')


def quotes(initial, result, expired=False):
    if expired:
        intro("Original quote history", "B’s quote has expired. These earlier projections are "
              "shown for reference. Compare plans for the current choices.", "B expired", True)
    else:
        title = "Supplier quotes" if dallas_gap(result.after) else "The quotes cover the gap"
        intro(title, "Each projection includes the stock already in Dallas.", "No orders placed")

    def projection(plan):
        return f"{plan.projected[DALLAS].available} projected · {money(plan.score.spend_cents)}"

    baseline = result.before.best
    lines = [f"{a.units} from {source(initial, a.source_id)} by {clock(a.terms.arrival)} "
             f"for {money(a.cost_cents)}"
             for a in baseline.actions]
    event("Planner · Combine available stock and confirmed offers",
          " + ".join(lines) + f". Dallas still needs {dallas_gap(result.before)}.",
          projection(baseline))
    with st.expander("Why were the other offers excluded?"):
        for item in result.before.excluded:
            st.text(f"{source(initial, item.source_id)} · {item.reason}")
        for supplier in initial.suppliers:
            if not any(o.supplier_id == supplier.supplier_id for o in initial.offers):
                st.text(f"{supplier.supplier_name} · No Dallas sandwich offer")
        for offer in initial.offers:
            if offer.arrival and offer.arrival > initial.cutoff:
                st.caption(f"{source(initial, offer.supplier_id)} arrives at {clock(offer.arrival)}, "
                           f"after the {clock(initial.cutoff)} cutoff. The rush fee replaces the "
                           f"{money(offer.fee_cents)} standard delivery fee.")

    for index, reply in enumerate(result.history):
        request, offer = reply.request, reply.offer
        name = source(initial, request.supplier_id)
        # If two inquiries shared a round, they share its projection.
        plan = result.rounds[index].best if index < len(result.rounds) else result.after.best
        detail = reply.reason
        if offer and reply.status in ("full", "partial"):
            detail = (f"{offer.capacity} by {clock(offer.arrival)} at {money(offer.unit_cents)} each, "
                      f"plus {money(offer.fee_cents)} delivery. Valid until {clock(offer.valid_until)}.")
        event(f"Agent · Ask {name} for {request.quantity} · {request.service_level} delivery",
              f"{reply.status.title()} · {detail}", projection(plan))
    if result.history:
        note("Why ask B first?", "B could cover the entire gap. The agent only asks C about "
             "rush delivery if more sandwiches are still needed.")
    else:
        note("No supplier inquiries.", "The comparison uses only the original catalog.", True)

# endregion


# region Plan comparison

def deadline(facts, plan):
    # Only the selected suppliers can limit how long this plan stays open.
    offers = [a.terms for a in plan.actions if isinstance(a.terms, Offer)]
    if not offers:
        return ""
    first = min(offers, key=lambda o: o.valid_until)
    minutes = int((first.valid_until - facts.as_of).total_seconds() / 60)
    return f"{source(facts, first.supplier_id)} expires at {clock(first.valid_until)} · {minutes} min left"


def compare_intro(facts, selected, result):
    dallas = result.before.positions[DALLAS]
    title = "How should Dallas cover the shortage?"
    detail = f"Dallas needs {dallas.demand} for sales and {dallas.buffer} in reserve."
    if facts.as_of > result.scenario.as_of:
        title = "Choose a plan without B"
        detail = "B’s quote expired before approval. No orders were sent. Review the updated plans."
    elif result.history:
        reply = result.history[0]
        if reply.status == "partial":
            remaining = reply.request.quantity - reply.offer.capacity
            title = f"How should Dallas cover the last {remaining}?"
            detail = f"B offered {reply.offer.capacity} of the {reply.request.quantity} requested. " + detail
        elif reply.status == "full":
            title = "Should Dallas use the Plano transfer?"
            detail = "B can supply the full request. " + detail
        else:
            detail = "B could not guarantee delivery. " + detail
    intro(title, detail, deadline(facts, selected.plan), warn=True)


def plan_name(facts, option):
    sources = {a.source_id for a in option.plan.actions}
    if option.release:
        return f"Use {source(facts, PLANO)}’s buffer"
    if C in sources:
        return f"Add {source(facts, C)}’s rush delivery"
    if PLANO not in sources:
        return "Buy from suppliers only"
    if B in sources:
        return f"Stop after {source(facts, B)}"
    return f"Use {source(facts, PLANO)} and {source(facts, A)}"


def card(facts, option, positions):
    stock = option.plan.projected[DALLAS].available
    demand = positions[DALLAS].demand
    target = demand + positions[DALLAS].buffer
    missed = option.plan.score.missed_sales
    # One dot per protected sandwich makes the cost of using Plano's
    # buffer visible even when two choices have the same price.
    buffers = ""
    for key in (DALLAS, PLANO):
        kept, total = option.buffers[key], positions[key].buffer
        dots = '<i class="kept"></i>' * kept + "<i></i>" * (total - kept)
        buffers += (f'<div class="pair">{escape(source(facts, key))} buffer'
                    f'<b class="{"good" if kept else "risk"}">{dots} {kept} / {total}</b></div>')
    st.html(f"""
    <div class="option">
      <h3>{escape(plan_name(facts, option))}</h3>
      <strong>{money(option.plan.score.spend_cents)}</strong>
      {money(option.remaining_cents)} left in budget
      <div class="pair stock">Dallas stock <b>{stock} / {target}</b></div>
      <div class="meter"><span style="width:{min(stock,demand)/target:.2%}"></span>
        <span style="width:{max(0, stock-demand)/target:.2%}"></span></div>
      <div class="pair">Sales at risk <b class="{"risk" if missed else "good"}">{missed}</b></div>
      {buffers}
    </div>""")


def explain(selected, options):
    score = selected.plan.score
    extra = selected.incremental_cents
    if selected.release:
        risk = (f"{score.missed_sales} Dallas sales remain at risk." if score.missed_sales
                else "Dallas covers all forecast sales.")
        note("Plano gives up protected stock.", f"{risk} Neither café keeps a buffer. "
             f"Moving the extra {selected.release} requires explicit consent.", True)
    elif extra > 0:
        lower = next(o for o in options if o.key == selected.comparison_key)
        sales = lower.plan.score.missed_sales - score.missed_sales
        buffer = lower.plan.score.missing_buffer - score.missing_buffer
        detail = f"Compared with the lower-cost plan, it covers {sales} more forecast sales"
        detail += f" and restores {buffer} buffer units." if buffer else "."
        if lower.plan.score.waste > score.waste:
            detail += f" It also avoids wasting {lower.plan.score.waste - score.waste} sandwiches."
        if selected.buffers[PLANO] and selected.buffers[DALLAS]:
            detail += " Both Dallas and Plano keep their reserves."
        note(f"What does the extra {money(extra)} buy?", detail)
    else:
        note(f"Save {money(-extra)}." if extra else "Plan impact.", selected.explanation,
             bool(score.missed_sales))

# endregion


# region Manager review and rejection

def sources(initial, rows, actions=()):
    """Show physical stock separately from confirmed and proposed arrivals."""
    usable = st.session_state.result.before.positions[DALLAS].usable
    parts = [("On hand", usable)]
    parts += [(source(initial, r["source"]), r["units"]) for r in rows if r["status"] == "confirmed"]
    parts += [(source(initial, a.source_id), a.units) for a in actions]
    count = sum(n for _, n in parts)
    bars = "".join(f'<span style="flex:{n}"></span>' for _, n in parts)
    labels = "".join(f"<span>{escape(name)} <b>{n}</b></span>" for name, n in parts)
    label = "After this plan" if actions else "With confirmed deliveries"
    st.html(f'<div class="pair">{label}<b>{count} sandwiches in Dallas</b></div>'
            f'<div class="stack">{bars}</div><div class="legend">{labels}</div>')


def review_details(review, initial, rows):
    plan, facts = review.plan, review.scenario
    if rows:
        cost = sum(r["cents"] for r in rows if r["status"] == "confirmed")
        note("B declined.", f"{money(cost)} stays committed. Only new actions need approval.", True)
    intro("Review the replacement" if rows else "Review the selected plan",
          f"Version {review.version} · One decision for all listed actions · All times in Dallas",
          deadline(facts, plan), True)
    sources(initial, rows, plan.actions)
    lines = []
    for a in plan.actions:
        name = source(facts, a.source_id)
        terms = a.terms
        if isinstance(terms, Offer):
            name += " · " + terms.service_level
            unit, until = money(terms.unit_cents), clock(terms.valid_until)
        else:
            name += " · " + ", ".join(lot for lot, units in a.lots)
            unit, until = "—", "—"
        lines.append([name, a.units, unit, money(terms.fee_cents), clock(terms.arrival),
                      until, money(a.cost_cents)])
    if lines:
        table(["Source", "Qty", "Unit", "Fee", "Arrival", "Valid until", "Total"], lines)
        totals("Additional spend" if rows else "Plan total", plan.score.spend_cents, facts.budget_cents)
    else:
        note("No eligible replacement.", "The original commitments remain in place.", True)
    missed = plan.score.missed_sales
    impact = f"{missed} forecast sales at risk." if missed else "All forecast sales covered."
    positions = st.session_state.result.before.positions
    coverage = [f"{source(initial, key)} would have {plan.projected[key].available} "
                f"for {positions[key].demand} forecast sales." for key in (DALLAS, PLANO)]
    note(impact, " ".join(coverage), bool(missed or review.release))


def rejection(rows):
    if rows:
        cost = sum(r["cents"] for r in rows if r["status"] == "confirmed")
        intro("Decline the replacement?", f"The {money(cost)} already confirmed stays in place.")
    else:
        intro("Reject all plans?", "No transfers or purchases will be submitted for this run.")

# endregion


# region Order status and remaining budget

def transaction_table(initial, rows, held=()):
    lines = [[source(initial, r["source"]), r["transaction_id"], r["units"],
              money(r["cents"]), r["status"].title()] for r in rows]
    lines += [[source(initial, a.source_id), "—", a.units, money(a.cost_cents), "On hold"] for a in held]
    table(["Source", "Transaction ID", "Qty", "Cost", "Status"], lines)


def status(initial, review, rows, checked_id):
    # Count progress against this version's lines. Spending and incoming
    # stock also include commitments from earlier versions of the same run.
    current = [r for r in rows if r["version"] == review.version]
    confirmed = [r for r in rows if r["status"] == "confirmed"]
    spent = sum(r["cents"] for r in confirmed)
    pending = sum(r["cents"] for r in rows if r["status"] == "unknown")
    held = review.plan.actions[len(current):] if review.status == "approved" else ()
    dallas = st.session_state.result.before.positions[DALLAS]
    projected = dallas.usable + sum(r["units"] for r in confirmed)
    detail = f"Dallas still has {dallas.usable} on hand. Only a receipt changes physical stock."
    if review.status == "rejected":
        title = "Replacement declined" if rows else "All plans rejected"
        if not review.plan.actions:
            title = "Closed without new orders"
        intro(title,
              "No new actions were submitted. " + detail, "Closed")
    elif current and current[-1]["status"] == "unknown":
        intro("Did B receive the order?", "The confirmation is missing. Other actions are paused.",
              "Status unknown", True)
        note(f"Check {current[-1]['transaction_id']}.",
             f"{money(pending)} is still in question. Checking the original ID avoids a duplicate order.", True)
    elif current and current[-1]["status"] == "declined":
        held = ()
        intro("B declined the order", "Confirmed actions stay in place. Review only the remaining need.",
              "Decision needed", True)
    elif held:
        intro("Approval saved", "Only the remaining approved actions can be submitted.")
    else:
        title = "Replacement approved" if len(current) < len(rows) else "Plan approved"
        if checked_id:
            title = "B’s order was found"
            detail = "The original order was confirmed without resubmitting it. " + detail
        intro(title, detail, "Awaiting delivery")
    sources(initial, rows)
    if rows:
        transaction_table(initial, rows, held)
    totals("Confirmed spend", spent, initial.budget_cents, pending)
    if not pending and not held:
        gap = max(0, dallas.demand + dallas.buffer - projected)
        missed = max(0, dallas.demand - projected)
        if not missed and gap:
            note("All forecast sales covered.", "Dallas would have no spare sandwiches. "
                 "The transfer used Plano’s protected stock.", True)
        elif gap:
            note(f"{missed} forecast sales at risk.",
                 f"Dallas needs {gap} more to cover sales and its {dallas.buffer} spare units.", True)
        else:
            note("Forecast covered.", f"Dallas is projected to have {projected - dallas.demand} spare sandwiches.")

# endregion
