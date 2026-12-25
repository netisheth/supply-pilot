# SupplyPilot

**[Try SupplyPilot on Streamlit](https://supply-pilot.streamlit.app/)** · [Public demo setup and limits](PUBLIC-DEMO.md)

SupplyPilot helps a manager stock three cafés for one sales day. If a supplier offers only part of the order, should the manager pay for a rush delivery, risk losing sales, or release another café’s safety stock?

The [public walkthrough](PUBLIC-DEMO.md#try-it-in-a-minute) uses [streamlit_app.py](streamlit_app.py). For local use, run [app.py on the main branch](https://github.com/netisheth/supply-pilot/blob/main/app.py). Both start at **Stock check**. **Supplier quotes** defaults to **Saved examples** and is the only step where you can choose **Live API**. You can finish all five steps for free.

The demo uses seven synthetic CSVs, one procurement agent and local simulations. Nothing contacts real suppliers or changes physical stock. All notebooks run offline by default.

[Setup](#set-up-python) · [Manager screen](#open-the-manager-screen) · [Architecture](#architecture) · [Screenshots](docs/screenshots/README.md) · [Repository guide](#repository-guide) · [Notebooks](#explore-the-notebooks) · [CLI and tests](#run-a-comparison) · [Python walkthrough](#follow-the-dallas-decision-in-python)

[![SupplyPilot compares a $199 rush delivery with two $171.50 alternatives for Dallas](docs/screenshots/03-compare-plans.png)](docs/screenshots/README.md)

Explore the [manager walkthrough](docs/screenshots/README.md) and [Behind the scenes](docs/screenshots/behind-the-scenes/README.md). Trace why the agent asks Supplier C for ten sandwiches and how Python checks a missing confirmation without placing a second order.

## Set up Python

For local development, use the [main branch](https://github.com/netisheth/supply-pilot/tree/main). From the repository root, create a Python 3.12 environment and install the pinned dependencies. The following commands use macOS or Linux. If your Python 3.12 executable has a different name, substitute its path in the first command. Skip that command if you already have the project’s `.venv`.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip check
```

For the [notebooks](#explore-the-notebooks), also run `.venv/bin/python -m pip install -r requirements-notebook.txt`. The app, CLI, tests and default notebook runs work without an API key.

On Windows, create the environment with `py -3.12 -m venv .venv` and use `.\.venv\Scripts\python.exe` in place of `.venv/bin/python` throughout.

## Open the manager screen

```sh
.venv/bin/python -m streamlit run app.py
```

Open the local URL printed by Streamlit, usually [http://localhost:8501](http://localhost:8501). Press **Ctrl+C** in the terminal to stop the app.

The demo clock starts at 7:10 PM Dallas time on December 24, 2026. Follow the same five steps in the local app on `main` or in the public demo.

1. **Stock check** shows why Dallas needs 105 more sandwiches. Plano can spare 20 and Supplier A can supply 60, leaving 25 to source. No agent runs here.
2. **Supplier quotes** lets you choose a **Supplier scenario**. Keep **Saved examples** and **Partial offer · Rush available** selected. Supplier B offers 15 of the 25 and Supplier C can rush the last 10.
3. **Compare plans** shows how the $199 rush plan compares with two $171.50 alternatives. Select a card to see the trade-off.
4. **Review** lists every action, fee and arrival. Approve the whole plan or reject it. Releasing protected stock requires a separate checkbox.
5. **Status** shows what was confirmed and how much is committed. A receipt would be needed to change physical stock.

For a recovery example, review the $199 plan and set **Simulate on approval** to **Supplier B’s confirmation is lost**. After approval, select **Check original order**. Python looks up Supplier B’s transaction ID before continuing with Supplier C. You can also try a refusal or an expired quote. Each changed plan needs fresh approval.

Open [**Behind the scenes**](docs/screenshots/behind-the-scenes/README.md) during a simulation to inspect calculations, supplier requests, replies and decision history. LangGraph pauses when you open **Review**. The local app saves the comparison, decisions and simulated transactions in SQLite under `.supplypilot/`. Reopen the URL containing `?run=…` on the same installation to return to that review or status. The public demo uses temporary files and starts over on refresh.

<a id="choose-offline-or-live-api"></a>

### Choose saved examples or Live API locally

With **Saved examples**, Python uses local rules to choose eligible inquiries. No API key is needed. The [public demo](PUBLIC-DEMO.md#what-counts-as-a-run) displays the remaining live runs, up to five per session and ten shared per UTC day. Local runs use your own OpenRouter key and leave the public allowance untouched.

To enable **Live API** locally, create `.streamlit/secrets.toml` and put your key between the quotes. The [shared theme](.streamlit/config.toml) is separate. Git ignores the secrets file. Keep credentials out of the theme, notebooks and their outputs.

```toml
OPENROUTER_API_KEY = ""
```

In **Supplier quotes**, select **Live API**, pick a **Supplier scenario**, then click **Run with OpenRouter · 1 run**. Only that button starts a paid run in the app. It can send up to four model requests with synthetic café data and quote details. The model can preview a plan, request a quote or skip a question. Python checks the requests and calculates the options. Suppliers, approvals and orders remain simulated.

If the local client cannot start, **Supplier quotes** stays open. Check the key or select **Use saved quotes**. If the model skips an inquiry or a request fails during planning, the comparison uses only the terms available so far.

Before review, switch back to **Saved examples** to compare the same case using local rules. Returning to completed live quotes in the same simulation reuses the result. Opening **Review** locks the scenario and quote source. Reopening a saved review, checking a lost order and planning a replacement after a refusal all run locally. **New simulation** returns to **Stock check** with saved examples as the default.

## Architecture

One procurement agent can request simulated quotes and compare sourcing plans. Python validates each request and ranks the options. LangGraph pauses for the manager to approve a specific plan before Python records any simulated commitments.

<a href="docs/architecture.png"><img src="docs/architecture.png" width="740" alt="Python checks stock. In Supplier quotes the agent uses two read-only tools, with OpenRouter available on request. Manager approval gates simulated execution. Three SQLite files store checkpoints, café records and replies."></a>

[Explore the components and editable diagrams](docs/architecture.md) · [Trace a lost confirmation](docs/architecture.md#when-a-confirmation-goes-missing)

## Repository guide

**If Supplier B offers 15 of the 25 missing sandwiches, why ask Supplier C for 10?** Follow `run_procurement` in [procurement.py](supplypilot/procurement.py) from the first comparison through the supplier replies. The [Python walkthrough](#follow-the-dallas-decision-in-python) prints the three choices the manager sees.

Run [app.py](https://github.com/netisheth/supply-pilot/blob/main/app.py), [compare.py](compare.py) or [sandwiches.py](sandwiches.py) from the project root. The scripts, notebooks and tests import the same [supplypilot](supplypilot/) package. For example, `from supplypilot.records import load_scenarios` loads the CSV reader.

| Folder | What lives here |
| --- | --- |
| [supplypilot/](supplypilot/) | Data validation, planning, supplier inquiries, manager approval, execution and reports |
| [supplypilot/ui/](supplypilot/ui/) | Streamlit views, the decision map and [stylesheets](supplypilot/ui/styles/) |
| [supplypilot/examples/](supplypilot/examples/) | The hand calculation and the recorded model exchange |
| [data/](data/) | Seven synthetic CSVs shared by the planner and notebooks |
| [notebooks/](notebooks/) | Six independent exercises, starting with stock and ending with recovery |
| [tests/](tests/) | Offline checks for the Python modules and the manager screen |
| [docs/](docs/) | [Architecture](docs/architecture.md), [screenshot walkthrough](docs/screenshots/README.md) and [procurement rules](docs/procurement-design.md) |

The hidden `.supplypilot/` folder stores local simulation databases. The Python source lives in `supplypilot/` without the leading dot.

In VS Code, collapse the `# region` sections to focus on one part of a longer file. For example, open **LangGraph pause and resume** in [workflow.py](supplypilot/workflow.py) to see how `interrupt()` waits for the manager.

### Where to change a rule

| Question | Code to follow | Tests |
| --- | --- | --- |
| Which rows belong together? | [records.py](supplypilot/records.py) · `load_scenarios` validates the CSVs and groups them by product ID. | [IDs and links](tests/test_ids.py) |
| Which plan best covers demand? | [sourcing.py](supplypilot/sourcing.py) · `optimize_sourcing_plans` ranks feasible plans. `manager_options` compares the choices. | [Ranking](tests/test_sourcing.py), [options](tests/test_options.py) |
| What can a supplier promise? | [supplier.py](supplypilot/supplier.py) · `request_supplier_quote` simulates the reply. `apply_quote` checks it. | [Quotes](tests/test_quotes.py) |
| Should we ask another supplier? | [procurement.py](supplypilot/procurement.py) · `run_procurement` handles up to two rounds and stops for review. | [Inquiry rounds](tests/test_procurement_rounds.py) |
| How does a live run use the model? | [live.py](supplypilot/live.py) connects OpenRouter to the same planner and caps model requests per run. | [Local mode selection and replay](https://github.com/netisheth/supply-pilot/blob/main/tests/test_app_modes.py) |
| How does the public demo limit spending? | [public_policy.py](supplypilot/public_policy.py) checks session and daily limits, reserves a run and checks the key budget before each model request. | [Quota and budget checks](tests/test_public_policy.py) |
| What did the manager approve? | [workflow.py](supplypilot/workflow.py) · `start` saves the selection and pauses. `resume` checks the version and decision. | [Pause and resume](tests/test_workflow.py), [choices](tests/test_manager_choices.py) |
| Did the order go through? | [execution.py](supplypilot/execution.py) · `execute_approved_plan` submits simulated actions. `check_transaction_status` looks up the original ID. | [Execution and recovery](tests/test_execution.py) |

### Manager screen and decision map

| Screen | Code to follow | Tests |
| --- | --- | --- |
| Five steps from stock to status | [app.py on main](https://github.com/netisheth/supply-pilot/blob/main/app.py) handles navigation. [streamlit_app.py](streamlit_app.py) selects the public safeguards. [views.py](supplypilot/ui/views.py) draws the cards and tables using [app.css](supplypilot/ui/styles/app.css) and the [Streamlit theme](.streamlit/config.toml). | [Local manager screen](https://github.com/netisheth/supply-pilot/blob/main/tests/test_app.py), [public walkthrough](tests/test_public_app.py) |
| Behind the scenes | [map_view.py](supplypilot/ui/map_view.py) connects each tile to its inputs and results. [decision_map.css](supplypilot/ui/styles/decision_map.css) styles the dialog. | [Decision map](tests/test_decision_map.py) |
| How the map gets its history | [planning_steps.py](supplypilot/ui/planning_steps.py) reads the original projections and quotes. [decision_steps.py](supplypilot/ui/decision_steps.py) adds reviews, transactions and lookups in order. | [Saved history](tests/test_trace_history.py) |

### Standalone examples

- Run [sandwiches.py](sandwiches.py) to print the [independent hand calculation](supplypilot/examples/sandwiches.py). The [sandwich tests](tests/test_sandwiches.py) check the quantities and costs.
- Run [compare.py](compare.py) for [read-only comparisons](#run-a-comparison). The [reporting module](supplypilot/compare.py) formats prices and replays Supplier B’s example reply for notebook 02.
- [tool_example.py](supplypilot/examples/tool_example.py) replays a recorded exchange for notebook 03. The shorter `run_agent` exercise in [procurement.py](supplypilot/procurement.py) lets the agent choose one inquiry. See the [tool tests](tests/test_supplier.py) and [inquiry tests](tests/test_procurement.py).

## Explore the notebooks

Install the [notebook dependencies](#set-up-python), open the project folder in VS Code with the Jupyter extension and choose the Python 3.12 **.venv** kernel. Each notebook runs independently. Use **Run All** or step through with **Shift + Enter** to make a prediction before seeing the result. Restart from the top to try a different manager decision.

| Notebook | What to look for |
| --- | --- |
| [01 · Which stock can we promise?](notebooks/01_data_exploration.ipynb) | Match lots to cafés and products, then trace 27 muffins to 22 usable units. |
| [02 · Is the transfer worth $6?](notebooks/02_business_logic.ipynb) | Compare buying alone with moving stock from Plano. Test the rules on four other products. |
| [03 · Who actually runs a tool?](notebooks/03_llm_and_tools.ipynb) | Inspect the LangChain messages. Follow a recorded model request through validation and a simulated supplier reply. |
| [04 · When should we ask a second supplier?](notebooks/04_procurement_agent.ipynb) | See Supplier B offer only 15, ask Supplier C for rush service and compare three choices. |
| [05 · What did the manager approve?](notebooks/05_workflow_and_memory.ipynb) | Reopen a LangGraph pause, check the exact choice, advance the clock and test consent. |
| [06 · Did Supplier B get the order?](notebooks/06_execution_and_recovery.ipynb) | Recover a lost reply by ID. Replan the remaining need after a refusal or an expired quote. |

Notebook 04 includes the app’s **Partial offer · Rush available** scenario. Notebook 06 starts with a full quote from Supplier B, so the approved plan has one transfer and two purchases. To follow the four-action version, use the [app recovery walkthrough](docs/screenshots/behind-the-scenes/README.md#lost-confirmation).

## Run a comparison

After [setup](#set-up-python), run these from the project root. The first three commands print read-only comparisons. The last command runs the offline tests, including the Streamlit scenarios.

```sh
.venv/bin/python compare.py sandwiches
.venv/bin/python compare.py sandwiches --confirm-b
.venv/bin/python compare.py all
.venv/bin/python -m pytest -q
```

The CLI starts at 3 PM Dallas time on December 24, 2026. Deliveries must arrive by 8 AM on December 25. Each product has a separate example budget. Running `all` prints five independent comparisons.

**Why do the totals differ?** The CLI uses catalog terms and can replay Supplier B’s full offer. The default saved example uses a partial offer and a rush delivery. All three examples start with 20 sandwiches in Dallas and include 20 from Plano and 60 from Supplier A.

| Dallas example | Additional supply | Proposed spend | Dallas after receipt |
| --- | --- | ---: | ---: |
| `compare.py sandwiches` | Supplier B has yet to confirm the fee and arrival | $126.00 | 100 |
| `compare.py sandwiches --confirm-b` or **Full offer from Supplier B** in the app | Supplier B supplies 25 | $196.50 | 125 |
| **Partial offer · Rush available** (default) | Supplier B supplies 15 and Supplier C rushes ten | $199.00 | 125 |

You can use product IDs or the names shown below. For example, `compare.py P001 --confirm-b` and `compare.py sandwiches --confirm-b` give the same report. The flag changes only Supplier B’s sandwich offer in memory, confirming a 7:45 AM arrival and an $8 fee.

| Example | What to look for |
| --- | --- |
| `croissants` | Dallas gets 30 of 60 and Plano gets 15 of 30. Each can cover half its forecast. |
| `muffins` | Spending $13 instead of $10 avoids 12 muffins expiring at close. |
| `bottled_juice` | Moving 12 bottles from two Dallas lots costs one $7.50 transfer fee. |
| `fruit_cups` | Six from Allen and six from Supplier D cover Plano’s gap. Four reserved cups stay in Allen. |

## How to read the results

1. **Check feasibility.** Exclude expired and reserved stock, unapproved suppliers, incomplete or expired quotes and late arrivals. Respect minimums, capacities and the combined budget. The normal plan transfers only stock above the donor’s demand and buffer.
2. **Cover sales.** The planner first minimizes missed sales. For equal totals it favors proportional coverage, including stock already held at each café. It then fills missing safety stock. Any exception to the donor’s buffer appears as a separate choice and requires explicit consent.
3. **Reduce waste.** Use earlier-expiring lots first. Stock dated for the service day remains usable through that day. Unsold units that expire at close count as waste. Longer-lived leftovers carry forward.
4. **Compare spend.** Count each direct delivery or transfer fee once. The report keeps the best quantity combination for each set of sources, including doing nothing. Projected stock assumes receipt of all proposed movements. On-hand quantities stay unchanged.

## Explore the seven inputs

Open [notebook 01](notebooks/01_data_exploration.ipynb) in VS Code, select the project’s `.venv` kernel and run from the top. To replay the final reservation exercise, set `reveal_comparison` to `False` and make a prediction before revealing the comparison.

[Notebook 02](notebooks/02_business_logic.ipynb) explores the $6 Plano transfer. Compare the offers before and after Supplier B’s simulated reply, then change `trial_budget_cents` to see which plan fits. The notebook runs independently, uses only local data and leaves the original budget unchanged.

In the [data folder](data/), each product, café and supplier has a stable ID. Change the display name in its own file to rename it. All related rows keep their IDs. For example, lot `M02` links to `P003` (Muffins) and `C001` (Dallas). Its lot ID stays `M02`.

| File | Contents |
| --- | --- |
| [products.csv](data/products.csv) | Product IDs P001–P005, display names and budgets |
| [cafes.csv](data/cafes.csv) | C001 Dallas, C002 Plano and C003 Allen |
| [suppliers.csv](data/suppliers.csv) | Supplier IDs S001–S004, display names A–D and approvals |
| [demand.csv](data/demand.csv) | Forecasts and buffers by `product_id` and `cafe_id` |
| [inventory.csv](data/inventory.csv) | Physical lots, reservations and use-by dates by product and café ID |
| [routes.csv](data/routes.csv) | Transfers from `source_cafe_id` to `destination_cafe_id`, capacity, fee and arrival |
| [offers.csv](data/offers.csv) | Price, delivery terms, expiry and validity by `product_id`, `supplier_id` and `destination_cafe_id` |

Prices, fees and budgets are integer cents. An empty price, capacity, fee or arrival needs confirmation. A zero fee means free delivery. The loader checks for missing and duplicate IDs and unknown references before planning.

```python
from supplypilot.records import load_scenarios
from supplypilot.sourcing import get_inventory_position

muffins = load_scenarios()["P003"]
print(muffins.product_name, muffins.cafe_names["C001"])
print(get_inventory_position(muffins)["C001"].usable)
```

## Follow the Dallas decision in Python

Run this from the project root or in a notebook after the imports above. A lower price can leave more sales at risk. Compare the two $171.50 choices by the buffer they retain in Plano.

```python
from supplypilot.records import load_scenarios
from supplypilot.supplier import Availability
from supplypilot.procurement import run_procurement
from supplypilot.compare import money

sandwiches = load_scenarios()["P001"]
result = run_procurement(sandwiches, availability=Availability(b_capacity=15))

for quote in result.history:
    print(quote.request.supplier_id, quote.status, quote.request.service_level)
for choice in result.options:
    score = choice.plan.score
    print(choice.key, money(score.spend_cents), score.missed_sales, choice.buffers["C002"])
```

| Choice | Cost | Dallas after receipt | Sales at risk | Plano buffer |
| --- | ---: | ---: | ---: | ---: |
| Add Supplier C’s rush delivery (recommended) | $199.00 | 125 | 0 | 5 |
| Stop after Supplier B | $171.50 | 115 | 5 | 5 |
| Use Plano’s buffer (consent required) | $171.50 | 120 | 0 | 0 |

The planner ranks availability before waste and cost. The [supplier policies and approval rules](docs/procurement-design.md) explain the trade-offs and assumptions.

### From a proposal to a manager decision

The full agent can request a quote or preview a plan. Its two tools are `request_supplier_quote` and `optimize_sourcing_plans`. With **Saved examples**, local rules select eligible requests. With **Live API**, the model can choose which questions to ask or skip. Python calculates the final comparison.

The manager selects a key from `result.options`. Pass that key and `result.scenario` to `start`. The caller supplies current facts when resuming and executing. Use `scenario.at(now)` to advance the simulated clock, or pass a function returning fresh facts between actions. After a definite refusal, `review_remainder` preserves confirmed commitments and pauses on a revised plan. Use that review’s scenario for the next decision.

### Why SQLite?

The manager can leave while a plan is pending. An order might also succeed even when the reply is lost. The run ID finds the pause, the version identifies the decision and the transaction ID finds the original order.

The notebooks use temporary local files. The same files can be reopened from another Python process while the temporary folder exists. Restarting the whole exercise creates a new folder. There is no database server to install.

| Local file | What it remembers |
| --- | --- |
| `agent_checkpoints.db` | Where LangGraph paused |
| `cafe_operations.db` | Plan versions, manager choices, consent and transaction status |
| `supplier_state.db` | Simulated supplier responses, so the café can check a lost reply |

### Optional live decisions

In notebooks 03 and 04, leave `request_live = False` to run without credentials. Both exercises share the app’s [local key setup](#choose-saved-examples-or-live-api-locally) and [OpenRouter client](supplypilot/live.py). Turning the notebook switch on and typing `LIVE` can spend credits. Notebook 03 uses two model requests. Notebook 04 uses up to four, with at most one planning preview and one quote decision per round. Suppliers and orders stay simulated. Reset the switch and clear outputs before sharing a notebook.
