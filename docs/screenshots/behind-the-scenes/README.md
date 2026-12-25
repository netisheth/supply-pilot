# Behind the scenes

**Why does Dallas ask B for 25 sandwiches, then ask C for just ten?** Follow the green path on the left. The selected tile opens its inputs and results on the right. Dashed lines mark the branch the agent skipped.

In the [Streamlit app](../../../README.md#open-the-manager-screen), open **Behind the scenes** and select a tile or use **Previous** and **Next**. Expand the arrows under **What went in** and **What came back** to inspect the values. Viewing a step never repeats a request or order.

These are offline simulations with synthetic data. Each alternative starts from its own run. Select any screenshot for the full-resolution PNG. Screens 05, 07, 08 and 20 come from the [manager walkthrough](../README.md).

[Stock and quotes](#stock-and-quotes) · [Supplier alternatives](#supplier-alternatives) · [Manager decisions](#manager-decisions) · [Confirmed orders](#confirmed-orders) · [Lost confirmation](#lost-confirmation) · [Supplier refusal](#supplier-refusal)

## Stock and quotes

Dallas needs 120 sandwiches for sales and five for its buffer by 8 AM. The [planner](../../../supplypilot/sourcing.py) starts with usable stock and guaranteed deliveries. Prices in the expanded records are in cents.

| 27 · Check Dallas stock | 28 · Build the initial plan |
| --- | --- |
| [![Dallas inventory position with demand 120, buffer 5 and usable stock 20](27-stock-gap.png)](27-stock-gap.png) | [![The initial plan scores 20 missed sales and five missing buffer units](28-initial-plan.png)](28-initial-plan.png) |
| Under `positions`, Dallas is `C001`. Its shortfall is **120 + 5 − 20 = 105**. | Plano can send 20 and A can deliver 60. The $126 plan projects 100 in Dallas, leaving 25 uncovered. |

| 29 · Ask B for 25 | 30 · Ask C for ten |
| --- | --- |
| [![Standard request for 25 and B’s partial offer of 15 by 7:45 AM](29-partial-quote.png)](29-partial-quote.png) | [![Rush request for ten and C’s full offer by 7:55 AM](30-rush-quote.png)](30-rush-quote.png) |
| Compare `quantity` with `capacity`. B offers 15 at \$2.50 each plus \$8 delivery. Dallas now projects **115**. | C’s standard delivery misses the cutoff. The rush quote covers the remaining ten for **\$27.50**, including the \$10 fee. |

The [supplier simulator](../../../supplypilot/supplier.py) returns a quote. Between those two inquiries, [`dallas_gap`](../../../supplypilot/procurement.py) checks how many units are still missing. Both inquiries leave confirmed spend at zero.

## Supplier alternatives

Change **Supplier scenario** under **Supplier quotes** to follow a different branch.

| 07 · B offers 15 | 08 · B offers all 25 |
| --- | --- |
| [![The gap calculation returns ten uncovered units and takes the rush branch](../07-rush-decision-map.png)](../07-rush-decision-map.png) | [![The gap is zero and the agent stops supplier inquiries](../08-skip-rush.png)](../08-skip-rush.png) |
| `125 − 115 = 10`. The agent asks C for the remaining ten. | `125 − 125 = 0`. The agent skips C. The [full-supply plan](../09-full-supply.png) costs $196.50. |

| 31 · B cannot guarantee arrival | 32 · C has no rush slot |
| --- | --- |
| [![An unconfirmed quote from B has capacity 25 and a null arrival time](31-unconfirmed-arrival.png)](31-unconfirmed-arrival.png) | [![The rush inquiry returns declined with no offer](32-rush-unavailable.png)](32-rush-unavailable.png) |
| B lists 25 available, but `arrival` is missing. Python excludes B. With C’s ten, Dallas projects 110. | In this run B guarantees 15. C declines the inquiry, leaving Dallas at 115 with five sales at risk. |

## Manager decisions

Return to the [three plans](../03-compare-plans.png) with B offering 15 and C offering ten. Open **Review** to save the selected plan. The [workflow](../../../supplypilot/workflow.py) pauses before any transfer or purchase.

| 33 · Rank three plans | 05 · Pause for approval |
| --- | --- |
| [![Recommended option with an incremental cost of 2750 cents and 4100 cents remaining](33-rank-plans.png)](33-rank-plans.png) | [![LangGraph returns a pending review with a checkpoint for version one](../05-approval-checkpoint.png)](../05-approval-checkpoint.png) |
| The extra \$27.50 protects five sales and restores five buffer units. The recommended plan leaves \$41 of the budget. | `workflow.start` saves version 1. The manager can return to the same review. Confirmed spend is $0. |

| 34 · Approve the recommended plan | 35 · Authorize a buffer release |
| --- | --- |
| [![Version one approved after checking three quote deadlines, with consent false](34-approval.png)](34-approval.png) | [![Approval of the release option records explicit consent for five protected units](35-buffer-consent.png)](35-buffer-consent.png) |
| The manager approves all four actions for $199. Plano keeps its buffer, so `consent` is false. | The [release option](../15-consent-required.png) uses 25 from Plano. The manager checks the consent box for the five protected units. |

| 36 · Reject the plan | 37 · Block an expired quote |
| --- | --- |
| [![The manager declines version one and the workflow ends without actions](36-rejection.png)](36-rejection.png) | [![B’s deadline matches the approval time and the change record advances to version two](37-expired-quote.png)](37-expired-quote.png) |
| The manager chooses `approve = false`. The run ends with the full $240 available. | At 7:30 PM, B’s quote expires. Python blocks version 1. The [revised plan](../12-expired-quote.png) needs a fresh decision. |

## Confirmed orders

Follow the $199 approval from screen 34. [Execution](../../../supplypilot/execution.py) assigns each action a transaction ID. The ending `v1:3` identifies the third action in version 1 of this run.

| 38 · Transfer from Plano | 39 · Purchase from B |
| --- | --- |
| [![Confirmed transfer of 20 from café C002 for 600 cents](38-plano-transfer.png)](38-plano-transfer.png) | [![Confirmed purchase of 15 from supplier S002 for 4550 cents](39-purchase.png)](39-purchase.png) |
| Plano commits to sending 20 for $6. The record identifies this as a transfer. | After A confirms 60, B confirms 15 for $45.50. The transaction records the supplier, units and full cost. |

| 40 · Confirm C’s rush delivery | 41 · Reconcile all four commitments |
| --- | --- |
| [![The fourth action confirms ten from supplier S003 for 2750 cents](40-rush-purchase.png)](40-rush-purchase.png) | [![Four transactions with A’s 60-unit purchase expanded and 125 projected in Dallas](41-commitments.png)](41-commitments.png) |
| C confirms ten for $27.50. The transfer and three purchases now cover all 105 missing units. | The expanded record shows A’s $120 order. Dallas projects **125 after delivery** and still has **20 on hand**. Only a receipt changes stock. |

## Lost confirmation

In **Review**, choose **Supplier B’s confirmation is lost** under **Simulate on approval**. Compare the transaction ID on screens 42 and 20. The same ID appears in both because the manager checks the original order.

| 42 · B’s reply times out | 43 · Hold C’s order |
| --- | --- |
| [![The simulator returns TimeoutError and B’s transaction stays unknown](42-missing-reply.png)](42-missing-reply.png) | [![C is on hold with no submission, tool call or transaction ID](43-order-on-hold.png)](43-order-on-hold.png) |
| Plano and A account for \$126 confirmed. B’s \$45.50 stays unresolved. A missing reply leaves the order’s status `unknown`. | Python pauses before C. The blank result area shows that no request went out for this action. |

| 20 · Check the original order | 44 · Continue with C |
| --- | --- |
| [![The lookup returns confirmed for the original B transaction ending in v1:3](../20-lookup-history.png)](../20-lookup-history.png) | [![After the lookup, C is confirmed as transaction four in the same run](44-resume-after-lookup.png)](44-resume-after-lookup.png) |
| On **Status**, select **Check original order**. `check_transaction_status` looks up `partial-506a564b4298:v1:3` and finds B’s confirmation. | C gets the next ID, ending in `v1:4`. The [recovered plan](../19-order-recovered.png) totals $199 with exactly one B order. |

## Supplier refusal

Choose **Supplier B declines the order** for a separate run. A definite refusal lets the manager replan immediately. [`review_remainder`](../../../supplypilot/execution.py) counts earlier commitments as incoming and deducts their cost from the budget.

| 45 · Record B’s refusal | 46 · Replan the remaining need |
| --- | --- |
| [![B’s transaction has status declined and the first two actions stay confirmed](45-order-declined.png)](45-order-declined.png) | [![Version two includes a single new action for ten units at 2750 cents](46-replan-remainder.png)](46-replan-remainder.png) |
| The transfer and A’s order still bring 80 units. Dallas projects 100 and has $114 left to spend. | The [replacement review](../22-replacement-review.png) contains just C’s ten rush units. The original approval covered a different plan. |

| 47 · Approve version 2 | 48 · Check the replacement |
| --- | --- |
| [![Version two approved for the additional 27.50 dollars with only C’s deadline](47-replacement-approval.png)](47-replacement-approval.png) | [![C’s replacement order is transaction one of version two with 110 projected in Dallas](48-replacement-status.png)](48-replacement-status.png) |
| The manager approves one additional purchase for $27.50. The original approval remains visible above it. | C’s transaction ends in `v2:1`. Total spend is $153.50. Dallas projects 110 and still risks missing ten sales. |

| 49 · Ask C when no rush slot is available | 50 · Review an empty replacement plan |
| --- | --- |
| [![C declines a replacement inquiry for ten rush units](49-replacement-inquiry.png)](49-replacement-inquiry.png) | [![The pending replacement has an empty action list and zero additional cost](50-no-replacement.png)](50-no-replacement.png) |
| In this alternative, B declines the order and C cannot offer a rush slot. The inquiry returns no offer. | The empty `actions` list explains the [option to close](../24-no-replacement.png). Closing keeps the 80 units already confirmed. |

[Manager walkthrough](../README.md) · [Architecture diagrams](../../architecture.md) · [Run the app](../../../README.md#open-the-manager-screen) · [How the map reads saved steps](../../../supplypilot/ui/map_view.py) · [Decision map tests](../../../tests/test_decision_map.py)
