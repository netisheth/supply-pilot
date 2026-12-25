# Behind the scenes

**Why ask Supplier B for 25 sandwiches and Supplier C for just ten?** The decision map shows the stock calculation, each supplier inquiry and the manager’s decision. Solid lines mark the path taken. Dashed lines mark the skipped branch.

[Open SupplyPilot](https://supply-pilot.streamlit.app/) and select **Behind the scenes** during **Stock check**. The first two tiles show the inventory and catalog calculations. Return to the manager screen and open **Supplier quotes** to add the quote decisions. **Compare plans**, **Review** and **Status** show how the manager’s choice becomes a set of commitments.

Select a tile or use **Previous** and **Next**. Expand **What went in** and **What came back** to inspect the values. Viewing a step never repeats a request or order.

The walkthrough uses **Saved examples**, the default in **Supplier quotes**. Rules decide which simulated supplier to ask. With [Live API](../README.md#api-and-mobile-views), the model chooses the inquiries. Python calculates the stock gap, checks offers and ranks plans in both modes.

Select any screenshot for the full-resolution PNG. Screens 05, 07, 08 and 20 also appear in the [manager walkthrough](../README.md).

[Stock and quotes](#stock-and-quotes) · [Supplier alternatives](#supplier-alternatives) · [Manager decisions](#manager-decisions) · [Confirmed orders](#confirmed-orders) · [Lost confirmation](#lost-confirmation) · [Supplier refusal](#supplier-refusal)

## Stock and quotes

Dallas needs 120 sandwiches for sales and five for its buffer by 8 AM. The [planner](../../../supplypilot/sourcing.py) starts with usable stock and guaranteed deliveries. Prices in the expanded records are in cents.

| 27 · Check Dallas stock | 28 · Build the initial plan |
| --- | --- |
| [![Dallas inventory position with demand 120, buffer 5 and usable stock 20](27-stock-gap.png)](27-stock-gap.png) | [![The initial plan scores 20 missed sales and five missing buffer units](28-initial-plan.png)](28-initial-plan.png) |
| Under `positions`, Dallas is `C001`. Its shortfall is **120 + 5 − 20 = 105**. | Plano can send 20 and Supplier A can deliver 60. The $126 plan projects 100 in Dallas, leaving 25 uncovered. |

| 29 · Ask Supplier B for 25 | 30 · Ask Supplier C for ten |
| --- | --- |
| [![Standard request for 25 and Supplier B’s partial offer of 15 by 7:45 AM](29-partial-quote.png)](29-partial-quote.png) | [![Rush request for ten and Supplier C’s full offer by 7:55 AM](30-rush-quote.png)](30-rush-quote.png) |
| Compare `quantity` with `capacity`. Supplier B offers 15 at \$2.50 each plus \$8 delivery. Dallas now projects **115**. | Supplier C’s standard delivery misses the cutoff. The rush quote covers the remaining ten for **\$27.50**, including the \$10 fee. |

Between those inquiries, [`dallas_gap`](../../../supplypilot/procurement.py) checks the shortage after the [supplier simulator](../../../supplypilot/supplier.py) returns Supplier B’s offer. Neither inquiry commits any money.

## Supplier alternatives

Change **Supplier scenario** in **Supplier quotes** before opening **Review**. Compare **Partial offer · Rush available** on the left with **Full offer from Supplier B** on the right.

| 07 · Supplier B offers 15 | 08 · Supplier B offers all 25 |
| --- | --- |
| [![The gap calculation returns ten uncovered units and takes the rush branch](../07-rush-decision-map.png)](../07-rush-decision-map.png) | [![The gap is zero and the agent stops supplier inquiries](../08-skip-rush.png)](../08-skip-rush.png) |
| `125 − 115 = 10`. The agent asks Supplier C for the remaining ten. | `125 − 125 = 0`. The agent skips Supplier C. The [full-supply plan](../09-full-supply.png) costs $196.50. |

| 31 · Supplier B cannot guarantee arrival | 32 · Supplier C has no rush slot |
| --- | --- |
| [![An unconfirmed quote from Supplier B has capacity 25 and a null arrival time](31-unconfirmed-arrival.png)](31-unconfirmed-arrival.png) | [![The rush inquiry returns declined with no offer](32-rush-unavailable.png)](32-rush-unavailable.png) |
| With **No delivery time from Supplier B**, `arrival` is missing. The planner excludes all 25 units. Supplier C’s ten bring Dallas to 110. | With **Partial offer · No rush slot**, Supplier B guarantees 15. Supplier C declines, leaving Dallas at 115 with five sales at risk. |

## Manager decisions

In **Compare plans**, return to the [three plans](../03-compare-plans.png) for **Partial offer · Rush available**. Open **Review** to save the selected plan and lock the quote source and scenario. The [workflow](../../../supplypilot/workflow.py) pauses before any transfer or purchase.

| 33 · Rank three plans | 05 · Pause for approval |
| --- | --- |
| [![Recommended option with an incremental cost of 2750 cents and 4100 cents remaining](33-rank-plans.png)](33-rank-plans.png) | [![LangGraph returns a pending review with a checkpoint for version one](../05-approval-checkpoint.png)](../05-approval-checkpoint.png) |
| The extra \$27.50 protects five sales and restores five buffer units. The recommended plan leaves \$41 of the budget. | `workflow.start` saves version 1 with $0 confirmed. The local app can reopen the review from its `?run=…` link. Refreshing the public demo starts over. |

| 34 · Approve the recommended plan | 35 · Authorize a buffer release |
| --- | --- |
| [![Version one approved after checking three quote deadlines, with consent false](34-approval.png)](34-approval.png) | [![Approval of the release option records explicit consent for five protected units](35-buffer-consent.png)](35-buffer-consent.png) |
| The manager approves all four actions for $199. Plano keeps its buffer, so `consent` is false. | The [release option](../15-consent-required.png) uses 25 from Plano. The manager checks the consent box for the five protected units. |

| 36 · Reject the plan | 37 · Block an expired quote |
| --- | --- |
| [![The manager declines version one and the workflow ends without actions](36-rejection.png)](36-rejection.png) | [![Supplier B’s deadline matches the approval time and the change record advances to version two](37-expired-quote.png)](37-expired-quote.png) |
| **Reject all** followed by **Confirm rejection** records `approve = false`. The run ends with the full $240 available. | Choose **Supplier B’s quote expires** under **Simulate on approval** in **Review**. At 7:30 PM the app blocks version 1. The [revised plan](../12-expired-quote.png) needs a fresh decision. |

## Confirmed orders

Follow the $199 approval from screen 34. [Execution](../../../supplypilot/execution.py) gives each action an ID that includes the run, plan version and action number. The suffix `v1:3` identifies the third action in version 1. Look for Plano (`C002`), Supplier A (`S001`), Supplier B (`S002`) and Supplier C (`S003`) in the records.

| 38 · Transfer from Plano | 39 · Purchase from Supplier B |
| --- | --- |
| [![Confirmed transfer of 20 from café C002 for 600 cents](38-plano-transfer.png)](38-plano-transfer.png) | [![Confirmed purchase of 15 from Supplier B for 4550 cents](39-purchase.png)](39-purchase.png) |
| Plano commits to sending 20 for $6. The record identifies this as a transfer. | After Supplier A confirms 60, Supplier B confirms 15 for $45.50. The transaction records the supplier, units and full cost. |

| 40 · Confirm Supplier C’s rush delivery | 41 · Reconcile all four commitments |
| --- | --- |
| [![The fourth action confirms ten from Supplier C for 2750 cents](40-rush-purchase.png)](40-rush-purchase.png) | [![Four transactions including Supplier A’s 60-unit purchase and 125 projected in Dallas](41-commitments.png)](41-commitments.png) |
| Supplier C confirms ten for $27.50. The transfer and three purchases now cover all 105 missing units. | Supplier A’s 60 units account for $120. Dallas projects **125 after delivery** and still has **20 on hand**. Only a receipt changes stock. |

## Lost confirmation

In **Review**, choose **Supplier B’s confirmation is lost** under **Simulate on approval** and approve the recommended plan. Screens 42 and 20 show where to check the transaction ID before and after the lookup. In your run, the full ID should match.

| 42 · Supplier B’s reply times out | 43 · Hold Supplier C’s order |
| --- | --- |
| [![The simulator returns TimeoutError and Supplier B’s transaction stays unknown](42-missing-reply.png)](42-missing-reply.png) | [![Supplier C is on hold with no submission, tool call or transaction ID](43-order-on-hold.png)](43-order-on-hold.png) |
| Plano and Supplier A account for \$126 confirmed. Supplier B’s \$45.50 remains unresolved. The transaction status is `unknown`. | The workflow pauses before submitting Supplier C’s order. The hold has no tool call or transaction ID. |

| 20 · Check the original order | 44 · Continue with Supplier C |
| --- | --- |
| [![The lookup returns confirmed for the original Supplier B transaction ending in v1:3](../20-lookup-history.png)](../20-lookup-history.png) | [![After the lookup, Supplier C is confirmed as transaction four in the same run](44-resume-after-lookup.png)](44-resume-after-lookup.png) |
| In **Status**, select **Check original order**. `check_transaction_status` finds the confirmation for Supplier B’s original order ending in `v1:3`. | Supplier C gets the next ID, ending in `v1:4`. The [recovered plan](../19-order-recovered.png) totals $199 with exactly one order from Supplier B. |

## Supplier refusal

In a separate run, choose **Supplier B declines the order** under **Simulate on approval**. After approval, select **Review remaining need** in **Status**. A definite refusal lets the manager replan immediately. [`review_remainder`](../../../supplypilot/execution.py) counts earlier commitments as incoming and deducts their cost from the budget.

| 45 · Record Supplier B’s refusal | 46 · Replan the remaining need |
| --- | --- |
| [![Supplier B’s transaction has status declined and the first two actions stay confirmed](45-order-declined.png)](45-order-declined.png) | [![Version two includes a single new action for ten units at 2750 cents](46-replan-remainder.png)](46-replan-remainder.png) |
| The transfer and Supplier A’s order still bring 80 units. Dallas projects 100 and has $114 left to spend. | The [replacement review](../22-replacement-review.png) contains just Supplier C’s ten rush units. The original approval covered a different plan. |

| 47 · Approve version 2 | 48 · Check the replacement |
| --- | --- |
| [![Version two approved for the additional 27.50 dollars with only Supplier C’s deadline](47-replacement-approval.png)](47-replacement-approval.png) | [![Supplier C’s replacement order is transaction one of version two with 110 projected in Dallas](48-replacement-status.png)](48-replacement-status.png) |
| The manager approves one additional purchase for $27.50. The map preserves both decisions. | Supplier C’s transaction ends in `v2:1`. Total spend is $153.50. Dallas projects 110 and still risks missing ten sales. |

| 49 · Ask Supplier C when no rush slot is available | 50 · Review an empty replacement plan |
| --- | --- |
| [![Supplier C declines a replacement inquiry for ten rush units](49-replacement-inquiry.png)](49-replacement-inquiry.png) | [![The pending replacement has an empty action list and zero additional cost](50-no-replacement.png)](50-no-replacement.png) |
| Repeat the refusal with **Partial offer · No rush slot**. Supplier C has no rush capacity and declines the replacement inquiry. | An empty `actions` list explains why the manager can [close without new orders](../24-no-replacement.png). The 80 confirmed incoming units remain in place. |

[Manager walkthrough](../README.md) · [Architecture diagrams](../../architecture.md) · [Run the app](../../../README.md#open-the-manager-screen) · [How the map reads saved steps](../../../supplypilot/ui/map_view.py) · [Decision map tests](../../../tests/test_decision_map.py)
