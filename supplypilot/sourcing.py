"""Compare proposals for one product. No action here changes stock or places an order."""

from dataclasses import dataclass, replace
from datetime import datetime
from math import lcm

from supplypilot.records import CafeId, Lot, Offer, Route, Scenario

# region Usable stock and supplier eligibility

@dataclass(frozen=True)
class Position:
    demand: int
    buffer: int
    usable: int
    expiring: int
    lots: tuple[Lot, ...]
    incoming: int = 0
    incoming_expiring: int = 0

    # Promised deliveries reduce what a café still needs. Only stock already
    # on its shelves can be sent to another café.
    @property
    def gap(self) -> int:
        return max(0, self.demand + self.buffer - self.usable - self.incoming)

    @property
    def surplus(self) -> int:
        return max(0, self.usable - self.demand - self.buffer)

    def pick(self, units: int, already_picked: int = 0) -> tuple[tuple[str, int], ...]:
        """Pick earliest-expiring units, skipping quantities assigned to other routes."""
        if min(units, already_picked) < 0 or units + already_picked > self.surplus:
            raise ValueError("Transfer would use protected stock")
        picks = []
        for lot in self.lots:
            available = lot.quantity - lot.reserved
            skip = min(available, already_picked)
            already_picked -= skip
            take = min(units, available - skip)
            if take:
                picks.append((lot.lot_id, take))
                units -= take
            if not units:
                break
        return tuple(picks)


def get_inventory_position(scenario: Scenario) -> dict[CafeId, Position]:
    positions = {}
    for row in scenario.demand:
        # Food dated for the service day can still sell that day. Sorting here
        # lets pick() use the lots that expire soonest on every route.
        lots = sorted(
            (lot for lot in scenario.inventory
             if lot.cafe_id == row.cafe_id and lot.expires_on >= scenario.day
             and lot.quantity > lot.reserved),
            key=lambda lot: (lot.expires_on, lot.lot_id),
        )
        usable = sum(lot.quantity - lot.reserved for lot in lots)
        expiring = sum(lot.quantity - lot.reserved for lot in lots if lot.expires_on == scenario.day)
        positions[row.cafe_id] = Position(row.demand, row.buffer, usable, expiring, tuple(lots),
                                          row.incoming, row.incoming_expiring)
    return positions


def find_suppliers(scenario: Scenario) -> tuple[Offer, ...]:
    """Return catalog terms, including incomplete offers, for approved suppliers only."""
    approved = {s.supplier_id for s in scenario.suppliers if s.approved}
    return tuple(o for o in scenario.offers if o.supplier_id in approved)


# Supplier approval lets us ask for terms. Each offer still has to qualify
# for this café's budget, delivery window and service day.
def _issues(offer: Offer, scenario: Scenario) -> list[str]:
    issues = []
    for field, label in (("capacity", "capacity"), ("unit_cents", "price"),
                         ("fee_cents", "delivery fee"), ("arrival", "guaranteed arrival")):
        if getattr(offer, field) is None:
            issues.append(f"confirm {label}")
    if offer.capacity is not None and offer.capacity < offer.minimum:
        issues.append("capacity below minimum")
    if offer.unit_cents is not None and offer.fee_cents is not None:
        if offer.minimum * offer.unit_cents + offer.fee_cents > scenario.budget_cents:
            issues.append("minimum order over budget")
    if offer.arrival is not None and offer.arrival > scenario.cutoff:
        issues.append("late delivery")
    if offer.arrival is not None and datetime.combine(scenario.day, offer.arrival) <= scenario.as_of:
        issues.append("delivery time passed")
    if offer.valid_until <= scenario.as_of:
        issues.append("expired quote")
    if offer.expires_on < scenario.day:
        issues.append("expired stock")
    return issues

# endregion


# region What a plan contains and how it ranks

@dataclass(frozen=True)
class Action:
    terms: Route | Offer
    units: int
    cost_cents: int
    lots: tuple[tuple[str, int], ...] = ()

    @property
    def source_id(self) -> str:
        return self.terms.source_cafe_id if isinstance(self.terms, Route) else self.terms.supplier_id


@dataclass(frozen=True)
class Balance:
    available: int
    expiring: int


@dataclass(frozen=True, order=True)
class Score:
    # Field order is the decision rule. A lower score wins.
    missed_sales: int
    imbalance: int
    missing_buffer: int
    waste: int
    spend_cents: int


@dataclass(frozen=True)
class Plan:
    actions: tuple[Action, ...]
    projected: dict[CafeId, Balance]
    score: Score


@dataclass(frozen=True)
class Exclusion:
    source_id: str
    destination_cafe_id: CafeId
    reason: str


@dataclass(frozen=True)
class Comparison:
    positions: dict[CafeId, Position]
    plans: tuple[Plan, ...]
    excluded: tuple[Exclusion, ...]

    @property
    def best(self) -> Plan:
        return self.plans[0]

# endregion


# region Feasible transfers and purchases

