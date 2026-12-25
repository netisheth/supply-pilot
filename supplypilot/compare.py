"""Read-only reports and the controlled replay of B’s delivery terms."""

from supplypilot.records import Route, Scenario
from supplypilot.sourcing import Comparison, Score

SANDWICHES_ID = "P001"
DALLAS_ID = "C001"
SUPPLIER_B_ID = "S002"

# Keep the original command-line shortcuts stable across display-name changes.
PRODUCT_ALIASES = {
    "sandwiches": SANDWICHES_ID,
    "croissants": "P002",
    "muffins": "P003",
    "bottled_juice": "P004",
    "fruit_cups": "P005",
}


def with_confirmed_b(scenario: Scenario) -> Scenario:
    """Replay the example reply in memory without filling in the original catalog."""
    if scenario.product_id != SANDWICHES_ID:
        raise ValueError("B's sample reply only covers sandwiches")
    inputs = scenario.model_dump()
    for offer in inputs["offers"]:
        if (offer["supplier_id"] == SUPPLIER_B_ID
                and offer["destination_cafe_id"] == DALLAS_ID):
            offer.update(arrival="07:45", fee_cents=800)
            return Scenario(**inputs)
    raise ValueError("Missing B's Dallas sandwich offer")


def money(cents: int) -> str:
    return f"${cents / 100:.2f}"


def advantage(first: Score, second: Score) -> str:
    # Follow the planner's Score fields in order. The first difference
    # explains why the higher-ranked plan won, even when it costs more.
    if first.missed_sales != second.missed_sales:
        return f"covers {second.missed_sales - first.missed_sales} more expected sales"
    if first.imbalance != second.imbalance:
        return "covers a more even share of each café’s demand"
    if first.missing_buffer != second.missing_buffer:
        return f"protects {second.missing_buffer - first.missing_buffer} more buffer units"
    if first.waste != second.waste:
        return f"avoids {second.waste - first.waste} units of expected waste"
    if first.spend_cents != second.spend_cents:
        return f"saves {money(second.spend_cents - first.spend_cents)} for the same coverage and waste"
    return "ties on service, waste and cost"


def report(scenario: Scenario, comparison: Comparison) -> str:
    best = comparison.best
    cafes = scenario.cafe_names
    names = cafes | scenario.supplier_names
    cafe_width = max(10, max(map(len, cafes.values())) + 1)
    lines = [
        f"{scenario.product_name}   {scenario.day}   "
        f"Due by {scenario.cutoff:%H:%M} Dallas time   Budget {money(scenario.budget_cents)}",
        "",
        f"{'Café':<{cafe_width}} On hand  Usable  Demand  Buffer   Gap  Spare  Projected usable",
    ]
    for cafe_id, cafe_name in cafes.items():
        p = comparison.positions[cafe_id]
        on_hand = sum(lot.quantity for lot in scenario.inventory if lot.cafe_id == cafe_id)
        lines.append(
            f"{cafe_name:<{cafe_width}}{on_hand:8}{p.usable:8}{p.demand:8}{p.buffer:8}{p.gap:6}{p.surplus:7}"
            f"{best.projected[cafe_id].available:18}"
        )

    labels = [
        ", ".join(f"{a.units} {names[a.source_id]} → {cafes[a.terms.destination_cafe_id]}"
                  for a in plan.actions)
        or "No action"
        for plan in comparison.plans
    ]
    width = max(20, *map(len, labels))
    lines.extend(["", f"{'   Ranked proposals':<{width+3}}  Missed sales  Buffer gap  Waste     Spend"])
    for i, (plan, label) in enumerate(zip(comparison.plans, labels), 1):
        s = plan.score
        lines.append(
            f"{i:2} {label:<{width}}{s.missed_sales:14}{s.missing_buffer:12}"
            f"{s.waste:7}{money(s.spend_cents):>10}"
        )

    short = best.score.missed_sales + best.score.missing_buffer
    lines.extend(["", f"First choice ({short} units still needed)" if short else "First choice"])
    if len(comparison.plans) > 1:
        reason = advantage(best.score, comparison.plans[1].score)
        lines.append(f"  Compared with option 2, this plan {reason}.")
    for action in best.actions:
        terms = action.terms
        source = names[action.source_id]
        destination = cafes[terms.destination_cafe_id]
        if isinstance(terms, Route):
            lots = ", ".join(f"{n} from {lot}" for lot, n in action.lots)
            detail = f"Transfer {action.units} from {source} to {destination} ({lots})"
        else:
            detail = f"Buy {action.units} from {source} for {destination}"
        lines.append(
            f"  {detail} by {terms.arrival:%H:%M}. Cost including fees is {money(action.cost_cents)}."
        )
    if not best.actions:
        lines.append("  No transfer or purchase.")
    lines.append(f"  {money(scenario.budget_cents - best.score.spend_cents)} remaining.")
    if best.score.missed_sales:
        for cafe_id, p in comparison.positions.items():
            cafe = cafes[cafe_id]
            available = best.projected[cafe_id].available
            if available < p.demand:
                lines.append(f"  {cafe} can serve {available} of {p.demand} expected sales.")
            protected = min(p.buffer, max(0, available - p.demand))
            if protected:
                lines.append(f"  {cafe} keeps {protected} for unexpected sales.")
        lines.append("  Releasing safety stock requires explicit approval.")
    if comparison.excluded:
        lines.extend(["", "Excluded from proposals"])
        for item in comparison.excluded:
            lines.append(f"  {names[item.source_id]} to {cafes[item.destination_cafe_id]}: {item.reason}")
    return "\n".join(lines)
