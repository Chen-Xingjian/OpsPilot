# Owned local containers and Kubernetes rehearsal

This N20 candidate packages the existing application as an API/worker image and a separate static web image. It implements an explicitly owned local container profile, not a production deployment. Original loopback laboratory commands remain unchanged. Real Cognito authentication, AWS ingress, genuine human review and owner acceptance retain their separate gates.

## Runtime boundaries

The API serves HTTPS on8000. The worker runs the same application image with a separate entrypoint. NGINX serves built static assets on8080; it has no API proxy and rejects `/api` paths. A bounded host-side HTTPS router sends `/api` requests to the API over verified local TLS and other requests to NGINX over a loopback port-forward. Every port-forward uses the newly created cluster's dedicated kubeconfig and context, and binds127.0.0.1. The harness is not a production ingress implementation or an availability benchmark.

`app.container` accepts only the explicit `n20-local` profile, the fixed owned database service, a unique `opspilot_n20_<32hex>` database and separate application/aggregate-reader credentials. Before migration, a separate bootstrap job verifies an ownership marker supplied by the parent after creating the empty database. Runtime services do not receive the bootstrap administrator password or session-seeding files. Bootstrap never resets a populated database. The existing local migration/worker guards remain restricted to their original loopback targets.

API readiness checks the owned database, schema, fixture/index prerequisites and restricted aggregate reader. Process liveness remains separate. Worker readiness also requires a fresh successful worker-loop heartbeat; a database outage must make it unready without a dependency-induced liveness restart. Static readiness requires the built index to exist. All application containers run without root, privilege escalation, writable root filesystems or Kubernetes API tokens, with explicit resource requests/limits and bounded writable temporary volumes.

The actual local smoke uses two parent-generated synthetic server sessions to exercise existing authorization, one explicitly confirmed simulated ticket and aggregate analytics. It does not perform provider login, call a paid model, package trained semantic model weights, send telemetry or make a real customer action. Only lexical retrieval and existing deterministic business rules are exercised.

## Reproduce the rehearsal

Run from the project root with Docker Desktop already running. Install the documented checksum-verified project-local tools first. The selected tools are kind0.33.0, Helm4.3.0 and Trivy0.76.1; kubectl must be available locally. The project's `scripts/env.sh` selects pinned local Python/Node tooling without altering global settings.

```bash
bash
source scripts/env.sh
uv run --locked python scripts/setup_container_tools.py
bash scripts/container-lab.sh --output qa/n20-owner-first
```

Use a new output directory for every attempt; existing results are never replaced. The command builds current-source application/web images, records IDs and non-root users, creates one uniquely named kind cluster, deploys the rendered Helm resources and checks real startup/business behavior. It then removes the database pod, observes failed readiness with process liveness, restores the database from its owned volume, rejects a bad configuration rollout and performs a distinct image update. The updated image changes image configuration metadata while preserving application bytes; this verifies rollout mechanics, not a new business implementation. It checks business data after recovery/update and deletes only the owned cluster and processes. Local image/build caches remain available for reuse; no global prune runs.

The output directory contains the source manifest, image IDs, exact rendered non-secret values/manifests, bounded command results and summary. Credentials enter Kubernetes through standard input and are omitted from logs and retained manifests. Temporary private keys and the generated kubeconfig are deleted. Original first failures are retained. `passed` applies only to checks actually completed on an unchanged source candidate; any timeout, failed oracle, source change or incomplete cleanup fails the rehearsal. Private handoff records additionally preserve image scans and the broader regression checks.

An image build/download can take several minutes on first use. Read the current numbered command log in the output directory to distinguish download/build activity from a stopped command. A failure retains its stage and diagnostics; do not relabel it successful or reuse the output directory. Existing owner services are outside the teardown scope.

## Helm, Compose and future cloud routing

`infra/helm/opspilot` renders the actual local API, worker, static web, bootstrap job, database service and persistent volume. The database volume exists only inside the owned local cluster and is deleted with it. The chart fails closed on missing owned targets and secret values in non-secret configuration. Compose describes the same bounded local services and secret references; it is a convenience configuration, while the required integrated rehearsal runs in kind.

The optional disabled ingress manifest records intended Application Load Balancer routing. EKS Auto Mode uses `eks.amazonaws.com/alb`; no community ingress-nginx or duplicate AWS controller is installed. Mixed HTTPS API/HTTP static backend annotation behavior, certificates, real identities, exposure and account configuration still require explicit verification on the approved AWS target. A rendered local template is not an approved cloud deployment.

## Supply chain and evidence

Images use verified upstream digests, locked application dependencies and runtime-only build contexts. Node24.22.1 replaces the older24.21.0 builder after the official2026-10-21 security release. The verified bundled npm11.19.1 replaces npm11.19.0 after actual N20 scans showed four fewer high-severity findings; remaining applicable findings still block release. Existing evidence for the older pin is retained. Tool and image signatures/checksums, actual scan findings and scoped remediation belong to the exact candidate. Missing scanner output is unverified, not a clean result; applicable unresolved high/critical findings block release.

Primary references checked2026-10-28: [Docker multi-stage builds](https://docs.docker.com/build/building/multi-stage/), [unprivileged NGINX](https://github.com/nginx/docker-nginx-unprivileged), [Kubernetes probes](https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/), [kind](https://kind.sigs.k8s.io/docs/user/quick-start/), [EKS Auto Mode ALB](https://docs.aws.amazon.com/eks/latest/userguide/auto-configure-alb.html), [Node security release](https://nodejs.org/en/blog/release/v24.22.1).