def _sources(scenario: Scenario, positions: dict[CafeId, Position]):
    choices = []
    excluded = []
    for route in scenario.routes:
        if not positions[route.source_cafe_id].surplus or not positions[route.destination_cafe_id].gap:
            continue
        if not scenario.allow_transfers:
            excluded.append(Exclusion(route.source_cafe_id, route.destination_cafe_id, "transfers disabled"))
        elif datetime.combine(scenario.day, route.arrival) <= scenario.as_of:
            excluded.append(Exclusion(route.source_cafe_id, route.destination_cafe_id, "transfer time passed"))
        elif route.arrival > scenario.cutoff:
            excluded.append(Exclusion(route.source_cafe_id, route.destination_cafe_id, "late transfer"))
        elif route.fee_cents > scenario.budget_cents:
            excluded.append(Exclusion(route.source_cafe_id, route.destination_cafe_id, "transfer over budget"))
        else:
            choices.append(route)
    approved = find_suppliers(scenario)
    for offer in scenario.offers:
        issues = _issues(offer, scenario) if offer in approved else ["unapproved supplier"]
        if issues:
            excluded.append(Exclusion(offer.supplier_id, offer.destination_cafe_id, ", ".join(issues)))
        elif positions[offer.destination_cafe_id].gap:
            choices.append(offer)
    return choices, tuple(excluded)


def _score(positions, balances, weights, spend) -> Score:
    missed = imbalance = missing_buffer = waste = 0
    for cafe, p in positions.items():
        stock = balances[cafe]
        short = max(0, p.demand - stock.available)
        missed += short
        # Among equal totals, minimize sum(shortfall² / demand). This favors
        # equal service rates including stock each café already holds.
        imbalance += short * short * weights[cafe]
        missing_buffer += max(0, p.buffer - max(0, stock.available - p.demand))
        # Earlier expiry is used first. Only unsold units expiring at close are waste.
        waste += max(0, stock.expiring - p.demand)
    return Score(missed, imbalance, missing_buffer, waste, spend)


def _options(terms, positions, balances, budget, day):
    """Yield each feasible whole-unit quantity for this route or direct delivery."""
    dest = terms.destination_cafe_id
    current = balances[dest]
    need = positions[dest].demand + positions[dest].buffer - current.available
    if need <= 0 or terms.fee_cents > budget:
        return
    if isinstance(terms, Route):
        donor = positions[terms.source_cafe_id]
        left = balances[terms.source_cafe_id]
        used = donor.usable + donor.incoming - left.available
        limit = min(need, donor.surplus - used, terms.capacity)
        for units in range(1, limit + 1):
            soon = min(units, left.expiring - donor.incoming_expiring)
            updated = balances.copy()
            updated[terms.source_cafe_id] = Balance(left.available - units, left.expiring - soon)
            updated[dest] = Balance(current.available + units, current.expiring + soon)
            yield Action(terms, units, terms.fee_cents, donor.pick(units, used)), updated
    else:
        # Allow excess only when required by a supplier minimum.
        limit = min(terms.capacity, max(need, terms.minimum))
        for units in range(terms.minimum, limit + 1):
            cost = terms.fee_cents + units * terms.unit_cents
            if cost > budget:
                break
            soon = units if terms.expires_on == day else 0
            updated = balances.copy()
            updated[dest] = Balance(current.available + units, current.expiring + soon)
            yield Action(terms, units, cost), updated

# endregion


# region Search across combinations of sources

