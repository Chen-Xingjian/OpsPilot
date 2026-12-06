"""Owned local Git-to-Helm config rollback; no cloud or database reversal."""

import argparse
import copy
import hashlib
import json
import os
import re
import signal
import subprocess
import time
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType
from typing import Any, cast
from urllib.parse import urlencode

from scripts.container_rehearsal import (
    ROOT,
    TOOLS,
    BusinessContext,
    Rehearsal,
    require,
    wait_for,
    write,
)
from scripts.release_gate import source_snapshot

Record = dict[str, Any]
TARGET_SECONDS = 900
FAULT_KEY = "OPSPILOT_AUTH_ENABLED"
DIGEST = re.compile(r"sha256:[a-f0-9]{64}")


def output_directory(value: Path) -> Path:
    path = value.absolute()
    if (
        path.parent != ROOT / "qa"
        or not path.name.startswith("n27-rollback-")
        or any(part.is_symlink() for part in (path, *path.parents))
    ):
        raise ValueError("Use a fresh immediate qa/n27-rollback-* directory")
    path.mkdir(mode=0o700)
    return path


def stable_values(values: Record) -> Record:
    result = copy.deepcopy(values)
    result["bootstrap"]["enabled"] = False
    require(
        result["runtime"]["environment"][FAULT_KEY] == "true",
        "A working baseline is required",
    )
    return result


def failed_values(values: Record) -> Record:
    require(
        values["bootstrap"]["enabled"] is False, "Initialization must stay disabled"
    )
    result = copy.deepcopy(values)
    result["runtime"]["environment"][FAULT_KEY] = "false"
    return result


def git_environment(environment: dict[str, str]) -> dict[str, str]:
    clean = {
        key: value for key, value in environment.items() if not key.startswith("GIT_")
    }
    clean.update(
        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0"
    )
    return clean


