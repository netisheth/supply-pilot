# SupplyPilot | Supplier rules and procurement design

**Dallas sandwich demo · December 25, 2026**

How should the manager stock Dallas for tomorrow without creating a shortage elsewhere? One procurement agent investigates supply. Python ranks feasible plans. The manager approves one combined plan or rejects all options.

The [architecture diagram](architecture.md#components) shows how the agent, tools and manager workflow connect. The [recovery sequence](architecture.md#when-a-confirmation-goes-missing) follows a single order across the café and supplier records.

**Availability-first policy.** Within budget, the chain prioritizes covering forecast sales and protecting safety stock ahead of reducing waste and spend. The planner makes no profit estimate.

## Run it offline

Open the [local app on main](https://github.com/netisheth/supply-pilot/blob/main/README.md#open-the-manager-screen) or follow the [screenshots](screenshots/README.md). The simulation starts at 7:10 PM Dallas time on December 24. **Stock check** shows the shortage before the agent runs. In **Supplier quotes**, keep **Saved examples** and the **Partial offer · Rush available** scenario selected. Select **Behind the scenes** to inspect the [calculation, supplier replies and saved decisions](screenshots/behind-the-scenes/README.md). Inspecting a tile never repeats the action.

Use [notebook 04](../notebooks/04_procurement_agent.ipynb) for supplier decisions, [05](../notebooks/05_workflow_and_memory.ipynb) for the manager pause and [06](../notebooks/06_execution_and_recovery.ipynb) for safe recovery. Notebook 06 starts with Supplier B offering all 25, so its successful plan needs three actions. The default app plan adds a fourth action for Supplier C.

| Question | Code to follow |
| --- | --- |
| What if Supplier B can supply only 15? | `run_procurement(scenario, availability=Availability(b_capacity=15))` returns the initial comparison, quote history, final snapshot and manager options. |
| Can we choose the cheaper plan? | `start(folder, run_id, result.scenario, option="cheaper")` saves that particular plan. The other keys are `recommended` and, where useful, `release`. |
| What needs fresh approval? | `resume` checks stock, constraints and the selected terms. `execute_approved_plan` repeats the check before each new action. |
| What if a reply is lost? | `check_transaction_status` looks up the original ID. Only a definite refusal permits `review_remainder` to seek replacement supply. |

## Supplier rules

One Python simulator applies each supplier’s policies to its private capacity and delivery slots. The agent sees published terms and returned quotes. Unchanged conditions produce repeatable replies.

| Approved supplier | Dallas sandwich catalog | Simulated response policy |
| --- | --- | --- |
| Supplier A · S001 | 1–60 at $2 each. Free delivery at 7:15 AM. | Fixed price and capacity. Decline expedited delivery and quantities above 60. |
| Supplier B · S002 | 1–25 at $2.50 each. Arrival and fee unknown. | Offer up to the requested amount, limited by stock. The app starts with 15 available. The full-supply case allows 25. Charge $8 once. Guarantee 7:45 AM only with a slot. No rush service. |
| Supplier C · S003 | 10–40 at $1.75 each. Standard delivery costs $4 at 8:15 AM, too late for Dallas. | With a rush slot, offer exactly 10 at 7:55 AM for a **$10 total delivery fee**. Otherwise decline rush delivery. |
| Supplier D · S004 | No Dallas sandwich offer. | Skip Supplier D. Require an approved supplier and a matching product and destination. |

Other products keep their catalog terms. Prices are fixed. Quotes reserve no stock and create no orders.

## Request flow

The [seven CSVs](../README.md#explore-the-seven-inputs) supply the forecast, buffers, budget, lots, routes and catalog terms. The [scenario](../supplypilot/records.py) sets the service day, arrival cutoff and transfer permission. Python calculates shortages and transferable surplus by product, café and supplier ID. In **Supplier quotes**, the manager can change **Supplier scenario** and the quote source until opening **Review**.

```mermaid
flowchart TD
    M["Manager inputs"] --> I["Inventory and routes"]
    M --> S["Approved offers"]
    I --> P["Stock check · Python calculates baseline"]
    S --> P
    P --> Qs["Supplier quotes · Select scenario and source"]
    Qs -->|Saved examples| A{"Could a quote reduce the gap?"}
    Qs -->|Live API| Live["Run with OpenRouter"]
    Live --> A
    A -->|Yes| Q["Request eligible quotes"]
    Q --> V["Python validates replies and replans"]
    V --> A
    A -->|Done or limit reached| R["Python ranks final options"]
    R --> H["Compare plans · Explain the trade-offs"]
    H --> D{"Review · Manager decision"}
    D -->|Reject| N["Stop without new commitments"]
    D -->|Approve| E{"Selected plan still valid?"}
    E -->|Yes| X["Submit the next approved action"]
    E -->|Quote expired before approval| Y["Recalculate options without the expired quote"]
    Y --> H
    X --> T{"Status · Is the order confirmed?"}
    T -->|Unknown| U["Check original order · Look up the original ID"]
    U --> T
    T -->|Declined| B["Review remaining need · Keep confirmed actions"]
    B -->|Replacement available| D
    B -->|No replacement| N
    T -->|Confirmed| L{"More approved actions?"}
    L -->|Yes| E
    L -->|No| F["Await delivery"]
```

**Sequence.** Independent inquiries can share a round. Python merges validated replies into a working copy before replanning. Ask Supplier B first here because its reply determines whether to request Supplier C’s rush service.

**Limits.** [procurement.py](../supplypilot/procurement.py) allows two rounds of up to two independent quote requests each. Requests in the same round use the same snapshot. The simulator answers locally, then Python replans once. It excludes known answers, prohibited requests and duplicates. It stops when the target is covered, no useful inquiry remains, the agent skips or the limit is reached. Timeouts and remaining gaps appear in the result. Only confirmed offers can rank.

**Model boundary.** **Saved examples** uses local rules. Only **Supplier quotes** offers [Live API](../PUBLIC-DEMO.md#what-counts-as-a-run). Clicking **Run with OpenRouter · 1 run** authorizes up to four paid model requests. LangChain packages synthetic facts, earlier replies and allowed requests. A model can preview a plan once per round, then ask for quotes or skip. Python validates requests and calculates the final options. Approval, recovery and replanning after refusal run locally in both modes.

## Two agent tools

**[`request_supplier_quote`](../supplypilot/supplier.py)** handles standard and rush quotes. The earlier `ask_supplier` exercise in notebook 03 only fills in missing fields.

- Send supplier, product and café IDs, service day, quantity and service level.
- Return full, partial, declined or unconfirmed status, with available quantity, unit price, fee, arrival, stock expiry, quote validity and any reason. Keep quote history. Never combine standard and rush capacity from the same supplier for the same destination.

**[`optimize_sourcing_plans`](../supplypilot/sourcing.py)** wraps `compare_sourcing_plans`.

- Evaluate the validated snapshot and optional transfer or buffer scenario. Return ranked actions, projected stock by café, missed sales, buffer gaps, waste, cost and exclusions.
- Python always computes the baseline and final ranking. It retains `get_inventory_position` and `find_suppliers`. The agent chooses inquiries. Python explains the trade-offs from the actual scores. The model cannot invent terms, change priorities or authorize spending.

## How Python chooses a recommendation

1. **Check feasibility.** Exclude reserved or expired units, expired quotes and late or incomplete offers. A zero fee means free delivery. Enforce whole units, minimums, capacity, route limits and total budget. Use integer cents. Count each delivery or transfer fee once.
2. **Protect each café.** Transfer the earliest-expiring surplus first. Protect forecast demand and buffer. Show a buffer release separately with its impact on the donor. Require explicit consent for the exact quantity.
3. **Rank in order.** Minimize missed sales, imbalance in proportional demand coverage, missing buffer units, unsold units expiring at close, then total cost. Break ties by fewer actions. Reconsider all uncommitted quantities after each round.
4. **Show distinct choices.** Recommend the best plan that protects donor buffers. Where useful, include a cheaper option and a labeled exception. Show projected stock, forecast sales at risk, buffers retained against original targets, expected waste, total and incremental spend, and remaining budget. Name the comparison plan.

<a id="worked-example--b-can-supply-only-15"></a>

## Worked example | Supplier B can supply only 15

Dallas (C001) needs 120 sandwiches (P001) plus five protected units by 8 AM. It holds 20. Plano (C002) can spare 20 for a $6 transfer. Allen (C003) has no surplus. The budget is $240.

Transferring 20 from Plano and buying 60 from Supplier A costs **$126.00** and leaves 25 uncovered. Supplier B can supply only 15. The agent asks Supplier C about expediting the remaining 10.

| Manager’s choice | Spend | Budget left | Dallas stock after receipt | Sales at risk | Buffer units in Dallas / Plano |
| --- | ---: | ---: | ---: | ---: | ---: |
| **Add Supplier C’s rush delivery** | **$199.00** | **$41.00** | **125** | **0** | **5 / 5** |
| Stop after Supplier B | $171.50 | $68.50 | 115 | 5 | 0 / 5 |
| Use Plano’s buffer (consent required) | $171.50 | $68.50 | 120 | 0 | 0 / 0 |

**Why recommend Supplier C?** All three options project zero waste at close. The extra $27.50 buys 10 sandwiches at $1.75 each plus $10 delivery.

- **Compared with stopping after Supplier B**, rush delivery protects five forecast sales and restores Dallas’s five-unit buffer. The $5.50 per forecast sale protected measures extra spend. The future value of the five remaining sandwiches is unknown.
- **Compared with releasing Plano’s buffer**, rush delivery covers the same forecast sales and preserves five buffer units at each café.

If Supplier B confirms all 25, stop at **$196.50** without asking Supplier C. If Supplier C declines, remove the rush option. Dallas physically holds 20 until receipt.

## Quote validity, approval and recovery

**Manager review.** `Review.deadlines` gives the expiry for each selected quote in Dallas time. `Review.time_left(now)` reports the time remaining on the earliest quote. Supplier B’s quote expires at 7:30 PM on December 24. Delivery is due by 8 AM on December 25. An unexpired quote still requires an availability check.

**Approval.** [LangGraph checkpoints the pause](../supplypilot/workflow.py) separately from the [SQLite business records](../README.md#why-sqlite). Opening **Review** saves the option, actions, terms and version. Approval records any required buffer consent. The caller passes a current scenario or a function that reads a new one before each action. The simulated clock advances explicitly with `scenario.at(now)`. The service day stays fixed. Changes to an unused quote do not replace a valid selection. A material change pauses on a revised recommendation with no approval or consent carried forward.

| Acceptance case | Required behavior |
| --- | --- |
| At 7:29 PM, only the clock has advanced | Keep the same version and approval status. |
| At or after 7:30 PM, the selected plan still depends on Supplier B’s expired quote | Block execution. Refresh or exclude that quote, replan and request a new decision. |
| Relevant stock, capacity, terms or constraints change, even at the same price | Recheck feasibility, create a revised version and require fresh approval and any buffer consent. |
| A supplier cannot confirm availability | Keep the offer out of executable plans and show the unresolved gap. |

**Recovery.** Only [Python](../supplypilot/execution.py) calls `execute_approved_plan`. In the default case, select a scenario under **Simulate on approval** in **Review**.

| Simulation | What the manager sees |
| --- | --- |
| All confirmations arrive | [Four confirmed actions](screenshots/behind-the-scenes/41-commitments.png) bring the projection to 125. Dallas still holds 20 until receipt. |
| Supplier B’s confirmation is lost | [Supplier C stays on hold](screenshots/behind-the-scenes/README.md#lost-confirmation). **Check original order** looks up Supplier B’s transaction ID. A lookup remains valid after quote expiry. Execution waits while the status is unknown. |
| Supplier B declines the order | [Review remaining need](screenshots/behind-the-scenes/README.md#supplier-refusal) opens **Review** for the remaining gap. The manager keeps 80 confirmed incoming units and has \$114 available. Approving Supplier C’s ten adds \$27.50 and brings Dallas to 110 projected. |
| Supplier B’s quote expires | [Version 1 sends no orders](screenshots/behind-the-scenes/37-expired-quote.png). The app advances to Supplier B’s deadline before approval and returns to **Compare plans** for a new decision. Notebook 06 also demonstrates expiry after the first two actions. |

## Week 3 assumptions and future enhancements

One service day, three cafés, no warehouse. Use synthetic data, approved suppliers and **Saved examples** by default. Live model calls require opt-in. All commitments are simulated.

| Week 3 assumption | Future enhancement |
| --- | --- |
| Each product has a separate budget and delivery fees. | **First priority** is to plan products together when they share a supplier, destination and delivery window. Count shared fees once when permitted. |
| Sales at risk and waste are measured in units. | Compare expected profit using selling prices, incremental costs, lost sales, leftover value and disposal costs. Count procurement costs once. |
| The manager supplies forecasts and sets buffers as service policy. | Forecast demand using day of week, weather and events. Size buffers using forecast error and service targets. |
| Each approved route is suitable for the product. Its flat fee estimates labor and transport. | Model staffing, travel time, refrigerated transport and handling constraints explicitly. |
| Suppliers sell whole units subject to minimums. Only quote expiry and arrival deadlines apply. | Add case-pack multiples and supplier order-placement cutoffs. |
| Inventory records are accurate. Only receipts change physical stock. | Record short deliveries, quality rejections, shrinkage and stock corrections. |
| Supplier replies follow fixed rules and daily availability. | Track promised versus received quantities and arrival times across runs to estimate reliability. |
| The manager approves or rejects a complete plan. | Allow individual line edits, then reprice, revalidate and approve the new version. |
