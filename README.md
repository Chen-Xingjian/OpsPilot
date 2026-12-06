# OpsPilot
### A fulfillment operations workbench

A support agent investigating a late delivery needs to answer two questions. Which policy applies to this order? If a follow-up is warranted, did the system save it? OpsPilot connects the order, the relevant policy paragraphs and an explicitly confirmed mock ticket. A separate analyst view shows how often deliveries were late across two periods.

[Try the five-minute walkthrough](docs/demo.md) · [Explore the architecture](docs/architecture.md) · [Inspect the browser tests](tests/e2e/) · [View all three screens](media/)

![The order workbench shows a synthetic Singapore order and the two policy paragraphs supporting a follow-up.](media/delivery-finding.png)

## Follow one order through the system

| Step | What happens | Where to look |
| --- | --- | --- |
| Read the order | A service agent opens synthetic order `syn-order-000101` for SGD 1,168.01. The server checks the session, role, organization and ownership before returning facts. | [Access checks](backend/app/authz/) · [Authorization tests](backend/tests/database/test_authorization_routes.py) |
| Explain the delay | Two paragraphs from version 2 of the Singapore delivery policy support a 12-hour follow-up threshold. The server applies the rule and returns the citations. | [Delivery rules](backend/app/answers/rules.py) · [Browser scenario](tests/e2e/answers-real.spec.ts) |
| Confirm the follow-up | The agent reviews the exact draft. Confirmation commits the simulated ticket, audit and outcome together. After a lost reply, looking up the saved run returns the ticket ID. | [Draft screen](media/confirmed-draft.png) · [Ticket service](backend/app/tickets/service.py) · [Process recovery tests](backend/tests/database/test_ticket_process_recovery.py) |

An analyst can ask a different question. In two synthetic Singapore cohorts, 111 of 114 and 194 of 206 eligible orders were delayed. The difference was **−3.19 percentage points**. The screen shows both denominators and the shared observation cutoff. A restricted database role provides aggregate access, while individual orders stay within the service workflow. [Comparison screen](media/cohort-comparison.png) · [Analytics implementation](backend/app/analytics/service.py) · [Independent calculation in tests](backend/tests/database/test_analytics_oracle.py)

## Engineering decisions

- **Where does the model fit?** The local demo uses deterministic explanations. The optional LangChain adapter asks Amazon Bedrock for a structured wording plan based on approved claims. The server controls access, thresholds and writes. Live model quality and cost remain unverified. [Adapter](backend/app/answers/bedrock_worker.py) · [Generation contract](backend/app/answers/generation.py)
- **Why persist the workflow?** A LangGraph worker can stop between drafting and confirmation. PostgreSQL holds workflow state and the committed outcome, allowing a restarted worker or a reconnecting browser to resume from a known point. [Workflow graph](backend/app/agent/graph.py) · [Lost-response browser test](tests/e2e/tickets-real.spec.ts)
- **How is retrieval evaluated?** A separate offline experiment compares keyword search, semantic search and their combined rankings. On 12 labelled synthetic development queries, keyword search found 10 of 12 relevant passages in the top five. Semantic search and rank fusion each found 12. Four additional queries had no labelled relevant passage. These measurements cover retrieval on this small development set. [Evaluation inputs](evals/retrieval/n13-dev-v1.json) · [Comparison method](docs/retrieval.md) · [Historical results](docs/portfolio-evidence.md)

## Run the service demo locally

From a clone with Docker running, use Python 3.13.16, uv 0.12.23, Node 24.22.1 and npm 11.19.1. Initial setup needs network access for dependencies and container images.

```bash
bash scripts/setup.sh
bash scripts/workbench-lab.sh --worker --port 9643
```

Wait for **Workbench ready**. Open `https://127.0.0.1:9643/auth`, accept the temporary local certificate, select **Sign in**, then **Open order workbench**. Enter `syn-order-000101` and `Why is my delivery delayed?`. Select **Explain delivery status** and look for **Follow-up can be proposed** and the two citations. Press **Ctrl+C** in the lab terminal to stop it and remove its disposable database. [Analyst setup and complete walkthrough](docs/demo.md) · [Tool installation and verification](docs/DEVELOPMENT.md)

## Project scope

AI-assisted portfolio project with a React and TypeScript frontend, FastAPI backend and PostgreSQL database. The fixtures contain synthetic orders, policies and ticket history. Ticket actions stay inside the local simulator. The repository includes deployment configuration for AWS and local recovery rehearsals. Production deployment, real identity-provider sign-in and live model performance remain unverified. [Synthetic data](data/README.md) · [Deployment design](docs/cloud-deployment.md) · [Restore procedure](docs/runbooks/restore.md)
