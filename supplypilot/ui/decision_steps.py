"""Turn recorded decisions and commitments into read-only steps for the manager."""

from dataclasses import dataclass

from supplypilot.compare import money


def source(facts, key):
    """Expand single-letter supplier names for display only. Keep café names intact."""
    suppliers = facts.supplier_names
    if key not in suppliers:
        return facts.cafe_names[key]
    name = suppliers[key]
    return f"Supplier {name}" if len(name) == 1 else name


def simulation_label(facts, value):
    """Use the same supplier label in the selector and in the decision map."""
    supplier = source(facts, "S002")
    return {
        "B confirmation is lost": f"{supplier}’s confirmation is lost",
        "B declines the order": f"{supplier} declines the order",
        "B quote expires": f"{supplier}’s quote expires",
    }.get(value, value)


@dataclass
class Step:
    # The same key connects a tile on the map to its inputs and output.
    # Version prefixes keep repeated reviews distinct.
    key: str
    title: str
    owner: str
    summary: str
    function: str
    inputs: dict
    output: dict
    explanation: str
    status: str = "done"


def review_steps(reviews, events, rows, checkpoint):
    """Follow each version in order. A replacement never erases the first approval."""
    if not reviews:
        return [Step("choose", "Choose a plan", "Manager", "Review not started", "", {}, {},
                     "Open Review to save the selected plan and pause for a manager decision.", "waiting")]

    steps = []
    previous = None
    for index, review in enumerate(reviews):
        version = review.version
        prefix = f"v{version}_"
        recorded = [e for e in events if e["version"] == version]
        submitted = [r for r in rows if r["version"] == version]
        revised = next((e for e in recorded if e["kind"] == "superseded"), None)
        replan = next((e for e in recorded if e["kind"] == "replan"), None)
        answer = next((e for e in reversed(recorded) if e["kind"] == "decision"), None)
        amount = money(review.plan.score.spend_cents)
        if replan:
            steps.extend(replacement_steps(review, replan))

        # Each saved proposal was paused once, even if it was later superseded.
        function = {"option_changed": "workflow.change_option", "declined": "workflow.reopen",
                    "execution_changed": "workflow.reopen"}.get(previous, "workflow.resume")
        if version == 1:
            function = "workflow.start"
        waiting = review.status == "pending"
        details = {"run_id": review.run_id, "version": version, "option": review.option,
                   "scenario": review.scenario}
        paused = {"status": "pending", "plan": review.plan, "release": review.release}
        if waiting:
            paused["checkpoint"] = checkpoint
        why = "LangGraph pauses before any action. The manager decides on the entire version."
        if review.release:
            why += f" The transfer requires consent to use {review.release} protected units from Plano."
        if not review.plan.actions:
            why = "No eligible replacement is available. Closing the review keeps earlier commitments."
        state = "Waiting for approval" if review.plan.actions else "Waiting to close"
        steps.append(Step(prefix+"review", f"Manager review · v{version}", "LangGraph",
                          f"{amount} · {state if waiting else 'Saved for review'}", function,
                          details, paused, why, "waiting" if waiting else "done"))

        # Old databases may have a final decision but no detailed event history.
        outcome = revised["previous_status"] if revised else review.status
        if answer:
            outcome = answer["result"]
        if outcome in ("approved", "rejected", "invalidated"):
            approved = outcome == "approved"
            title = {"approved": "Approved", "rejected": "Rejected",
                     "invalidated": "Approval blocked"}[outcome]
            if not review.plan.actions and outcome == "rejected":
                title = "Closed without new orders"
            inputs = {"run_id": review.run_id, "version": version, "option": review.option,
                      "approve": outcome != "rejected", "consent": review.consent,
                      "quote_deadlines": review.deadlines}
            if answer:
                inputs.update(consent=answer["consent"], as_of=answer["as_of"])
            if approved:
                why = "Python rechecked stock and quote terms. Only the approved lines can be submitted."
                if review.consent:
                    why += f" The manager authorized the release of {review.release} protected units."
            elif outcome == "invalidated":
                why = "The terms changed before approval. Nothing was submitted for this version."
            else:
                why = "The manager stopped this version. Earlier confirmed actions remain in place."
            result = {"status": outcome, "consent": review.consent, "version": version}
            if outcome == "invalidated" and revised:
                result.update(status="pending", version=revised["next_version"], reason=revised["reason"])
            steps.append(Step(prefix+"decision", f"{title} · v{version}", "Manager",
                              amount if approved else "No new actions", "workflow.resume",
                              inputs, result, why, "done" if approved else "stopped"))

        steps.extend(action_steps(review, submitted, recorded))
        previous = revised["reason"] if revised else None
        if previous and previous != "declined" and index + 1 < len(reviews):
            title = {"quote_expired": "Quote expired", "option_changed": "Plan changed",
                     "approval_changed": "Terms changed", "execution_changed": "Execution paused"}[previous]
            reason = "A new version needs its own approval. Consent does not carry over."
            if previous == "quote_expired":
                supplier = source(review.scenario, "S002")
                reason = f"{supplier}’s quote reached its deadline. Python removed it from the eligible plans. " + reason
            next_review = reviews[index+1]
            if previous == "option_changed":
                function = "workflow.change_option"
                inputs = {"pending_version": version, "previous_plan": review.plan,
                          "option": next_review.option}
                output = {"version": next_review.version, "plan": next_review.plan, "status": "pending"}
            else:
                function = "workflow.needs_review"
                inputs = {"saved_plan": review.plan, "deadlines": review.deadlines,
                          "as_of": revised["as_of"], "completed": len(submitted)}
                output = {"return_value": True, "recorded_change": revised}
            steps.append(Step(prefix+"change", title, "Python", f"v{version} → v{version+1}",
                              function, inputs, output, reason, "changed"))
    return steps


