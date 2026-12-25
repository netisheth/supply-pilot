"""Read-only parts of the manager screen. Prices and plans come from Python."""

from html import escape

import streamlit as st

from supplypilot.compare import money
from supplypilot.procurement import dallas_gap
from supplypilot.public_policy import SESSION_LIMIT
from supplypilot.records import Offer
from supplypilot.ui.decision_steps import simulation_label, source
from supplypilot.ui.map_view import open_map

DALLAS, PLANO = "C001", "C002"
A, B, C = "S001", "S002", "S003"

# region Shared formatting and layout

def clock(value):
    return value.strftime("%I:%M %p").lstrip("0")


def header(initial, now, *, locked, preparing, on_mode_change, saved_label="Offline", public=False):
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
        if not public:
            st.radio("Planning mode", [saved_label, "Live API"], key="mode", horizontal=True,
                     label_visibility="collapsed", disabled=locked, on_change=on_mode_change)
        st.button("Behind the scenes", icon=":material/account_tree:", key="trace",
                  disabled=preparing and not public, on_click=open_map)


def live_summary(result, calls):
    # Supplier inquiries and model requests are different counts. A model
    # can preview a plan or skip a question without contacting the simulator.
    count = f"{calls} model request{'s' if calls != 1 else ''}"
    label = f"Initial comparison · OpenRouter · {count} · Simulated suppliers"
    if dallas_gap(result.after):
        # Procurement stores supplier notes under the original CSV names.
        names = {name: source(result.scenario, key) for key, name in result.scenario.supplier_names.items()}
        notes = []
        for message in result.notes[1:]:
            name, sep, detail = message.partition(": ")
            notes.append(f"{names[name]} · {detail}" if sep and name in names else message)
        st.warning(label + "  \n" + " ".join(notes))
    else:
        st.caption(label)


def intro(title, detail, badge="", warn=False):
    color = "amber" if warn else "mint"
    tag = f'<span class="chip {color}">{escape(badge)}</span>' if badge else ""
    st.html(f'<div class="intro"><div><h2>{escape(title)}</h2>{escape(detail)}</div>{tag}</div>')


def note(title, detail, warn=False):
    color = "amber" if warn else "mint"
    st.html(f'<div class="note {color}"><b>{escape(title)}</b> {escape(detail)}</div>')


def table(headings, rows, *, stock_styles=False):
    head = "".join(f"<th>{escape(h)}</th>" for h in headings)
    body = ""
    for row in rows:
        values = [escape(str(value)) for value in row]
        if stock_styles:
            color = "amber" if values[-1].startswith("Short") else "mint"
            values[-1] = f'<span class="{color}">{values[-1]}</span>'
        cells = "".join(f"<td>{value}</td>" for value in values)
        body += f"<tr>{cells}</tr>"
    css = "ledger public-stock" if stock_styles else "ledger"
    st.html(f'<div class="{css}"><table><thead><tr>{head}</tr></thead>'
            f'<tbody>{body}</tbody></table></div>')


def totals(label, cost, budget, pending=0):
    right = "Budget after setting aside pending orders" if pending else "Budget left"
    st.html(f'<div class="totals"><span>{label} <b>{money(cost)}</b></span>'
            f'<span>{right} <b>{money(budget - cost - pending)}</b></span></div>')

# endregion


# region Stock check and supplier quotes

def stock(initial, before, *, public=False):
    dallas, plano = before.positions[DALLAS], before.positions[PLANO]
    intro(f"Dallas needs {dallas.gap} more sandwiches",
          f"{dallas.demand} forecast sales + {dallas.buffer} in reserve − {dallas.usable} usable today.",
          f"{len(before.positions)} cafés")
    rows = []
    for key, p in before.positions.items():
        position = f"Short {p.gap}" if p.gap else f"Can spare {p.surplus}" if p.surplus else "Covered"
        on_hand = sum(lot.quantity for lot in initial.inventory if lot.cafe_id == key)
        rows.append([source(initial, key), on_hand, p.usable, p.demand, p.buffer, position])
    table(["Café", "On hand", "Usable", "Forecast", "Buffer", "Position"], rows, stock_styles=public)
    if public:
        # Each term comes from the same initial plan shown on the quote screen.
        terms = [f'<div><b>{dallas.gap}</b>{escape(source(initial, DALLAS))} shortage</div>']
        for action in before.best.actions:
            name = escape(source(initial, action.source_id))
            terms.append(f'<span>−</span><div><b>{action.units}</b>from {name}</div>')
        terms.append(f'<span>=</span><div><b>{dallas_gap(before)}</b>Still needed</div>')
        st.html('<div class="stock-equation">' + "".join(terms) + '</div>')
        return

    for action in before.best.actions:
        if action.source_id == PLANO:
            lots = ", ".join(lot for lot, units in action.lots)
            detail = (f"Plano can send {action.units} from lot {lots} for {money(action.cost_cents)} "
                      f"and keep {plano.usable - action.units}.")
            for offer in before.best.actions:
                if offer.source_id in initial.supplier_names:
                    detail += f" {source(initial, offer.source_id)} can deliver {offer.units}."
            note("Move the stock that expires first.", f"{detail} Dallas still needs {dallas_gap(before)} more.")


