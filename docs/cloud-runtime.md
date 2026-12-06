# Cloud runtime composition

This source introduces the N22 production composition, extended by N24 model and diagnostic wiring, for the existing API, analytics and durable worker. It is not evidence of a running RDS/Cognito deployment or an approved cloud release. The existing local `app.container` and loopback laboratory targets remain isolated and unchanged in behavior. The original database-target extraction remains; N24 adds two narrow environment/result hooks to the shared model runner, with unchanged defaults for the local adapter.

## Trusted startup contract

Commands are `python -m app.cloud api`, `worker`, `probe-api`, or `probe-worker`; only the latter accepts `--liveness`. There is deliberately no cloud bootstrap/migration/session-seeding command. All modes validate the explicit cloud profile. The API serves TLS on port 8000, ignores forwarded headers and disables access logging. External origin/redirects come from trusted configuration, never a request header. The load balancer must preserve the configured Host and use HTTPS to the API. Its backend-certificate validation limitations remain a separate deployment consideration.

Required environment:

| Variable | Contract |
|---|---|
| `OPSPILOT_CLOUD_PROFILE` | Exactly `n22-cloud`. |
| `OPSPILOT_ENV`, `OPSPILOT_DEV_IDENTITY` | `production`, `false`. |
| `OPSPILOT_CLOUD_ACCOUNT_ID` | Exact approved 12-digit account. |
| `OPSPILOT_CLOUD_DEPLOYMENT_ID` | N21 `opspilot-demo-...` deployment identifier. |
| `OPSPILOT_CLOUD_RDS_HOST` | Exact deployment identifier as the first hostname label, followed by the Singapore RDS endpoint suffix. |
| `OPSPILOT_CLOUD_DATABASE` | Exactly the N21 database `opspilot`. |
| `OPSPILOT_CLOUD_ROLE` | `api` or `worker`, matching the process mode. |
| `OPSPILOT_CLOUD_SECRET_ARN` | Exact Singapore/account/deployment `/application/api` or `/application/worker` secret ARN, including its six-character suffix. |
| `OPSPILOT_AUTH_ORIGIN` | Exact public HTTPS hostname, no custom port/path. |
| `OPSPILOT_COGNITO_ISSUER`, `OPSPILOT_COGNITO_CLIENT_ID`, `OPSPILOT_COGNITO_DOMAIN` | Existing Singapore Cognito adapter settings; this profile requires a public PKCE client without a client secret. |
| `AWS_CONTAINER_CREDENTIALS_FULL_URI`, `AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE` | Native EKS Pod Identity injection, exactly `http://169.254.170.23/v1/credentials` and `/var/run/secrets/pods.eks.amazonaws.com/serviceaccount/eks-pod-identity-token`. IPv6-only nodes are not supported by this profile. |

Do not configure `OPSPILOT_AUTH_ENABLED=true`, legacy database URLs, the local-container profile, static AWS credentials, shared AWS profiles, web-identity credentials or endpoint overrides. Cloud composition passes authentication explicitly. It uses only the SDK container credential provider, with bounded metadata retries, for the associated Pod Identity role; other credential sources cannot silently win. It calls the fixed Singapore Secrets Manager HTTPS endpoint with no proxy, two-second connect/three-second read timeouts and one request attempt. Account access was not exercised during local checks.

Mount `/run/opspilot/rds-ca/bundle.pem` with the reviewed RDS CA bundle. Every database connection uses `sslmode=verify-full`, the exact configured hostname and a fixed bounded connection/statement policy. Mount `/run/opspilot/cloud-tls/tls.crt` and `tls.key` for the API server; the certificate must include `127.0.0.1` for the verifying local `probe-api`. No insecure certificate fallback exists. Missing/invalid certificates fail startup or readiness. TLS certificate replacement requires a rolling restart; automatic certificate reload is not implemented.

## Scoped database credentials and refresh

N21 creates secret metadata only. A separately authorized operator must populate each exact ARN with JSON, without placing values in manifests or logs:

- API: `host`, integer `port: 5432`, `dbname: opspilot`, `username: opspilot_api`, `password`, `reader_username: opspilot_reader`, `reader_password`.
- Worker: `host`, integer `port: 5432`, `dbname: opspilot`, `username: opspilot_worker`, `password`.

Passwords must be distinct printable ASCII strings of 24–128 characters. Extra/duplicate keys, a different endpoint/database/user, wrong ARN/version stage or oversized payload fail closed. This project-specific schema is not the RDS-managed administrator-secret schema and is not a claim of automatic AWS rotation integration.

Fetch only `AWSCURRENT`; cache validated credentials for at most 60 seconds. A failed refresh discards the expired value and uses a five-second failure backoff. On every pool checkout, a changed version discards the old connection before business queries; new connections use the refreshed password. Already checked-out transactions finish under their original connection; there is no claim of instantaneous revocation. Rotation must keep a bounded overlap or accept temporary connection failures and be rehearsed before live use. The operator remains responsible for coordinating actual SQL password changes with the secret version.

Every checkout verifies database, runtime role and TLS; rejects superuser, inherited membership, schema creation and temporary-object privileges; and, for API/worker, checks schema revision, protected amount/membership/schema write denials and known local seeded-session absence. The existing aggregate reader additionally rechecks its table-access denials and allowed function execution before disclosure. These checks are not a complete database privilege certification. Runtime roles must never own tables, receive migration/admin credentials or mutate policy/authorization facts. Separate reviewed role grants, fixture import, real Cognito subject mapping, extensions and migrations remain operator prerequisites. Do not copy a local database with seeded sessions to the cloud.

