# SupplyPilot screenshot walkthrough

Dallas expects to sell 120 sandwiches, wants five in reserve and has 20 on hand. The manager needs **105 more by 8 AM** with a $240 budget. Follow the first six screens for a complete run, then explore how different supplier replies and manager decisions affect the outcome.

Select any image to open the full-resolution PNG. Some captures show the earlier header. In the current app, open **Supplier quotes** to choose **Saved examples** or **Live API**. All data and transactions are simulated. The Live API screen stops before sending a request.

[Manager workflow](#manager-workflow) · [Behind the scenes](behind-the-scenes/README.md) · [Supplier scenarios](#supplier-scenarios) · [Two plans at the same price](#two-plans-at-the-same-price) · [Rejection and recovery](#rejection-and-recovery) · [Replacement orders](#replacement-orders) · [API and mobile views](#api-and-mobile-views)

## Manager workflow

| 01 · Stock check | 02 · Supplier quotes |
| --- | --- |
| [![Inventory, demand and buffer at all three cafés](01-stock-check.png)](01-stock-check.png) | [![The initial plan and two simulated supplier replies](02-supplier-quotes.png)](02-supplier-quotes.png) |
| Plano can send 20 while keeping its reserve. Allen has no surplus. | A offers 60. B can supply 15 of the remaining 25, so the agent asks C for 10. |

| 03 · Compare plans | 04 · Review the selected plan |
| --- | --- |
| [![Three plan cards showing cost, sales at risk and remaining buffers](03-compare-plans.png)](03-compare-plans.png) | [![Transfer and three purchases with fees, delivery times and quote deadlines](04-review-plan.png)](04-review-plan.png) |
| An extra $27.50 buys C’s rush delivery and protects both cafés’ reserves. | The manager reviews one transfer and three purchases together. The total is \$199, leaving \$41. |

| 05 · Pause for approval | 06 · Confirmed commitments |
| --- | --- |
| [![Decision map with the pending LangGraph checkpoint and zero confirmed spend](05-approval-checkpoint.png)](05-approval-checkpoint.png) | [![Four confirmed transactions and 125 sandwiches projected in Dallas](06-confirmed.png)](06-confirmed.png) |
| **Behind the scenes** shows the saved version waiting for the manager. No money has been committed. | The four actions are confirmed. Dallas projects 125 after delivery and still has 20 on the shelf. |

## Behind the scenes

[Open the decision map walkthrough, screens 27–50](behind-the-scenes/README.md). Select a tile in the app to inspect its inputs and results. These screenshots expand the fields that explain each decision.

| Why ask C for ten? | What if B’s reply goes missing? |
| --- | --- |
| [![B offers 15 of the 25 requested sandwiches](behind-the-scenes/29-partial-quote.png)](behind-the-scenes/29-partial-quote.png) | [![The saved transaction for B shows a timeout and an unknown status](behind-the-scenes/42-missing-reply.png)](behind-the-scenes/42-missing-reply.png) |
| [Follow the quotes and calculations](behind-the-scenes/README.md#stock-and-quotes) | [Trace the original order through recovery](behind-the-scenes/README.md#lost-confirmation) |

## Supplier scenarios

Change **Supplier scenario** under **Supplier quotes** to try a different case. Open **Behind the scenes** to inspect a decision and its inputs.

| 07 · B offers 15 | 08 · B offers all 25 |
| --- | --- |
| [![Decision map showing a gap of ten and the branch that requests rush service](07-rush-decision-map.png)](07-rush-decision-map.png) | [![Decision map showing zero uncovered units and the skipped rush inquiry](08-skip-rush.png)](08-skip-rush.png) |
| Dallas projects 115 against a target of 125. The highlighted branch leads to C. | B closes the gap. The agent stops before requesting a rush quote. |

| 09 · Full supply from B | 10 · No rush slot |
| --- | --- |
| [![Full B offer with and without the Plano transfer](09-full-supply.png)](09-full-supply.png) | [![Three remaining options when C has no rush slot](10-no-rush-slot.png)](10-no-rush-slot.png) |
| With B’s full offer, adding the $6 transfer covers 15 more sales and restores five buffer units. | With B limited to 15 and C unavailable, the recommendation leaves five sales at risk. |

| 11 · Arrival unconfirmed | 12 · Quote expired |
| --- | --- |
| [![B cannot guarantee arrival and C offers ten rush units](11-no-guaranteed-arrival.png)](11-no-guaranteed-arrival.png) | [![Version two excludes B after the quote deadline](12-expired-quote.png)](12-expired-quote.png) |
| B cannot promise an arrival. C’s rush offer brings the projection to 110. | B’s quote expires at 7:30 PM. The original approval attempt sends no orders. The revised plan needs a new decision. |

## Two plans at the same price

Both choices cost **$171.50**. The difference is who carries the risk.

| 13 · Stop after B | 14 · Keep Plano’s buffer |
| --- | --- |
| [![Lower-cost card selected with five Dallas sales at risk](13-lower-cost.png)](13-lower-cost.png) | [![Confirmed transfer of 20 and purchases from A and B](14-lower-cost-status.png)](14-lower-cost-status.png) |
| The manager skips rush delivery and keeps five protected units in Plano. | Dallas projects 115, five below forecast and ten below the target including its buffer. |

| 15 · Require explicit consent | 16 · Release five protected units |
| --- | --- |
| [![Unchecked consent box and disabled approval button for a transfer of 25](15-consent-required.png)](15-consent-required.png) | [![Confirmed transfer of 25 with all forecast sales covered](16-buffer-released.png)](16-buffer-released.png) |
| The transfer increases from 20 to 25. Approval stays disabled until the manager authorizes the release. | Dallas projects 120 and Plano keeps 30. Both cafés cover forecast sales with no buffer left. |

## Rejection and recovery

| 17 · Manager rejects all plans | 18 · B’s confirmation is missing |
| --- | --- |
| [![Closed run with zero committed and the full budget remaining](17-rejected.png)](17-rejected.png) | [![B marked unknown and C on hold while the original order is checked](18-confirmation-missing.png)](18-confirmation-missing.png) |
| The run closes with no orders or transfers. The full $240 remains. | Plano and A are confirmed. B’s $45.50 is unresolved, so C stays on hold. |

| 19 · Original order found | 20 · Inspect the lookup |
| --- | --- |
| [![Recovered B order followed by a confirmed C delivery](19-order-recovered.png)](19-order-recovered.png) | [![Decision history showing the timeout, original transaction lookup and continuation](20-lookup-history.png)](20-lookup-history.png) |
| **Check original order** confirms B under the same ID shown in screen 18. C can now proceed. | The map preserves the lost reply and shows the successful lookup. There is only one B order. |

## Replacement orders

| 21 · B declines the order | 22 · Review only the remaining need |
| --- | --- |
| [![Declined B order with the earlier transfer and purchase preserved](21-supplier-declined.png)](21-supplier-declined.png) | [![Version two asks for approval of one extra rush purchase](22-replacement-review.png)](22-replacement-review.png) |
| The manager has \$126 committed to Plano and A. B’s refusal leaves \$114 available. | The replacement adds just C’s ten units for $27.50. The first two commitments stay in place. |

| 23 · Replacement approved | 24 · No eligible replacement |
| --- | --- |
| [![Original and replacement transactions with 110 projected sandwiches](23-replacement-confirmed.png)](23-replacement-confirmed.png) | [![Empty replacement review with the option to close without new orders](24-no-replacement.png)](24-no-replacement.png) |
| Total spend reaches $153.50. Dallas projects 110, leaving ten sales at risk. | In a separate run, C has no rush slot. The manager can close the review and keep the 80 confirmed incoming units. |

## API and mobile views

### 25 · Live API setup

Selecting **Live API** under **Supplier quotes** shows the model, simulated supplier case and limit of four paid requests. Only **Run with OpenRouter** starts a paid run.

[![OpenRouter opt-in screen before the manager starts a paid run](25-live-api-setup.png)](25-live-api-setup.png)

### 26 · Mobile comparison

The same three options as screen 03 stack vertically at a 430-pixel browser width.

<a href="26-mobile-comparison.png"><img src="26-mobile-comparison.png" width="320" alt="Narrow layout showing all three plan cards, the explanation and review button"></a>

[Continue to Behind the scenes](behind-the-scenes/README.md) · [Run SupplyPilot locally](../../README.md#open-the-manager-screen) · [Read the procurement rules](../procurement-design.md)