def quote_heading(initial, before):
    """Show the starting position, before the agent makes any inquiries."""
    dallas = before.positions[DALLAS]
    target = dallas.demand + dallas.buffer
    projected = before.best.projected[DALLAS].available
    parts = [f"{dallas.usable} on hand"]
    parts.extend(f"{a.units} from {source(initial, a.source_id)}" for a in before.best.actions)
    st.html(f"""
    <div class="intro quote-heading">
      <div><h2>How can {escape(source(initial, DALLAS))} cover the last {dallas_gap(before)}?</h2>
        {escape(" + ".join(parts))}.</div>
      <div class="quote-coverage">
        <div class="pair">Before new quotes <b>{projected} / {target}</b></div>
        <div class="meter"><span style="width:{min(1, projected / max(1, target)):.2%}"></span></div>
      </div>
    </div>""")


def live_offer(initial, session, shared, limit):
    """Display the last allowance check. Rendering never reserves a run."""
    shared_left = "—" if shared is None else str(shared)
    st.html(f"""
    <div class="live-offer">
      <div class="live-explainer">
        <div class="agent-mark" aria-hidden="true"></div>
        <div><h3>Let the agent request quotes</h3>
          The agent can ask {escape(source(initial, B))} for 25 sandwiches. If only 15 are available,
          the agent can ask {escape(source(initial, C))} to rush the last 10.
          <div class="live-disclosure">Only the AI model is live. Suppliers and orders are simulated.</div>
        </div>
      </div>
      <div class="live-allowance">
        <b>Live runs remaining</b>
        <div class="balances">
          <div><strong>{session} / {SESSION_LIMIT}</strong>This session</div>
          <div><strong>{shared_left} / {limit}</strong>Shared today</div>
        </div>
        <small>Shared runs reset at 00:00 UTC.</small>
      </div>
    </div>""")


def quote_results(initial, result, *, expired=False):
    """Show quoted quantities and fees separately from the planner's chosen spend."""
    if expired:
        note("Original quote history.", f"{source(initial, B)}’s quote has expired. "
             "Compare plans to see the current choices.", True)
    rows = []
    # Only B and C can be asked in this demo. When asked together, both
    # replies share a single projection. There is no intermediate plan.
    batched = len(result.rounds) == 1 and len(result.history) > 1
    for index, reply in enumerate(result.history):
        request, offer = reply.request, reply.offer
        name = source(initial, request.supplier_id)
        level = request.service_level.title()
        arrival = cost = "—"
        if offer and reply.status in ("full", "partial"):
            response = f"{offer.capacity} of {request.quantity} offered"
            arrival = clock(offer.arrival)
            cost = money(offer.capacity * offer.unit_cents + offer.fee_cents)
            if expired and request.supplier_id == B:
                response += " · Expired"
        else:
            response = reply.reason or reply.status.title()
            if reply.status == "unconfirmed":
                arrival = "Unconfirmed"
        comparison = result.rounds[index] if index < len(result.rounds) else result.after
        gap = dallas_gap(comparison)
        shortage = f"{gap} still needed" if gap else "Gap covered"
        color = "amber" if gap else "mint"
        rows.append(f"""
          <tr>
            <td class="{escape(request.service_level)}"><b>{escape(name)}</b><small>{escape(level)} delivery</small></td>
            <td>{escape(response)}</td>
            <td>{arrival}</td>
            <td>{cost}</td>
            <td><span class="chip {color}">{shortage}</span></td>
          </tr>""")
    if rows:
        st.html(f"""
        <div class="ledger quote-table"><table>
          <thead><tr><th>Supplier</th><th>Response</th><th>Arrival</th>
            <th>Cost incl. fees</th><th>Dallas shortage</th></tr></thead>
          <tbody>{"".join(rows)}</tbody>
        </table></div>""")
        if batched:
            st.caption("The two requests went out together. Both rows show the shortage after both replies.")
        elif all(q.request.supplier_id != C for q in result.history):
            why = "The target was covered." if not dallas_gap(result.after) else "The agent stopped asking for quotes."
            st.caption(f"No rush quote requested from {source(initial, C)}. {why}")
    else:
        note("No supplier inquiries.", "Only the initial offers count toward this plan.", True)

    plan = result.after.best
    dallas = result.after.positions[DALLAS]
    target = dallas.demand + dallas.buffer
    projected = plan.projected[DALLAS].available
    sources_used = {a.source_id for a in plan.actions}
    baseline = [source(initial, a.source_id) for a in result.before.best.actions if a.source_id in sources_used]
    total = f"{money(plan.score.spend_cents)} total"
    if baseline:
        total += " including " + " and ".join(baseline)
    color = "amber" if expired or projected < target else "mint"
    prefix = "Original plan · " if expired else ""
    st.html(f"""
    <div class="quote-summary {color}">
      <b>{prefix}{projected} of {target} sandwiches projected</b>
      <span>{escape(total)}</span>
    </div>""")
    with st.expander("How were these quotes evaluated?"):
        quotes(initial, result, expired=expired)


