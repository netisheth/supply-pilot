# SupplyPilot on Streamlit

Open the demo to make a decision for Dallas. With **B offers 15 · C can rush**, is it worth paying another $27.50 to protect sales and keep Plano’s buffer? Choose **Saved examples** for the repeatable walkthrough or **Live API** to let the model choose inquiries when runs are available.

## Try it in a minute

1. Open **Saved examples** and compare the $199 plan with both $171.50 alternatives. Click **Behind the scenes** to see the requests, quotes and calculations.
2. Review the $199 plan. Select **B confirmation is lost** and approve the simulation.
3. Click **Check original order**. Look for one order from B and a single rush order from C. Physical stock stays at 20 until receipt.

The four examples save the supplier conditions in [CASES](app.py). Python replays the same rules and recomputes the options from the synthetic CSVs. These are interactive simulations. They use no model calls.

| Saved scenario | Recommended spend | What changes |
| --- | ---: | --- |
| B offers 15 and C can rush | $199.00 | Ten from C complete the plan. |
| B offers all 25 | $196.50 | No rush delivery is needed. |
| B cannot promise an arrival | $153.50 | Even with ten from C, ten sales are at risk. |
| B offers 15 and there is no rush slot | $171.50 | Compare missed sales with a release of protected stock. |

## Run the public version

Use Python 3.12 with the [project requirements](requirements.txt) installed. From the repository root run the following command.

```sh
python -m streamlit run streamlit_app.py
```

In [Streamlit Community Cloud](https://share.streamlit.io/), deploy `netisheth/supply-pilot` from branch `demo/streamlit-public` with **streamlit_app.py** and Python **3.12**. Leave Secrets empty for an examples-only preview. The local course entry point `app.py` uses different settings and keeps its review links.

### Enable live runs

1. In [OpenRouter Keys](https://openrouter.ai/settings/keys), create a dedicated standard key named `supplypilot-demo`. Set a $5 credit limit and pick **N/A** for a one-time budget. A smaller positive limit also works. Select monthly only if you intend the allowance to renew.
2. In [Upstash Redis](https://console.upstash.com/), open a database with eviction disabled. Under REST API copy the HTTPS URL and standard read/write REST token. A dedicated database or restricted token limits access. If using the same database as Ask My Cards, the counters have separate names.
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

- Live API opens by default when configured and the counter has room. The displayed allowance is the smaller of five attempts per Streamlit session and ten shared per UTC day. The shared limit can be lowered to 1–10. A new browser session can reset the session count. The shared counter survives restarts and resets at midnight UTC.
- Opening the demo reads the shared count. Only **Run with OpenRouter** starts a live attempt. Another visitor can claim a slot before you click. The server checks again with an atomic reservation. Failed attempts after reservation count. Redis receives only commands, a dated key and numbers.
- One run allows up to four model requests, each with at most 300 output tokens. These use synthetic café facts and quote information. Suppliers, orders, approvals and recovery are simulated. The server checks for a funded monthly or one-time key capped at $5 or less before each request. Calls already in flight can still incur charges. Upstash has separate usage limits.
- If access or limits cannot be verified, the demo offers saved examples. A live model that skips a question or fails during planning leaves a labeled comparison using the confirmed facts so far. You can finish reviewing the last live plan before the next simulation switches to saved examples.
- Each public simulation uses its own temporary SQLite files. Opening another visitor’s URL cannot recover their choices or submit their orders. Refreshing starts over. Reviews and status checks never spend another run.

[Server checks](supplypilot/public_policy.py) · [Quota tests](tests/test_public_policy.py) · [Visitor flow tests](tests/test_public_app.py)