Readiness reuses the existing dependency checks: schema, constrained runtime/reader roles, frozen synthetic fixture provenance and lexical retrieval index. It reports 503 on missing dependencies; liveness is independent. The worker uses existing database leases/checkpoints and a unique worker identity; dependency failures yield an unready heartbeat and bounded retry. No worker state moves to memory as its authority. Shutdown closes owned pools and heartbeat files.

## Verification and limits

Run from the project root with the locked environment: `source scripts/env.sh`, then `uv run --locked pytest -q backend/tests/cloud backend/tests/container/test_n20_runtime.py`. The new tests use mock credential/database responses and an actual in-process HTTP app. They verify target/role/credential denials, cache expiry, version-driven reconnect, safe diagnostics, database-checkout safeguards, Cognito authorization redirect and denial of unauthenticated order access. No real OAuth exchange, RDS TLS handshake, deployed role grant or secret rotation is claimed. Existing database/business regressions remain separate evidence.

The profile does not enable a model automatically. N24 supplies the explicit cloud-only Pod Identity model adapter described below; it has been checked offline, not invoked on AWS. When disabled, no model generator is installed. Deterministic facts and analytics remain deterministic. Live model authorization, exact IAM/network access, measured usage and true cloud business evaluation remain explicit release prerequisites. Do not present this source as a complete N24 cloud candidate. Infrastructure ingress, actual certificate behavior, network allowlists, identity access, database extensions, operator grants, recovery and model proof still need their own exact-target checks.

Sources checked 2026-10-29: [EKS Pod Identity provider/injected variables](https://docs.aws.amazon.com/eks/latest/userguide/pod-id-how-it-works.html), [RDS PostgreSQL certificate and hostname verification](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/PostgreSQL.Concepts.General.SSL.html), [Secrets Manager exact secret/version retrieval](https://docs.aws.amazon.com/boto3/latest/reference/services/secretsmanager/client/get_secret_value.html). These describe interfaces, not results on the owner's account.


## N24 explicit model and diagnostic wiring

`OPSPILOT_CLOUD_SOURCE_COMMIT` is an exact lowercase40-hex source commit declaration. It is required when enabling model generation or telemetry. `OPSPILOT_CLOUD_TELEMETRY_ENABLED` accepts only `true` or `false`, defaults false, and binds the N23 memory-only recorder to `git:<commit>`. The API passes this recorder to existing HTTP/retrieval/model/tool services; the worker activates it around actual durable processing. Startup failures and shutdown close owned recorders and connection pools. There are no cloud fault endpoints or diagnostic-dump routes. Bounded memory retention remains900seconds; no external exporter, CloudWatch shipper, receiver or timer is created. A declared source commit does not verify running image provenance.

The API alone may enable `OPSPILOT_CLOUD_MODEL_ENABLED=true`. When true, all of these nonsecret operator declarations are mandatory:

| Variable suffix after `OPSPILOT_CLOUD_MODEL_` | Meaning |
| --- | --- |
| `ID` | Exactly `apac.amazon.nova-lite-v1:0`, the frozen selected profile. |
| `REGIONS` | Comma-separated approved destination set from the frozen `NOVA_DESTINATIONS` contract, with no duplicates or additional regions. |
| `AUTHORIZATION_REFERENCE` | Bounded reference to actual approval evidence; a string alone does not supply approval. |
| `BUDGET_USD`, `ESTIMATED_CALL_USD` | Positive bounded decimal declarations, not provider prices or measured charges. |
| `MAX_CALLS` | Integer1..32; failed/cancelled launches consume reservations. |

Disabled configuration refuses leftover activation inputs. The durable worker must keep model activation false: business decisions and aggregate queries do not call an LLM. The exact-call and estimated-dollar allowances belong to each generator instance; replicas multiply them and restart recreates them. They are not a persistent account-level spending cap.

`CloudBedrockGenerator` reuses the existing deadline, output limit, concurrency and reservation rules, using a separate cloud-only child process. The ordinary local adapter retains its previous credential rules. The cloud child receives only the fixed Pod Identity URI/token-file path, exact account declaration and necessary runtime settings. Static/profile/web-identity credentials, arbitrary endpoints/proxies and tracing variables are not inherited. It installs only the container credential provider, suppresses configured endpoint overrides, and uses fixed Singapore Bedrock HTTPS endpoints. No credential values are serialized in the request protocol.

Before inference, the child requests the exact account-scoped system inference profile, verifies active status and that every returned foundation-model ARN is the frozen base model in an approved destination region, then invokes that exact profile ARN. Missing or changed profile data refuses generation. IAM permissions for `GetInferenceProfile` and `InvokeModel`, model access and reviewed HTTPS egress remain absent/pending in the actual deployment; the adapter does not grant them. No actual profile response was obtained in this increment.

A completed pre-inference refusal can report `not_started`; its reserved allowance is not refunded. If a deadline/cancellation kills the child before a final response, an adapter attempt does not prove Converse began or that billing occurred. Actual returned usage remains distinct from attempts and estimates; missing values stay unknown. Existing content-plan validation, deterministic eligibility, citation provenance and final authorization recheck still apply.

Offline tests use controlled credential/profile/model responses and actual local subprocess execution. They verify construction, selected-client wiring, rejected unsafe configuration, profile boundaries, deadline/budget isolation and lifecycle cleanup. They do not establish Cognito login, a Pod Identity exchange, provider model quality, account charges or cloud deployment. See the [candidate protocol](cloud-candidate.md) for ten required actual business checks.