def event(title, detail, result):
    st.html(f'<div class="event"><div><b>{escape(title)}</b><strong>{escape(result)}</strong>'
            f'</div>{escape(detail)}</div>')


def quotes(initial, result, expired=False):
    b, c = source(initial, B), source(initial, C)
    if expired:
        intro("Original quote history", f"{b}’s quote has expired. These earlier projections are "
              "shown for reference. Compare plans for the current choices.", f"{b}’s quote expired", True)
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
                st.text(f"{source(initial, supplier.supplier_id)} · No Dallas sandwich offer")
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
        note(f"Why ask {b} first?", f"{b} could cover the entire gap. The agent only asks {c} "
             "about rush delivery if more sandwiches are still needed.")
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
    return f"{source(facts, first.supplier_id)}’s quote expires at {clock(first.valid_until)} · {minutes} min left"


def compare_intro(facts, selected, result):
    dallas = result.before.positions[DALLAS]
    title = "How should Dallas cover the shortage?"
    detail = f"Dallas needs {dallas.demand} for sales and {dallas.buffer} in reserve."
    if facts.as_of > result.scenario.as_of:
        title = f"Choose a plan without {source(facts, B)}"
        detail = "The quote expired before approval. No orders were sent. Review the updated plans."
    elif result.history:
        reply = result.history[0]
        supplier = source(facts, reply.request.supplier_id)
        if reply.status == "partial":
            remaining = reply.request.quantity - reply.offer.capacity
            title = f"How should Dallas cover the last {remaining}?"
            detail = f"{supplier} offered {reply.offer.capacity} of the {reply.request.quantity} requested. " + detail
        elif reply.status == "full":
            title = "Should Dallas use the Plano transfer?"
            detail = f"{supplier} can supply the full request. " + detail
        else:
            detail = f"{supplier} could not guarantee delivery. " + detail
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
        note(f"{source(initial, B)} declined.",
             f"{money(cost)} stays committed. Only new actions need approval.", True)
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
        name = source(initial, current[-1]["source"])
        intro(f"Did {name} receive the order?", "The confirmation is missing. Other actions are paused.",
              "Status unknown", True)
        note(f"Check {current[-1]['transaction_id']}.",
             f"{money(pending)} is still in question. Checking the original ID avoids a duplicate order.", True)
    elif current and current[-1]["status"] == "declined":
        held = ()
        name = source(initial, current[-1]["source"])
        intro(f"{name} declined the order", "Confirmed actions stay in place. Review only the remaining need.",
              "Decision needed", True)
    elif held:
        intro("Approval saved", "Only the remaining approved actions can be submitted.")
    else:
        title = "Replacement approved" if len(current) < len(rows) else "Plan approved"
        if checked_id:
            title = f"{source(initial, B)}’s order was found"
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
