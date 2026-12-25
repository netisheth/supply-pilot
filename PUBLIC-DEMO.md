# SupplyPilot on Streamlit

[Open SupplyPilot](https://supply-pilot.streamlit.app/) to decide whether Dallas should pay an extra $27.50 for a rush delivery. You can complete all five steps for free with **Saved examples**.

## Try it in a minute

1. **Stock check** shows why Dallas needs 105 more sandwiches. Plano can spare 20 and Supplier A can deliver 60, leaving 25 to source.
2. Open **Supplier quotes**. Keep **Saved examples** selected and choose **Partial offer · Rush available** under **Supplier scenario**. Supplier B offers 15 of the 25 requested. Supplier C can rush the last 10.
3. In **Compare plans**, compare the $199 rush plan with both $171.50 alternatives. Open **Behind the scenes** to see the requests, replies and calculations.
4. Open **Review** for the $199 plan. Set **Simulate on approval** to **Supplier B’s confirmation is lost** and approve the simulation.
5. In **Status**, click **Check original order**. Look for one order from Supplier B and a single rush order from Supplier C. Physical stock stays at 20 until receipt.

## Choose how to request quotes

Only **Supplier quotes** offers a choice between **Saved examples** and **Live API**. Both use the same **Supplier scenario** selector and simulated suppliers.

- **Saved examples** uses local rules to choose inquiries. Python recalculates the plans from synthetic café data and the [scenario settings](app.py).
- **Live API** shows the session and shared daily balances when a new run is available. Click **Run with OpenRouter · 1 run** to let the model choose eligible inquiries, preview a plan or stop. Choose **Use saved quotes** to return to the same scenario without spending a run. Python validates the requests and ranks the plans.

Before opening **Review**, switch between saved and live quotes to compare the results. Revisiting the same scenario during the simulation reuses its completed live result. A badge on **Compare plans**, **Review** and **Status** identifies the quote source. Opening **Review** locks the scenario and source. **New simulation** clears the live results and starts at **Stock check** with your remaining allowance intact.

### What to expect from saved examples

| Supplier scenario | Recommended spend | What changes |
| --- | ---: | --- |
| Partial offer · Rush available | $199.00 | Supplier B offers 15. Supplier C can rush 10 to cover the full target, including the reserve. |
| Partial offer · No rush slot | $171.50 | Supplier B offers 15. Compare missed sales with releasing Plano’s protected stock. |
| Full offer from Supplier B | $196.50 | Supplier B can supply all 25. No rush delivery is needed. |
| No delivery time from Supplier B | $153.50 | Even with 10 from Supplier C, 10 sales are at risk. |

## Run the public version

Use Python 3.12 with the [project requirements](requirements.txt) installed. From the repository root run the following command.

```sh
python -m streamlit run streamlit_app.py
```

In [Streamlit Community Cloud](https://share.streamlit.io/), deploy `netisheth/supply-pilot` from branch `demo/streamlit-public` with **streamlit_app.py** and Python **3.12**. Leave Secrets empty for an examples-only preview.

The [local app on main](https://github.com/netisheth/supply-pilot/blob/main/README.md#open-the-manager-screen) runs the same five steps from `app.py`. You can reopen a saved review on the same installation. Local runs use your own [OpenRouter key](https://github.com/netisheth/supply-pilot/blob/main/README.md#choose-saved-examples-or-live-api-locally) for live inquiries. Only the public entry point uses the shared run allowance below.

### Enable live runs

1. In [OpenRouter Keys](https://openrouter.ai/settings/keys), create a dedicated standard key named `supplypilot-demo`. Set a $5 credit limit and pick **N/A** for a one-time budget. A smaller positive limit also works. Select monthly only if you intend the allowance to renew.
2. In [Upstash Redis](https://console.upstash.com/), open a database with eviction disabled. Under REST API copy the HTTPS URL and standard read/write REST token. A dedicated database or restricted token limits access. SupplyPilot stores its daily count under `supply-pilot:demo:YYYY-MM-DD` using the UTC date. Sharing a database with Ask My Cards does not combine the two apps’ run counts.
3. Go to **My apps → SupplyPilot → ⋮ → Settings → Secrets**. Fill in the values below and save. Keep real values out of Git, chat and screenshots. To pause spending, change `enable_live` to `false` and save.

```toml
[public_demo]
enable_live = true
daily_limit = 10
openrouter_api_key = ""
upstash_url = ""
upstash_token = ""
```

## What counts as a run?

- The default **Saved examples** walkthrough needs no Redis or OpenRouter access. Selecting **Live API**, revisiting a result and switching between steps cost no runs. Only **Run with OpenRouter · 1 run** starts a live attempt.
- Each session gets up to five attempts, subject to a shared limit of ten per UTC day across all SupplyPilot visitors. The shared limit can be set to 1–10. A new browser session can reset the session count. The shared counter survives app restarts and resets at midnight UTC. The smaller balance tells you how many live runs are available to this session.
- Another visitor can claim a slot before you click. The server checks again with an atomic reservation. Failed attempts after reservation count. Redis receives only commands, a dated key and numbers.
- One run allows up to four model requests, each with at most 300 output tokens. These use synthetic café facts and quote information. Suppliers, orders, approvals and recovery are simulated. The server checks for a funded monthly or one-time key capped at $5 or less before each request. Calls already in flight can still incur charges. Upstash has separate usage limits.
- If the session or daily allowance is exhausted or the server cannot verify access, the demo switches to saved quotes for the selected scenario. A live model that skips a question or fails during planning leaves a labeled comparison using the confirmed facts so far. You can finish reviewing the last live plan before the next simulation switches to saved examples.
- Each public simulation uses its own temporary SQLite files. Opening another visitor’s URL cannot recover their choices or submit their orders. Refreshing starts over. Reviews and status checks never spend another run.

[Server checks](supplypilot/public_policy.py) · [Quota tests](tests/test_public_policy.py) · [Visitor flow tests](tests/test_public_app.py)
