# SupplyPilot screenshot walkthrough

Dallas expects to sell 120 sandwiches, wants five in reserve and has 20 on hand. The manager needs **105 more by 8 AM** with a \$240 budget. Should Dallas pay an extra \$27.50 for a rush delivery?

[Open SupplyPilot](https://supply-pilot.streamlit.app/) and follow **Stock check → Supplier quotes → Compare plans → Review → Status**. Leave **Saved examples** selected in **Supplier quotes** to complete all five steps for free. This is the only step that offers **Live API**. All cafés, suppliers and orders are simulated.

These screenshots show the [local app on main](https://github.com/netisheth/supply-pilot/blob/main/README.md#open-the-manager-screen). The public demo follows the same steps with [shared live limits](../../PUBLIC-DEMO.md#what-counts-as-a-run) and temporary reviews. Select any image to open the full-resolution PNG. Screens 01–06 follow one decision, including a look inside **Review** on screen 05.

[Manager workflow](#manager-workflow) · [Behind the scenes](behind-the-scenes/README.md) · [Supplier scenarios](#supplier-scenarios) · [Two plans at the same price](#two-plans-at-the-same-price) · [Rejection and recovery](#rejection-and-recovery) · [Replacement orders](#replacement-orders) · [API and mobile views](#api-and-mobile-views)

## Manager workflow

| 01 · Stock check | 02 · Supplier quotes |
| --- | --- |
| [![Inventory, demand and buffer at all three cafés](01-stock-check.png)](01-stock-check.png) | [![The initial plan and two simulated supplier replies](02-supplier-quotes.png)](02-supplier-quotes.png) |
| Plano can spare 20 and Supplier A can deliver 60. That leaves **105 − 20 − 60 = 25** to source. No quotes have been requested yet. | Keep **Partial offer · Rush available**. Supplier B offers 15 of the 25 requested. The rule-based agent asks Supplier C for the last ten. |

| 03 · Compare plans | 04 · Review the selected plan |
| --- | --- |
| [![Three plan cards showing cost, sales at risk and remaining buffers](03-compare-plans.png)](03-compare-plans.png) | [![Transfer and three purchases with fees, delivery times and quote deadlines](04-review-plan.png)](04-review-plan.png) |
| The recommended plan pays an extra $27.50 for Supplier C’s rush delivery. It protects five sales and restores Dallas’s five reserve units. | Review the transfer and three purchases together. The total is \$199, leaving \$41. Opening **Review** locks the quote source and scenario. |

| 05 · Approval checkpoint | 06 · Status |
| --- | --- |
| [![Decision map with the pending LangGraph checkpoint and zero confirmed spend](05-approval-checkpoint.png)](05-approval-checkpoint.png) | [![Four confirmed transactions and 125 sandwiches projected in Dallas](06-confirmed.png)](06-confirmed.png) |
| Open **Behind the scenes** to see the plan waiting for approval. No money has been committed. | Return to **Review**, leave **All confirmations arrive** selected and approve the plan. Four confirmations bring the projection to 125. Dallas still has 20 on hand until delivery. |

## Behind the scenes

[Open the decision map walkthrough, screens 27–50](behind-the-scenes/README.md). Select a tile in the app to inspect its inputs and results. Expand the fields to see how each decision was made.

| Why ask Supplier C for ten? | What if Supplier B’s reply goes missing? |
| --- | --- |
| [![Supplier B offers 15 of the 25 requested sandwiches](behind-the-scenes/29-partial-quote.png)](behind-the-scenes/29-partial-quote.png) | [![The saved transaction for Supplier B shows a timeout and an unknown status](behind-the-scenes/42-missing-reply.png)](behind-the-scenes/42-missing-reply.png) |
| [Follow the quotes and calculations](behind-the-scenes/README.md#stock-and-quotes) | [Trace the original order through recovery](behind-the-scenes/README.md#lost-confirmation) |

## Supplier scenarios

In **Supplier quotes**, use **Supplier scenario** to change the simulated replies before opening **Review**. See the decision in **Behind the scenes** on screens 07–08 and the results in **Compare plans** on screens 09–12.

| 07 · Supplier B offers 15 | 08 · Supplier B offers all 25 |
| --- | --- |
| [![Decision map showing a gap of ten and the branch that requests rush service](07-rush-decision-map.png)](07-rush-decision-map.png) | [![Decision map showing zero uncovered units and the skipped rush inquiry](08-skip-rush.png)](08-skip-rush.png) |
| With **Partial offer · Rush available**, Dallas projects 115 against a target of 125. The agent asks Supplier C for ten. | With **Full offer from Supplier B**, Dallas reaches 125. The agent skips the rush inquiry. |

| 09 · Full supply from Supplier B | 10 · No rush slot |
| --- | --- |
| [![Full Supplier B offer with and without the Plano transfer](09-full-supply.png)](09-full-supply.png) | [![Three remaining options when Supplier C has no rush slot](10-no-rush-slot.png)](10-no-rush-slot.png) |
| With Supplier B’s full offer, adding the $6 transfer covers 15 more sales and restores five buffer units. | With **Partial offer · No rush slot**, Supplier B offers 15 and Supplier C is unavailable. Five sales remain at risk. |

| 11 · Arrival unconfirmed | 12 · Quote expired |
| --- | --- |
| [![Supplier B cannot guarantee arrival and Supplier C offers ten rush units](11-no-guaranteed-arrival.png)](11-no-guaranteed-arrival.png) | [![Version two excludes Supplier B after the quote deadline](12-expired-quote.png)](12-expired-quote.png) |
| Choose **No delivery time from Supplier B**. The planner excludes the unconfirmed offer. Supplier C’s ten rush units bring the projection to 110. | In the default scenario, choose **Supplier B’s quote expires** under **Simulate on approval** in **Review**. Approval at 7:30 PM sends no orders. The revised plan needs a new decision. |

## Two plans at the same price

With **Partial offer · Rush available**, the two alternatives to the recommended plan cost **$171.50** each. In **Compare plans**, choose **Lower cost** to protect Plano’s reserve or **Needs consent** to cover all 120 Dallas sales.

| 13 · Stop after Supplier B | 14 · Keep Plano’s buffer |
| --- | --- |
| [![Lower-cost card selected with five Dallas sales at risk](13-lower-cost.png)](13-lower-cost.png) | [![Confirmed transfer of 20 and purchases from Supplier A and Supplier B](14-lower-cost-status.png)](14-lower-cost-status.png) |
| The manager skips rush delivery and keeps five protected units in Plano. | Dallas projects 115, five below forecast and ten below the target including its buffer. |

| 15 · Require explicit consent | 16 · Release five protected units |
| --- | --- |
| [![Unchecked consent box and disabled approval button for a transfer of 25](15-consent-required.png)](15-consent-required.png) | [![Confirmed transfer of 25 with all forecast sales covered](16-buffer-released.png)](16-buffer-released.png) |
| The transfer increases from 20 to 25. Approval stays disabled until the manager authorizes the release. | Dallas projects 120 and Plano keeps 30. Both cafés cover forecast sales with no buffer left. |

## Rejection and recovery

| 17 · Manager rejects all plans | 18 · Supplier B’s confirmation is missing |
| --- | --- |
| [![Closed run with zero committed and the full budget remaining](17-rejected.png)](17-rejected.png) | [![Supplier B marked unknown and Supplier C on hold while the original order is checked](18-confirmation-missing.png)](18-confirmation-missing.png) |
| Choose **Reject all** in **Compare plans**, then **Confirm rejection**. The run closes with the full $240 available. | In a new run, set **Simulate on approval** to **Supplier B’s confirmation is lost** in **Review**. Plano and Supplier A confirm, but Supplier B’s $45.50 remains unresolved. Supplier C waits. |

| 19 · Original order found | 20 · Inspect the lookup |
| --- | --- |
| [![Recovered Supplier B order followed by a confirmed Supplier C delivery](19-order-recovered.png)](19-order-recovered.png) | [![Decision history showing the timeout, original transaction lookup and continuation](20-lookup-history.png)](20-lookup-history.png) |
| In **Status**, select **Check original order**. The app confirms Supplier B’s original transaction and continues with Supplier C. | Open **Behind the scenes** to see the timeout and the successful lookup. Supplier B receives only one order. |

## Replacement orders

Start a new simulation with **Partial offer · Rush available**. In **Review**, select **Supplier B declines the order** under **Simulate on approval** and approve the recommended plan.

| 21 · Supplier B declines the order | 22 · Review only the remaining need |
| --- | --- |
| [![Declined Supplier B order with the earlier transfer and purchase preserved](21-supplier-declined.png)](21-supplier-declined.png) | [![Version two asks for approval of one extra rush purchase](22-replacement-review.png)](22-replacement-review.png) |
| The manager has \$126 committed to Plano and Supplier A. Supplier B’s refusal leaves \$114 available. | In **Status**, select **Review remaining need**. Only Supplier C’s ten rush units need a new approval for $27.50. The first two commitments stay in place. |

| 23 · Replacement approved | 24 · No eligible replacement |
| --- | --- |
| [![Original and replacement transactions with 110 projected sandwiches](23-replacement-confirmed.png)](23-replacement-confirmed.png) | [![Empty replacement review with the option to close without new orders](24-no-replacement.png)](24-no-replacement.png) |
| Total spend reaches $153.50. Dallas projects 110, leaving ten sales at risk. | Repeat the refusal with **Partial offer · No rush slot**. Select **Close without new orders** to keep the 80 confirmed incoming units. |

## API and mobile views

### 25 · Live API setup

Open **Supplier quotes** and select **Live API** to preview what the agent can ask. On a live run the model chooses which simulated suppliers to contact. Python checks the offers and ranks the plans. Only **Run with OpenRouter · 1 run** starts a paid run, with up to four model requests. Select **Use saved quotes** to continue for free.

[![Local Live API screen showing that a run uses the manager’s OpenRouter key](25-live-api-setup.png)](25-live-api-setup.png)

The [public demo](../../PUBLIC-DEMO.md#what-counts-as-a-run) shows the remaining session and shared runs. Each session can use up to five runs from a pool of up to ten per UTC day. The shared count resets at 00:00 UTC. When either count reaches zero, you can finish the last live plan. The next simulation uses saved examples. Local runs use your own OpenRouter key and leave the public allowance untouched.

### 26 · Mobile comparison

The three options from screen 03 stack vertically on narrow screens.

<a href="26-mobile-comparison.png"><img src="26-mobile-comparison.png" width="320" alt="Narrow layout showing all three plan cards, the explanation and review button"></a>

[Continue to Behind the scenes](behind-the-scenes/README.md) · [Run SupplyPilot locally](../../README.md#open-the-manager-screen) · [Read the procurement rules](../procurement-design.md)
