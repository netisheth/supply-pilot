# SupplyPilot architecture

**Which decisions can the agent make on its own?** It can investigate a shortage and compare plans. The manager decides whether to commit to a particular version of a plan. Python checks that decision before each simulated transfer or purchase.

[Open the diagram as a PNG](architecture.png) · [Follow a lost confirmation](#when-a-confirmation-goes-missing) · [Explore the decision map](screenshots/behind-the-scenes/README.md)

## Components

The arrows show what each component exchanges. Only the dotted connection reaches an external model. Both read-only tools run locally in either mode.

```mermaid
---
config:
  flowchart:
    rankSpacing: 30
    nodeSpacing: 45
    padding: 12
    wrappingWidth: 220
---
flowchart TB
    accTitle: SupplyPilot architecture
    accDescr: One procurement agent uses local rules or a live model to choose inquiries. Python runs both read-only tools. A manager approves a specific plan before simulated execution. SQLite stores workflow checkpoints, decisions and supplier replies.

    Data[("Seven CSV files<br/>records.py · Pydantic")]
    UI("Streamlit · app.py<br/>Manager selects a case")
    Live("OpenRouter model<br/>via LangChain · live.py")
    Data -->|Validated data| Agent
    UI -->|Saved examples by default| Agent
    Live <-.->|Opt-in only| Agent

    Agent("Procurement agent<br/>run_procurement<br/>Up to two rounds")
    Agent <-->|Request and reply| Quote("Simulated quote tool<br/>request_supplier_quote")
    Agent <-->|Scenario and scores| Rank("Python planning tool<br/>optimize_sourcing_plans")
    Quote -->|Validated terms| Choices("Ranked options<br/>manager_options")
    Rank -->|Feasible plans| Choices

    Choices -->|Selected plan| Review("LangGraph pause<br/>Manager reviews the plan")

    Checkpoints[("SQLite · checkpoint<br/>agent_checkpoints.db")]
    Records[("SQLite · café records<br/>cafe_operations.db")]
    Replies[("SQLite · replies<br/>supplier_state.db")]
    Review ---> Checkpoints
    Review ---> Records
    Review -->|Approved version| Run("Simulated execution<br/>execute_approved_plan")
    Review -->|Rejection| Stop("Stop without new orders")
    Run --> Records
    Run <-->|Order or ID lookup| Replies

    classDef agent fill:#0e3539,stroke:#0e3539,color:#fff,stroke-width:2px
    classDef tool fill:#e4f6ef,stroke:#00715e,color:#123d39,stroke-width:1.5px
    classDef live fill:#f4f1ff,stroke:#7967a6,color:#45346e,stroke-dasharray:5 3
    classDef human fill:#fff4df,stroke:#ae7019,color:#673b04,stroke-width:1.5px
    classDef storage fill:#f2f6f8,stroke:#68848a,color:#19383e
    classDef local fill:#f3faf8,stroke:#65998f,color:#153a37
    class Agent agent
    class Quote,Rank tool
    class Live live
    class UI,Review human
    class Data,Checkpoints,Records,Replies storage
    class Choices,Run,Stop local
```

## One agent, two tools

[Streamlit](../app.py) loads a validated scenario from the [seven CSVs](../README.md#explore-the-seven-inputs). **Stock check** calculates the initial shortage from inventory and catalog offers. In **Supplier quotes**, the [procurement agent](../supplypilot/procurement.py) can request missing information. With **Saved examples**, Python selects eligible inquiries. In **Live API** mode, [LangChain and OpenRouter](../supplypilot/live.py) let a model request a preview, ask for a quote or skip. Only **Run with OpenRouter** starts paid requests in the app.

| Read-only tool | What Python checks | Result in the default Dallas run |
| --- | --- | --- |
| [`request_supplier_quote`](../supplypilot/supplier.py) | Supplier, product, destination, service day, quantity and service level | B offers 15 of the 25 requested. C offers ten by 7:55 AM. Neither inquiry reserves inventory. |
| [`optimize_sourcing_plans`](../supplypilot/sourcing.py) | Stock, reservations, eligible offers, routes, buffers and budget | The projection moves from 100 to 115 after B and to 125 after C. |

Python recalculates after each round. The agent can ask C for ten because the first reply leaves exactly ten uncovered. If [B covers all 25](screenshots/08-skip-rush.png), the agent stops after one round. The [planner](../supplypilot/sourcing.py) produces the ranked options in either case.

## Approval and memory

Opening **Review** saves the chosen plan and pauses [LangGraph](../supplypilot/workflow.py). Two options can both cost $171.50, so the saved decision identifies the exact actions and terms. Releasing protected stock requires explicit consent. A changed choice or an expired selected quote needs a new version and a new decision.

| Local SQLite file | What it remembers | How the app uses it |
| --- | --- | --- |
| `agent_checkpoints.db` | LangGraph state and the pending manager step | Resume the same run after a restart. |
| `cafe_operations.db` | Planning snapshot, plan versions, consent, events and transaction status | Verify approval and reconstruct [Behind the scenes](../supplypilot/ui/map_view.py) without rerunning tools. |
| `supplier_state.db` | The simulator’s response for each transaction ID | Resolve an order even if the café missed the reply. |

The local app keeps these files in the ignored `.supplypilot/` directory. The public demo isolates each simulation in a temporary folder. The notebooks also use temporary folders.

## When a confirmation goes missing

In **Review**, choose **Supplier B’s confirmation is lost** and approve the default $199 plan. The transfer from Plano and A’s order have already succeeded when B’s confirmation goes missing.

```mermaid
---
config:
  themeVariables:
    actorBkg: "#e4f6ef"
    actorBorder: "#00715e"
    actorTextColor: "#123d39"
    actorLineColor: "#799795"
    noteBkgColor: "#fff4df"
    noteBorderColor: "#ae7019"
    noteTextColor: "#673b04"
---
sequenceDiagram
    accTitle: Recovering a simulated order without submitting it twice
    accDescr: The simulator confirms B but the reply is lost. Python holds C, looks up B by the same ID and resumes with C only after confirmation.
    actor Manager
    participant App as Streamlit
    participant Exec as Python execution
    participant Cafe as Café records
    participant Sim as Supplier simulator

    Note over Exec,Sim: Version 1 approved · Plano and A confirmed
    Exec->>Cafe: Record B's ID with status unknown
    Exec->>Sim: Submit B once with that ID
    Sim->>Sim: Save confirmation
    Sim--xExec: Reply lost
    Exec-->>App: Pause before C
    Manager->>App: Check original order
    App->>Exec: Look up B's original ID
    Exec->>Sim: Check status by ID
    Sim-->>Exec: Confirmed
    Exec->>Cafe: Update B's existing record
    Exec->>Exec: Recheck the approved plan
    Exec->>Cafe: Save C's new transaction ID
    Exec->>Sim: Submit C
    Sim-->>Exec: Confirmed
    Exec->>Cafe: Mark C confirmed
    Exec-->>App: Four commitments, one B order
```

The [execution code](../supplypilot/execution.py) keeps later actions on hold while B’s status is unknown. A definite refusal starts a different path. Python preserves confirmed actions and asks the manager to review only the remaining need. Physical stock changes only on receipt.

[See the original ID in the app](screenshots/behind-the-scenes/README.md#lost-confirmation) · [Compare a refusal](screenshots/behind-the-scenes/README.md#supplier-refusal) · [Read the procurement rules](procurement-design.md) · [Run SupplyPilot](../README.md#open-the-manager-screen)