def replacement_steps(review, event):
    """Show only inquiries actually made during replanning."""
    prefix = f"v{review.version}_"
    steps = []
    for index, reply in enumerate(event["history"]):
        name = source(review.scenario, reply["request"]["supplier_id"])
        steps.append(Step(prefix+f"quote_{index}", f"Ask {name} for a replacement", "Agent",
                          reply["status"].title(), "request_supplier_quote", reply["request"], reply,
                          "The planner needs a new quote for the remaining gap.",
                          "done" if reply["status"] in ("full", "partial") else reply["status"]))
    steps.append(Step(prefix+"replan", "Replan remaining need", "Python",
                      money(review.plan.score.spend_cents)+" additional", "execution.review_remainder",
                      {"remaining_scenario": event["scenario"], "quotes": event["history"]},
                      {"version": review.version, "new_plan": review.plan},
                      "Confirmed units count as incoming. Their cost has already been deducted. "
                      "The new plan cannot repeat the earlier orders or use a supplier that declined."))
    return steps


def action_steps(review, rows, events):
    """A lost reply stays visible even when the original order is later confirmed."""
    steps = []
    prefix = f"v{review.version}_"
    calls = [e for e in events if e["kind"] == "execute"]
    for index, row in enumerate(rows):
        tx_id = row["transaction_id"]
        history = [e for e in events if e.get("transaction_id") == tx_id]
        # The row holds the latest status. Show the original timeout before
        # the lookup that resolved it, even when the order is now confirmed.
        lost = any(e["kind"] == "lost_confirmation" for e in history)
        status = "unknown" if lost else row["status"]
        action = review.plan.actions[index]
        call = next((e for e in reversed(calls) if e["starting_index"] <= index), None)
        inputs = {"transaction_id": tx_id, "action": action}
        if call:
            inputs["simulate"] = call["simulate"]
            inputs["as_of"] = call["as_of"]
        name = source(review.scenario, row["source"])
        title = ("Transfer from " if row["kind"] == "transfer" else "Order from ") + name
        explanation = {
            "confirmed": "The simulator confirmed this commitment. Stock changes only on receipt.",
            "unknown": "The reply was lost. Pause all later actions and check this exact ID before continuing.",
            "declined": "The supplier refused the order. Keep earlier confirmations and replan only the remaining need.",
        }[status]
        summary = f"{status.title()} · {row['units']} units · {money(row['cents'])}"
        steps.append(Step(prefix+f"action_{index}", title, "Execution", summary,
                          "execution.execute_approved_plan → _submit", inputs,
                          {"reply": "TimeoutError" if lost else status, "transaction": dict(row, status=status)},
                          explanation, "done" if status == "confirmed" else status))
        for event in history:
            if event["kind"] == "lookup":
                found = event["status"]
                steps.append(Step(prefix+f"lookup_{len(steps)}", "Check original order", "Recovery",
                                  f"{name} · {found}", "execution.check_transaction_status",
                                  {"transaction_id": tx_id}, {"status": found},
                                  "Python looked up the original ID without placing a second order.",
                                  "done" if found == "confirmed" else found))
    if rows and rows[-1]["status"] == "unknown":
        for action in review.plan.actions[len(rows):]:
            name = source(review.scenario, action.source_id)
            steps.append(Step(prefix+"hold_"+action.source_id, f"{name} on hold", "Execution",
                              f"{action.units} units · Not submitted", "", {}, {},
                              "The manager approved this line, but Python is waiting for confirmation "
                              "of the previous order. No transaction ID has been created.", "waiting"))
    return steps


def status_step(review, rows, initial_stock, *, recovered=False):
    """Count only confirmed actions. Unknown orders are neither cancelled nor free."""
    current = [r for r in rows if r["version"] == review.version]
    confirmed = [r for r in rows if r["status"] == "confirmed"]
    spend = sum(r["cents"] for r in confirmed)
    projected = initial_stock + sum(r["units"] for r in confirmed)
    state = "done"
    if review.status == "rejected":
        title = "Replacement declined" if rows else "All plans rejected"
        if not review.plan.actions:
            title = "Closed without new orders"
        why = "No additional actions were submitted. Earlier confirmations remain in effect."
        state = "stopped"
    elif current and current[-1]["status"] == "unknown":
        title, state = "Confirmation missing", "unknown"
        why = (f"Check {current[-1]['transaction_id']} before continuing. "
               f"{money(current[-1]['cents'])} remains unresolved.")
    elif current and current[-1]["status"] == "declined":
        name = source(review.scenario, current[-1]["source"])
        title, state = f"{name} declined", "declined"
        why = "Keep confirmed deliveries and review the remaining need. A new plan requires fresh approval."
    elif len(current) < len(review.plan.actions):
        title, state = "Execution paused", "waiting"
        why = "The plan was approved. Only the remaining actions can be submitted."
    else:
        title = "All actions confirmed" if len(current) == len(rows) else "Replacement confirmed"
        if recovered:
            title = "Order recovered · All actions confirmed"
        why = "Awaiting delivery. Only a receipt changes physical stock."
    return Step("status", title, "Status", f"{money(spend)} confirmed · {projected} projected",
                "execution.transactions", {"run_id": review.run_id}, {"transactions": rows},
                f"{why} Dallas still has {initial_stock} on hand.", state)