class DesiredRepository:
    """Only a newly created local repository with synthetic author and no remote."""

    def __init__(self, path: Path, environment: dict[str, str]) -> None:
        if path.exists() or path.is_symlink():
            raise ValueError("Fresh local desired-state repository required")
        path.mkdir(mode=0o700)
        self.path = path
        self.environment = git_environment(environment)
        self.command("init", "--initial-branch=codex/n27-rehearsal", "--template=")
        self.command("config", "core.hooksPath", os.devnull)
        self.command("config", "commit.gpgSign", "false")
        self.command("config", "user.name", "OpsPilot synthetic local rehearsal")
        self.command("config", "user.email", "local-rehearsal@example.invalid")

    def command(self, *args: str) -> str:
        completed = subprocess.run(
            ["git", "-C", str(self.path), *args],
            env=self.environment,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if completed.returncode:
            raise RuntimeError("Owned desired-state Git operation failed")
        return completed.stdout.strip()

    def commit(self, values: Record, message: str) -> str:
        write(self.path / "values.json", values)
        self.command("add", "--", "values.json")
        self.command("commit", "-m", message)
        return self.command("rev-parse", "HEAD")

    def revert(self, commit: str) -> str:
        if re.fullmatch(r"[a-f0-9]{40}", commit) is None:
            raise ValueError("Exact local commit required")
        self.command("revert", "--no-edit", commit)
        return self.command("rev-parse", "HEAD")

    def values(self) -> Record:
        value = json.loads(self.command("show", "HEAD:values.json"))
        if (
            not isinstance(value, dict)
            or value.get("bootstrap", {}).get("enabled") is not False
        ):
            raise ValueError("Reconciled values must leave bootstrap disabled")
        return value


def deployment_restored(value: Record, expected_image: str, checksum: str) -> bool:
    spec, status = value.get("spec", {}), value.get("status", {})
    template = spec.get("template", {})
    replicas = spec.get("replicas")
    return (
        type(replicas) is int
        and replicas > 0
        and status.get("observedGeneration")
        == value.get("metadata", {}).get("generation")
        and status.get("updatedReplicas") == replicas
        and status.get("readyReplicas") == replicas
        and status.get("availableReplicas") == replicas
        and status.get("replicas") == replicas
        and template.get("metadata", {}).get("annotations", {}).get("checksum/config")
        == checksum
        and template.get("spec", {}).get("containers", [{}])[0].get("image")
        == expected_image
    )


class RollbackRehearsal(Rehearsal):
    def __init__(self, output: Path) -> None:
        super().__init__(output)
        self.images_were_absent = False
        old_cluster, old_namespace = self.cluster, self.namespace
        self.cluster = "opspilot-n27-" + self.identity[:12]
        self.namespace = "opspilot-n27-" + self.identity[:8]
        self.kube = [
            part.replace(old_cluster, self.cluster).replace(
                old_namespace, self.namespace
            )
            for part in self.kube
        ]

    def run(self) -> None:
        source = source_snapshot(ROOT)
        for tag in self.owned_tags():
            require(
                not self.docker.run(
                    "image", "ls", "--quiet", "--filter", "reference=" + tag
                ),
                "Owned image tag must not pre-exist",
            )
        self.images_were_absent = True
        self.observations["tool_versions"] = {
            "git": self.command(["git", "--version"]).strip(),
            "kind": self.command([str(TOOLS / "kind"), "version"]).strip(),
            "helm": self.command([str(TOOLS / "helm"), "version", "--short"]).strip(),
            "kubectl_client": json.loads(
                self.command(["kubectl", "version", "--client", "-o", "json"])
            ),
        }
        write(self.output / "publication-freeze.json", source)
        super().run()
        require(
            source_snapshot(ROOT) == source,
            "Publication source changed during rehearsal",
        )

    def owned_tags(self) -> list[str]:
        return [
            "opspilot-n20-api:" + self.identity,
            "opspilot-n20-web:" + self.identity,
        ]

    def cleanup(self) -> None:
        super().cleanup()
        inventory: list[Record] = []
        self.observations["image_cleanup"] = inventory
        if (
            not self.images_were_absent
            or re.fullmatch(r"[a-f0-9]{64}", self.freeze.get("sha256", "")) is None
        ):
            self.observations["image_cleanup_skipped"] = (
                "No proven fresh-image preflight and source freeze; "
                "no image deletion attempted."
            )
            return
        for tag in self.owned_tags():
            if not self.docker.run(
                "image", "ls", "--quiet", "--filter", "reference=" + tag
            ):
                continue
            info = json.loads(self.docker.run("image", "inspect", tag))[0]
            record = {
                "tag": tag,
                "image_id": info["Id"],
                "size_bytes": info["Size"],
                "tag_removed": False,
            }
            inventory.append(record)
            require(
                info["Config"]
                .get("Labels", {})
                .get("org.opencontainers.image.revision")
                == self.freeze.get("sha256"),
                "Image ownership binding changed; refusing removal",
            )
            self.docker.run("image", "rm", tag)
            record["tag_removed"] = not bool(
                self.docker.run(
                    "image", "ls", "--quiet", "--filter", "reference=" + tag
                )
            )
            require(record["tag_removed"], "Owned image tag removal incomplete")
        self.observations["image_cache_scope"] = (
            "Only exact fresh owned tags removed; shared build cache/layers "
            "and unrelated images were not pruned. Image size is not measured "
            "disk space reclaimed."
        )

    def database_snapshot(self) -> Record:
        hashes = {}
        for table in (
            "orders",
            "policy_versions",
            "historical_tickets",
            "tickets",
            "action_results",
        ):
            hashes[table] = self.db(
                "SELECT encode(sha256(convert_to(coalesce("
                "(SELECT jsonb_agg(row_value ORDER BY row_value::text)::text "
                f"FROM (SELECT to_jsonb(t) row_value FROM public.{table} t) rows),"
                "'[]'),'UTF8')),'hex');"
            ).strip()
        return {
            "schema": self.db("SELECT version_num FROM alembic_version;").strip(),
            "business_sha256": hashes,
            "ticket_id": self.db("SELECT id FROM tickets ORDER BY id;").strip(),
            "ticket_count": int(self.db("SELECT count(*) FROM tickets;").strip()),
        }

    def pods(self, component: str = "api") -> list[Record]:
        require(component in {"api", "worker"}, "Unsupported owned workload")
        value = json.loads(
            self.kubectl(
                "get",
                "pods",
                "-l",
                f"app.kubernetes.io/name=opspilot-{component}",
                "-o",
                "json",
            )
        )["items"]
        require(
            isinstance(value, list) and all(isinstance(pod, dict) for pod in value),
            "Invalid owned pod inventory",
        )
        return cast(list[Record], value)

    def image_identity(self, pods: list[Record]) -> list[str]:
        ids = sorted(
            {
                c["imageID"]
                for pod in pods
                for c in pod.get("status", {}).get("containerStatuses", [])
                if c.get("ready")
            }
        )
        require(
            bool(ids) and all("sha256:" in value for value in ids),
            "Ready pods need observed image content identities",
        )
        return ids

    def no_bootstrap_job(self) -> bool:
        return not json.loads(
            self.kubectl(
                "get",
                "jobs",
                "-l",
                "app.kubernetes.io/name=opspilot-bootstrap",
                "-o",
                "json",
                record=False,
            )
        ).get("items") and not any(
            j["metadata"]["name"] == "opspilot-bootstrap"
            for j in json.loads(
                self.kubectl("get", "jobs", "-o", "json", record=False)
            )["items"]
        )

    def smoke(self, context: BusinessContext) -> Record:
        request = context.request
        require(
            request("/api/ready")[0] == 200, "Recovered dependency readiness failed"
        )
        status, order = request("/api/orders/syn-order-000101", context.service_token)
        require(
            status == 200
            and order["id"] == "syn-order-000101"
            and order["amount"] == "1168.01"
            and order["currency"] == "SGD",
            "Recovered order facts mismatch",
        )
        require(
            request("/api/orders/syn-order-000101")[0] == 401,
            "Unauthenticated request was not denied",
        )
        require(
            request("/api/orders/syn-order-000101", context.analyst_token)[0] == 403,
            "Analyst raw-order request was not denied",
        )
        require(
            request("/api/orders/syn-order-000001", context.service_token)[0] == 404,
            "Cross-owner request was not denied",
        )
        params = {
            "metric": "delayed_order_rate",
            "region": "SG",
            "group_by": "day",
            "baseline_start": "2026-09-01",
            "baseline_end": "2026-09-08",
            "current_start": "2026-09-08",
            "current_end": "2026-09-15",
        }
        status, metrics = request(
            "/api/analytics/service-metrics?" + urlencode(params), context.analyst_token
        )
        require(
            status == 200
            and metrics["baseline"]["eligible_orders"] == 114
            and metrics["current"]["eligible_orders"] == 206,
            "Recovered analytics mismatch",
        )
        status, action = request(
            "/api/agent/runs/" + context.run_id + "/action", context.service_token
        )
        require(
            status == 200 and action["status"] == "committed",
            "Committed action was not preserved",
        )
        status, replay = request(
            "/api/agent/runs/"
            + context.run_id
            + "/confirm?"
            + urlencode(
                {
                    "draft_id": context.proposal["draft_id"],
                    "payload_hash": context.proposal["payload_hash"],
                }
            ),
            context.service_token,
            "POST",
            {
                "X-CSRF-Token": context.service_csrf,
                "X-Confirmation-Token": context.proposal["confirmation_token"],
                "X-Idempotency-Key": "n20-confirmed-effect",
            },
        )
        require(
            status == 200 and replay["status"] == "committed",
            "Committed confirmation replay changed outcome",
        )
        require(
            self.db("SELECT count(*) FROM tickets;").strip() == "1",
            "Replay created a duplicate ticket",
        )
        status, admitted = request(
            "/api/agent/runs?"
            + urlencode(
                {
                    "order_id": "syn-order-000585",
                    "q": "What is the delivery status of my order?",
                    "request_key": "n27-recovered-" + self.identity,
                }
            ),
            context.service_token,
            "POST",
            {"X-CSRF-Token": context.service_csrf},
        )
        require(status == 202, "Restored worker task was not admitted")
        fresh_run = admitted["run_id"]
        wait_for(
            lambda: (
                request("/api/agent/runs/" + fresh_run, context.service_token)[1][
                    "status"
                ]
                == "completed"
            ),
            "New task on restored worker",
            120,
        )
        return {
            "status": "passed",
            "new_informational_run_completed": fresh_run,
            "readiness": 200,
            "authorized_order": {
                "id": order["id"],
                "amount": order["amount"],
                "currency": order["currency"],
            },
            "unauthenticated": 401,
            "analyst_raw_order": 403,
            "cross_owner_order": 404,
            "analytical_denominators": [114, 206],
            "committed_replay": 200,
            "ticket_count": 1,
            "run_id": context.run_id,
        }

    def after_business(self, context: BusinessContext) -> bool:
        print(
            "Freezing the working local release and disabling completed bootstrap.",
            flush=True,
        )
        migration_job = json.loads(
            self.kubectl("get", "job", "opspilot-bootstrap", "-o", "json")
        )
        require(
            migration_job.get("status", {}).get("succeeded") == 1,
            "Initial bootstrap did not succeed exactly once",
        )
        values = stable_values(context.values)
        self.deploy(values, "n27-steady-state.json")
        require(
            self.no_bootstrap_job(), "Bootstrap must be removed before version changes"
        )
        baseline = self.database_snapshot()
        require(
            baseline["schema"] == "0009_operational_metrics"
            and baseline["ticket_count"] == 1,
            "Unexpected baseline schema or effects",
        )
        deployment = json.loads(
            self.kubectl("get", "deployment", "opspilot-api", "-o", "json")
        )
        image = deployment["spec"]["template"]["spec"]["containers"][0]["image"]
        checksum = deployment["spec"]["template"]["metadata"]["annotations"][
            "checksum/config"
        ]
        docker_image = json.loads(self.docker.run("image", "inspect", image))[0]
        require(
            DIGEST.fullmatch(docker_image["Id"]) is not None,
            "Immutable local image identity required",
        )
        baseline_ids = self.image_identity(self.pods())
        worker_deployment = json.loads(
            self.kubectl("get", "deployment", "opspilot-worker", "-o", "json")
        )
        worker_checksum = worker_deployment["spec"]["template"]["metadata"][
            "annotations"
        ]["checksum/config"]
        baseline_worker_ids = self.image_identity(self.pods("worker"))
        repository = DesiredRepository(self.output / "desired-state", self.env)
        good = repository.commit(values, "Record synthetic local verified baseline")
        good_bytes = (repository.path / "values.json").read_bytes()
        bad = repository.commit(
            failed_values(values), "Rehearse invalid authentication configuration"
        )
        identity = {
            "source_sha256": self.freeze["sha256"],
            "local_image_reference": image,
            "local_image_config_id": docker_image["Id"],
            "pod_image_ids": baseline_ids,
            "worker_pod_image_ids": baseline_worker_ids,
            "baseline_commit": good,
            "failed_commit": bad,
            "baseline_values_sha256": hashlib.sha256(good_bytes).hexdigest(),
            "reviewed_previous_production_release": None,
            "identity_scope": (
                "Fresh local non-root image with observed Docker configuration "
                "and pod image IDs; not registry publication or human-reviewed release"
            ),
        }
        write(
            self.output / "rollback-plan.json",
            {
                "node_id": "N27",
                "frozen_at": datetime.now(UTC).isoformat(),
                "target_seconds": TARGET_SECONDS,
                "timer": (
                    "Confirmed failed rollout to reverted desired state plus "
                    "business/authorization/effect verification"
                ),
                "fault": (
                    "Same image, reversible authentication-disabled configuration; "
                    "old healthy replica may remain available"
                ),
                "baseline": identity,
                "migration_job": {
                    "uid": migration_job["metadata"]["uid"],
                    "succeeded": 1,
                    "completion_time": migration_job["status"].get("completionTime"),
                    "removed_before_rollout": True,
                },
                "schema_downgrade_authorized": False,
                "real_argo_sync": "not_run",
                "local_reconciler": "Explicit Helm reconciliation of local Git HEAD",
            },
        )
        self.observations["rollback_baseline"] = {
            **identity,
            "database": baseline,
            "bootstrap_removed": True,
        }
        print(
            "Applying an intentionally invalid local candidate from Git desired state.",
            flush=True,
        )
        self.deploy(repository.values(), "n27-failed-candidate.json")
        self.command(
            [
                *self.kube,
                "rollout",
                "status",
                "deployment/opspilot-api",
                "--timeout=25s",
            ],
            timeout=35,
            allow_failure=True,
        )
        rollout = json.loads(
            (self.output / f"{self.counter:03}-command.json").read_text()
        )
        require(
            rollout["exit_code"] != 0,
            "The invalid candidate unexpectedly completed rollout",
        )
        failed_deployment = json.loads(
            self.kubectl("get", "deployment", "opspilot-api", "-o", "json")
        )
        failed_checksum = failed_deployment["spec"]["template"]["metadata"][
            "annotations"
        ]["checksum/config"]
        require(
            failed_checksum != checksum,
            "Failed configuration did not change deployment template",
        )
        bad_pods = [
            p
            for p in self.pods()
            if p["metadata"].get("annotations", {}).get("checksum/config")
            == failed_checksum
        ]
        require(
            bool(bad_pods)
            and all(
                not any(
                    c.get("type") == "Ready" and c.get("status") == "True"
                    for c in p.get("status", {}).get("conditions", [])
                )
                for p in bad_pods
            ),
            "Failed candidate pods are not demonstrably unready",
        )
        failed_at = datetime.now(UTC).isoformat()
        started = time.monotonic()
        failure_record = {
            "confirmed_at": failed_at,
            "commit": bad,
            "rollout_exit_code": rollout["exit_code"],
            "configuration_checksum": failed_checksum,
            "pod_uids": [p["metadata"]["uid"] for p in bad_pods],
            "old_service_read_during_failed_rollout": context.request(
                "/api/orders/syn-order-000101", context.service_token
            )[0],
        }
        self.observations["failed_candidate"] = failure_record
        write(self.output / "failed-candidate.json", failure_record)
        print(
            "Reverting the owned local Git commit and reconciling its desired state.",
            flush=True,
        )
        reverted = repository.revert(bad)
        require(
            (repository.path / "values.json").read_bytes() == good_bytes,
            "Revert did not recover exact baseline desired bytes",
        )
        require(
            repository.command("remote") == "", "Owned repository must have no remote"
        )
        self.deploy(repository.values(), "n27-reverted-candidate.json")
        self.kubectl(
            "rollout",
            "status",
            "deployment/opspilot-api",
            "--timeout=120s",
            timeout=130,
        )
        restored = json.loads(
            self.kubectl("get", "deployment", "opspilot-api", "-o", "json")
        )
        require(
            deployment_restored(restored, image, checksum),
            "Restored deployment does not match current desired generation",
        )
        self.kubectl(
            "rollout",
            "status",
            "deployment/opspilot-worker",
            "--timeout=120s",
            timeout=130,
        )
        restored_worker = json.loads(
            self.kubectl("get", "deployment", "opspilot-worker", "-o", "json")
        )
        require(
            deployment_restored(restored_worker, image, worker_checksum),
            "Restored worker does not match current desired generation",
        )
        restored_worker_ids = self.image_identity(self.pods("worker"))
        require(
            restored_worker_ids == baseline_worker_ids,
            "Restored worker image identity changed",
        )
        restored_api_ids = self.image_identity(self.pods())
        require(
            restored_api_ids == baseline_ids,
            "Restored ready pod image identities changed",
        )
        require(
            json.loads(self.docker.run("image", "inspect", image))[0]["Id"]
            == docker_image["Id"],
            "Baseline image tag was rebound",
        )
        if context.api_forward.poll() is None:
            context.api_forward.terminate()
            context.api_forward.wait(timeout=5)
        self.forward("opspilot-api", context.api_port, 8000)
        smoke = self.smoke(context)
        after = self.database_snapshot()
        require(
            after == baseline,
            "Application rollback changed persisted business facts or schema",
        )
        require(self.no_bootstrap_job(), "Rollback recreated initialization")
        elapsed = time.monotonic() - started
        self.observations["rollback"] = {
            "status": "passed" if elapsed <= TARGET_SECONDS else "failed",
            "seconds": elapsed,
            "target_seconds": TARGET_SECONDS,
            "failure_confirmed_at": failed_at,
            "verified_at": datetime.now(UTC).isoformat(),
            "baseline_commit": good,
            "failed_commit": bad,
            "revert_commit": reverted,
            "reverted_values_match_baseline": True,
            "local_git_log": repository.command(
                "log", "--format=%H %s", "-3"
            ).splitlines(),
            "recovered_generation": restored["metadata"]["generation"],
            "recovered_worker_generation": restored_worker["metadata"]["generation"],
            "worker_pod_image_ids": restored_worker_ids,
            "pod_image_ids": restored_api_ids,
            "worker_image_ids_match": True,
            "image_ids_match": True,
            "schema_unchanged": True,
            "business_digests_unchanged": True,
            "bootstrap_not_recreated": True,
            "smoke": smoke,
            "database_after": after,
            "database_reversal": "not_performed",
            "managed_argo_reconciliation": "not_run",
            "scope": (
                "Local config rollback on one current-source image; not an older "
                "application image compatibility proof, reviewed production digest "
                "or cloud rollback"
            ),
        }
        require(
            elapsed <= TARGET_SECONDS, "Local recovery exceeded its declared target"
        )
        return True


def interrupt(signum: int, frame: FrameType | None) -> None:
    raise KeyboardInterrupt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        output = output_directory(args.output)
    except (ValueError, OSError):
        print("Use a fresh qa/n27-rollback-* directory; prior evidence is preserved.")
        return 3
    proof = RollbackRehearsal(output)
    failure = None
    previous = signal.signal(signal.SIGTERM, interrupt)
    try:
        proof.run()
    except (Exception, KeyboardInterrupt) as error:
        failure = type(error).__name__
        if proof.cluster_started:
            for target in ("pods", "events"):
                with suppress(Exception):
                    proof.kubectl("get", target, "-o", "json")
    finally:
        signal.signal(signal.SIGTERM, previous)
        try:
            proof.cleanup()
        except Exception as error:
            proof.observations["cleanup"] = {
                "status": "failed",
                "error_class": type(error).__name__,
            }
            failure = failure or "OwnedCleanupFailure"
        write(
            output / "summary.json",
            {
                "node_id": "N27",
                "timestamp": datetime.now(UTC).isoformat(),
                "status": "failed" if failure else "passed",
                "failure_type": failure,
                "source_sha256": proof.freeze.get("sha256"),
                "observations": proof.observations,
                "owner_acceptance": None,
                "genuine_human_review": None,
                "cloud_argo_rollback": "not_run",
                "paid_model_calls": 0,
                "remote_git_writes": 0,
            },
        )
    print(
        "N27 local rollback "
        + (
            "failed; raw diagnostics retained."
            if failure
            else "passed; owned cluster removed."
        ),
        flush=True,
    )
    return 1 if failure else 0


if __name__ == "__main__":
    raise SystemExit(main())
