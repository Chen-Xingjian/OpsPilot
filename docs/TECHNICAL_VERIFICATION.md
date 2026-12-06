# Technical verification guide

| Question | Inspect | Reproduce |
| --- | --- | --- |
| Which layers handle authentication, retrieval and confirmation? | [Architecture](architecture.md) and [architecture decisions](adr/) | Follow the service and analyst journeys in the [demo](demo.md). |
| Are the data and policy versions reproducible? | [Fixture contract](../data/CONTRACT.md) | Rebuild and validate the synthetic fixtures using the [data guide](../data/README.md). |
| What happens if a confirmation reply is lost? | [Browser recovery case](../tests/e2e/tickets-real.spec.ts) and [worker recovery tests](../backend/tests/database/test_ticket_process_recovery.py) | Use the ticket configuration in the [browser test guide](../tests/e2e/README.md). |
| Which infrastructure is implemented as configuration? | [Cloud infrastructure](cloud-infrastructure.md), [runtime](cloud-runtime.md) and [recovery](runbooks/restore.md) | The [proof guide](../infra/proof/README.md) documents local fixture, validation and rendering checks. |

The default demo uses synthetic identities, local PostgreSQL and template explanations. Historical observations and their measurement limits are described in the [evidence map](portfolio-evidence.md).