def compare_sourcing_plans(scenario: Scenario, *, release: int = 0) -> Comparison:
    """Search the small sample exactly, keeping the best plan per set of sources."""
    positions = get_inventory_position(scenario)
    if type(release) is not int or release < 0:
        raise ValueError("Use a nonnegative whole-unit release")

    # Only picking can use the exception. Score every plan against the original buffers.
    picking = positions.copy()
    if release:
        plano = positions.get("C002")
        if scenario.product_id != "P001" or not plano or plano.gap or release > plano.buffer:
            raise ValueError("Cannot release that many protected sandwiches from Plano")
        picking["C002"] = replace(plano, buffer=plano.buffer - release)
    choices, excluded = _sources(scenario, picking)
    start = {c: Balance(p.usable + p.incoming, p.expiring + p.incoming_expiring)
             for c, p in positions.items()}
    # Integer weights avoid floating point ties in proportional allocation.
    scale = lcm(*(p.demand for p in positions.values() if p.demand))
    weights = {c: scale // p.demand if p.demand else 0 for c, p in positions.items()}
    best = {}

    def search(index, balances, actions, spend, selected):
        if index == len(choices):
            # The source indices group plans that use the same routes and
            # suppliers. Only the best quantities for each group reach the report.
            score = _score(positions, balances, weights, spend)
            if selected not in best or score < best[selected].score:
                best[selected] = Plan(actions, balances, score)
            return

        # First skip this source, then try each affordable quantity from it.
        # Skipping every source shows what happens if we take no action.
        search(index + 1, balances, actions, spend, selected)
        remaining = scenario.budget_cents - spend
        for action, updated in _options(choices[index], positions, balances, remaining, scenario.day):
            search(index + 1, updated, actions + (action,), spend + action.cost_cents,
                   selected + (index,))

    if not release:
        search(0, start, (), 0, ())
    else:
        # Fix this transfer first. The planner can still change every purchase.
        route = next((r for r in choices if isinstance(r, Route)
                      and (r.source_cafe_id, r.destination_cafe_id) == ("C002", "C001")), None)
        if route:
            choices.remove(route)
            for action, balances in _options(route, picking, start, scenario.budget_cents, scenario.day):
                if action.units == plano.surplus + release:
                    search(0, balances, (action,), action.cost_cents, ())
        if not best:
            raise ValueError("No feasible transfer for the exact proposed release")
    plans = sorted(best.values(), key=lambda plan: (plan.score, len(plan.actions)))
    return Comparison(positions, tuple(plans), excluded)


def optimize_sourcing_plans(scenario: Scenario, *, allow_transfers: bool = True,
                            release: int = 0) -> Comparison:
    """Try a purchasing scenario. A what-if cannot override the manager's transfer ban."""
    if type(allow_transfers) is not bool:
        raise ValueError("Transfer permission must be true or false")
    if not allow_transfers:
        scenario = scenario.model_copy(update={"allow_transfers": False})
    return compare_sourcing_plans(scenario, release=release)

# endregion


# region Manager choices and buffer exceptions

@dataclass(frozen=True)
class PlanOption:
    key: str
    label: str
    plan: Plan
    release: int
    buffers: dict[CafeId, int]
    remaining_cents: int
    comparison_key: str | None
    incremental_cents: int
    explanation: str


def _without_rush(result: Comparison) -> Plan:
    return next(plan for plan in result.plans if not any(
        isinstance(a.terms, Offer) and a.terms.service_level == "rush" for a in plan.actions
    ))


def _release_needed(result: Comparison) -> int:
    """Can an existing transfer cover more sales without paying for rush delivery?"""
    standard = _without_rush(result)
    for action in standard.actions:
        if action.source_id == "C002" and action.terms.destination_cafe_id == "C001":
            plano = result.positions["C002"]
            short = result.positions["C001"].demand - standard.projected["C001"].available
            room = action.terms.capacity - plano.surplus
            return max(0, min(short, plano.buffer, room))
    return 0


def _difference(extra: int, units: str) -> str:
    if not extra:
        return f"the same number of {units}"
    return f"{abs(extra)} {'more' if extra > 0 else 'fewer'} {units}"


def manager_options(scenario: Scenario, *, comparison: Comparison | None = None) -> tuple[PlanOption, ...]:
    """Offer a recommendation, a lower-cost plan and a useful buffer exception, if available."""
    result = comparison or optimize_sourcing_plans(scenario)
    best = result.best
    # Plans are already ranked by service. The first cheaper one preserves
    # as much coverage as possible while cutting spend.
    cheaper = next((p for p in result.plans
                    if p.actions and p.score.spend_cents < best.score.spend_cents), None)
    choices = {"recommended": best}
    labels = {"recommended": "Recommended plan", "cheaper": "Lower-cost plan"}
    if cheaper:
        choices["cheaper"] = cheaper

    release = _release_needed(result) if scenario.product_id == "P001" else 0
    if release:
        choices["release"] = _without_rush(optimize_sourcing_plans(scenario, release=release))
        labels["release"] = f"Release {release} from {scenario.cafe_names['C002']} with consent"

    options = []
    for key, plan in choices.items():
        buffers = {c: min(p.buffer, max(0, plan.projected[c].available - p.demand))
                   for c, p in result.positions.items()}
        reference = "cheaper" if key == "recommended" and cheaper else "recommended"
        score = plan.score
        other = choices[reference].score
        extra = score.spend_cents - other.spend_cents
        explanation = f"{score.missed_sales} sales at risk and {score.missing_buffer} buffer units missing."
        if reference != key:
            cost = f"${abs(extra) / 100:.2f} {'more' if extra > 0 else 'less'}" if extra else "the same"
            sales = other.missed_sales - score.missed_sales
            protected = other.missing_buffer - score.missing_buffer
            explanation = (
                f"Compared with the {labels[reference].lower()}, this costs {cost}. "
                f"It protects {_difference(sales, 'forecast sales')} "
                f"and {_difference(protected, 'buffer units')}."
            )
            if extra > 0 and sales > 0:
                explanation += f" That is ${extra / 100 / sales:.2f} per additional forecast sale protected."
            if score.waste != other.waste:
                explanation += f" Expected waste is {score.waste} units versus {other.waste}."
        options.append(PlanOption(
            key, labels[key], plan, release if key == "release" else 0, buffers,
            scenario.budget_cents - score.spend_cents, reference if reference != key else None,
            extra, explanation,
        ))
    return tuple(options)

# endregion
