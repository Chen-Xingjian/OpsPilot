"""Bounded local kind rehearsal with explicit ownership and disposable credentials."""

import argparse
import base64
import hashlib
import http.client
import json
import os
import secrets
import signal
import socket
import ssl
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from scripts.container_gateway import gateway

from app.db.local import IMAGE, LocalDocker

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "qa/n20-tools/bin"
NODE = (
    "kindest/node:v1.36.4@"
    "sha256:099e049362a1526b2db71494e1947aae99bd16290d7c895f2b7ea312e3cbfaed"
)
Record = dict[str, Any]
HOST_VARIABLE = "OPSPILOT_N20_DATABASE_HOST"


@dataclass
class BusinessContext:
    """Ephemeral owned-baseline capabilities; credentials are never report fields."""

    request: Callable[..., tuple[int, Any]] = field(repr=False)
    values: Record
    service_token: str = field(repr=False)
    service_csrf: str = field(repr=False)
    analyst_token: str = field(repr=False)
    api_forward: subprocess.Popen[bytes] = field(repr=False)
    api_port: int
    run_id: str
    proposal: Record = field(repr=False)


def require(condition: bool, message: str) -> None:
    """Retain test oracles even when Python optimization is enabled."""
    if not condition:
        raise ValueError(message)


def write(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def fingerprint() -> Record:
    paths = subprocess.check_output(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT,
        text=True,
    ).splitlines()
    files = {
        p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest()
        for p in sorted(set(paths))
        if (ROOT / p).is_file()
    }
    return {
        "sha256": hashlib.sha256(
            json.dumps(files, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
        "files": files,
    }


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for(check: Callable[[], bool], description: str, timeout: float = 120) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(1)
    raise TimeoutError(description)


class Rehearsal:
    def __init__(self, output: Path) -> None:
        self.output = output
        self.identity = uuid.uuid4().hex
        self.cluster = "opspilot-n20-" + self.identity[:12]
        self.namespace = "opspilot-n20-" + self.identity[:8]
        self.dbname = "opspilot_n20_" + self.identity
        self.docker = LocalDocker.resolve()
        self.env = {
            k: v
            for k, v in self.docker.environment.items()
            if not k.startswith(
                ("AWS_", "OPSPILOT_", "KUBE", "LANGSMITH_", "LANGCHAIN_", "OTEL_")
            )
        }
        self.env.update(
            DOCKER_HOST=self.docker.endpoint, KIND_EXPERIMENTAL_PROVIDER="docker"
        )
        self.kubeconfig = output / "owned-kubeconfig"
        self.env["KUBECONFIG"] = str(self.kubeconfig)
        self.kube = [
            "kubectl",
            "--kubeconfig",
            str(self.kubeconfig),
            "--context",
            "kind-" + self.cluster,
            "--namespace",
            self.namespace,
            "--request-timeout=15s",
        ]
        self.counter = 0
        self.children: list[subprocess.Popen[bytes]] = []
        self.cluster_started = False
        self.observations: Record = {}
        self.redactions: list[str] = []
        self.before_containers: set[str] = set()
        self.freeze: Record = {}

    def command(
        self,
        args: list[str],
        *,
        data: str | None = None,
        timeout: int = 120,
        allow_failure: bool = False,
        record: bool = True,
    ) -> str:
        self.counter += 1
        prefix = f"{self.counter:03}"
        start = time.monotonic()
        process = subprocess.Popen(
            args,
            stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
            cwd=ROOT,
            env=self.env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        failure: BaseException | None = None
        stdout, stderr = "", ""
        try:
            stdout, stderr = process.communicate(data, timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as error:
            failure = error
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGTERM)
            try:
                stdout, stderr = process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                with suppress(ProcessLookupError, PermissionError):
                    os.killpg(process.pid, signal.SIGKILL)
                try:
                    stdout, stderr = process.communicate(timeout=2)
                except subprocess.TimeoutExpired:
                    # Detached descendants can retain pipe handles. Do not block
                    # forever or treat their partial output as completed evidence.
                    if process.stdout is not None:
                        process.stdout.close()
                    if process.stderr is not None:
                        process.stderr.close()
                    with suppress(subprocess.TimeoutExpired):
                        process.wait(timeout=2)
        output = stdout + stderr
        for value in self.redactions:
            output = output.replace(value, "<redacted>")
        if record:
            (self.output / f"{prefix}-command.log").write_text(output)
            write(
                self.output / f"{prefix}-command.json",
                {
                    "args": args,
                    "exit_code": process.returncode,
                    "seconds": round(time.monotonic() - start, 3),
                    "stdin_recorded": False,
                    "timeout_or_interrupt": type(failure).__name__ if failure else None,
                    "child_reaped": process.poll() is not None,
                },
            )
        if failure is not None:
            raise RuntimeError(f"Command {prefix} did not complete") from None
        if process.returncode and not allow_failure:
            raise RuntimeError(
                f"Command {prefix} failed with exit {process.returncode}"
            )
        return stdout

    def kubectl(
        self,
        *args: str,
        data: str | None = None,
        timeout: int = 120,
        record: bool = True,
    ) -> str:
        return self.command(
            [*self.kube, *args], data=data, timeout=timeout, record=record
        )

    def secret(self, name: str, values: dict[str, str]) -> None:
        self.redactions.extend(values.values())
        self.kubectl(
            "apply",
            "-f",
            "-",
            data=json.dumps(
                {
                    "apiVersion": "v1",
                    "kind": "Secret",
                    "metadata": {
                        "name": name,
                        "namespace": self.namespace,
                        "labels": {"opspilot.owner": self.identity},
                    },
                    "type": "Opaque",
                    "data": {
                        k: base64.b64encode(v.encode()).decode()
                        for k, v in values.items()
                    },
                }
            ),
        )

    def db(self, sql: str) -> str:
        return self.kubectl(
            "exec",
            "-i",
            "deployment/opspilot-db",
            "--",
            "psql",
            "-U",
            "postgres",
            "-d",
            self.dbname,
            "-v",
            "ON_ERROR_STOP=1",
            "-At",
            "-f",
            "-",
            data=sql,
            record=False,
        )

    def deploy(self, values: Record, filename: str) -> None:
        path = self.output / filename
        write(path, values)
        rendered = self.command(
            [
                str(TOOLS / "helm"),
                "template",
                "opspilot",
                "infra/helm/opspilot",
                "--namespace",
                self.namespace,
                "-f",
                str(path),
            ]
        )
        (self.output / (filename + ".rendered.yaml")).write_text(rendered)
        self.command(
            [
                str(TOOLS / "helm"),
                "upgrade",
                "--install",
                "opspilot",
                "infra/helm/opspilot",
                "--kubeconfig",
                str(self.kubeconfig),
                "--kube-context",
                "kind-" + self.cluster,
                "--namespace",
                self.namespace,
                "-f",
                str(path),
                "--timeout",
                "180s",
            ]
        )

    def forward(self, service: str, local: int, remote: int) -> subprocess.Popen[bytes]:
        log = (self.output / f"port-forward-{service}-{len(self.children)}.log").open(
            "wb"
        )
        process = subprocess.Popen(
            [
                *self.kube,
                "port-forward",
                "--address=127.0.0.1",
                f"service/{service}",
                f"{local}:{remote}",
            ],
            env=self.env,
            cwd=ROOT,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        log.close()
        self.children.append(process)

        def connected() -> bool:
            if process.poll() is not None:
                raise RuntimeError("Owned port-forward stopped")
            with socket.socket() as sock:
                sock.settimeout(0.3)
                return sock.connect_ex(("127.0.0.1", local)) == 0

        wait_for(connected, "Port-forward readiness", 30)
        return process

    def ready(self, deployment: str) -> bool:
        raw = json.loads(
            self.kubectl("get", "deployment", deployment, "-o", "json", record=False)
        )
        return bool(raw.get("status", {}).get("readyReplicas", 0) >= 1)

    def after_business(self, context: BusinessContext) -> bool:
        """Optional bounded extension; False preserves the original local rehearsal."""
        return False

    def run(self) -> None:
        self.freeze = fingerprint()
        write(self.output / "source-freeze.json", self.freeze)
        self.before_containers = set(
            self.docker.run("ps", "-aq", "--no-trunc").splitlines()
        )
        write(self.output / "baseline-containers.json", sorted(self.before_containers))
        clusters = self.command([str(TOOLS / "kind"), "get", "clusters"]).splitlines()
        if self.cluster in clusters or self.kubeconfig.exists():
            raise ValueError("Fresh owned cluster required")
        print("Building current-source application and static web images.", flush=True)
        backend = "opspilot-n20-api:" + self.identity
        web = "opspilot-n20-web:" + self.identity
        for tag, dockerfile in (
            (backend, "backend/Dockerfile"),
            (web, "frontend/Dockerfile"),
        ):
            self.command(
                [
                    "docker",
                    "--host",
                    self.docker.endpoint,
                    "build",
                    "--platform=linux/arm64",
                    "--label",
                    "org.opencontainers.image.revision=" + self.freeze["sha256"],
                    "-f",
                    dockerfile,
                    "-t",
                    tag,
                    ".",
                ],
                timeout=600,
            )
        images = {
            name: json.loads(self.docker.run("image", "inspect", tag))[0]
            for name, tag in (("backend", backend), ("web", web))
        }
        for info in images.values():
            if info["Config"]["User"] in ("", "0", "root", "0:0"):
                raise ValueError("Root application image rejected")
        write(
            self.output / "images.json",
            {
                name: {
                    "id": i["Id"],
                    "user": i["Config"]["User"],
                    "architecture": i["Architecture"],
                    "size": i["Size"],
                    "tags": i["RepoTags"],
                    "source_sha256": i["Config"]["Labels"][
                        "org.opencontainers.image.revision"
                    ],
                }
                for name, i in images.items()
            },
        )
        self.observations["images"] = "passed"
        print("Creating one isolated local Kubernetes cluster.", flush=True)
        kind_config = self.output / "kind.json"
        write(
            kind_config,
            {
                "kind": "Cluster",
                "apiVersion": "kind.x-k8s.io/v1alpha4",
                "networking": {"apiServerAddress": "127.0.0.1"},
                "nodes": [{"role": "control-plane", "image": NODE}],
            },
        )
        self.cluster_started = True
        self.command(
            [
                str(TOOLS / "kind"),
                "create",
                "cluster",
                "--name",
                self.cluster,
                "--kubeconfig",
                str(self.kubeconfig),
                "--config",
                str(kind_config),
                "--wait",
                "120s",
                "--retain",
            ],
            timeout=480,
        )
        self.kubeconfig.chmod(0o600)
        self.command(
            [
                str(TOOLS / "kind"),
                "load",
                "docker-image",
                "--name",
                self.cluster,
                backend,
                web,
            ],
            timeout=360,
        )
        self.kubectl("create", "namespace", self.namespace)
        self.kubectl(
            "label", "namespace", self.namespace, "opspilot.owner=" + self.identity
        )
        self.kubectl("get", "storageclass", "standard", "-o", "json")
        owner = secrets.token_hex(32)
        admin_pw, app_pw, reader_pw = (secrets.token_urlsafe(32) for _ in range(3))
        service_token, analyst_token = (secrets.token_urlsafe(32) for _ in range(2))
        service_csrf, analyst_csrf = (
            hashlib.sha256(("csrf:" + v).encode()).hexdigest()
            for v in (service_token, analyst_token)
        )
        host = "opspilot-db"

        def url(user: str, password: str) -> str:
            return f"postgresql+psycopg://{user}:{password}@{host}:5432/{self.dbname}"

        self.secret("opspilot-owner", {"owner-token": owner})
        self.secret("opspilot-db", {"POSTGRES_PASSWORD": admin_pw})
        self.secret(
            "opspilot-runtime",
            {
                "OPSPILOT_DATABASE_URL": url("opspilot_app", app_pw),
                "OPSPILOT_ANALYTICS_DATABASE_URL": url("opspilot_reader", reader_pw),
            },
        )
        self.secret(
            "opspilot-bootstrap",
            {
                "OPSPILOT_BOOTSTRAP_DATABASE_URL": url("postgres", admin_pw),
                "OPSPILOT_DATABASE_URL": url("opspilot_app", app_pw),
                "OPSPILOT_ANALYTICS_DATABASE_URL": url("opspilot_reader", reader_pw),
                "service-token": service_token,
                "service-csrf": service_csrf,
                "analyst-token": analyst_token,
                "analyst-csrf": analyst_csrf,
            },
        )
        with tempfile.TemporaryDirectory(prefix="opspilot-n20-tls-") as directory:
            temp = Path(directory)
            cert, key = temp / "tls.crt", temp / "tls.key"
            self.command(
                [
                    "openssl",
                    "req",
                    "-x509",
                    "-newkey",
                    "rsa:2048",
                    "-nodes",
                    "-days",
                    "1",
                    "-subj",
                    "/CN=127.0.0.1",
                    "-addext",
                    "subjectAltName=IP:127.0.0.1,DNS:opspilot-api",
                    "-keyout",
                    str(key),
                    "-out",
                    str(cert),
                ]
            )
            key.chmod(0o600)
            self.secret(
                "opspilot-tls",
                {"tls.crt": cert.read_text(), "tls.key": key.read_text()},
            )
            port, api_port, web_port = free_port(), free_port(), free_port()
            origin = f"https://127.0.0.1:{port}"
            values: Record = {
                "profile": "n20-local",
                "images": {
                    "backend": {"repository": "opspilot-n20-api", "tag": self.identity},
                    "web": {"repository": "opspilot-n20-web", "tag": self.identity},
                    "pullPolicy": "Never",
                },
                "database": {
                    "enabled": True,
                    "name": self.dbname,
                    "image": IMAGE,
                    "storage": "1Gi",
                    "storageClass": "standard",
                },
                "api": {"enabled": False},
                "worker": {"enabled": False},
                "web": {"enabled": False},
                "bootstrap": {"enabled": False},
                "runtime": {
                    "origin": origin,
                    "environment": {
                        "OPSPILOT_AUTH_ENABLED": "true",
                        "OPSPILOT_COGNITO_ISSUER": "https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_Synthetic",
                        "OPSPILOT_COGNITO_DOMAIN": "https://synthetic.auth.ap-southeast-1.amazoncognito.com",
                        "OPSPILOT_COGNITO_CLIENT_ID": "syntheticclient",
                    },
                },
                "ingress": {"enabled": False},
            }
            self.command(
                [
                    str(TOOLS / "helm"),
                    "lint",
                    "infra/helm/opspilot",
                    "--strict",
                    "--set",
                    "database.name=" + self.dbname,
                ]
            )
            self.deploy(values, "phase1-database.json")
            self.kubectl(
                "rollout",
                "status",
                "deployment/opspilot-db",
                "--timeout=180s",
                timeout=190,
            )
            if (
                self.db(
                    "SELECT count(*) FROM pg_tables WHERE schemaname='public';"
                ).strip()
                != "0"
            ):
                raise ValueError(
                    "Fresh owned database required before ownership marker"
                )
            self.db(
                f"COMMENT ON DATABASE {self.dbname} IS "
                f"'opspilot-n20:{hashlib.sha256(owner.encode()).hexdigest()}';"
            )
            values["bootstrap"]["enabled"] = True
            self.deploy(values, "phase2-bootstrap.json")
            self.kubectl(
                "wait",
                "--for=condition=complete",
                "job/opspilot-bootstrap",
                "--timeout=180s",
                timeout=190,
            )
            self.kubectl("logs", "job/opspilot-bootstrap")
            for component in ("api", "worker", "web"):
                values[component]["enabled"] = True
            self.deploy(values, "phase3-services.json")
            for name in ("api", "worker", "web"):
                self.kubectl(
                    "rollout",
                    "status",
                    "deployment/opspilot-" + name,
                    "--timeout=180s",
                    timeout=190,
                )
            self.observations["startup"] = "passed"
            api_forward = self.forward("opspilot-api", api_port, 8000)
            self.forward("opspilot-web", web_port, 8080)
            with gateway(cert, key, port, api_port, web_port):
                context = ssl.create_default_context(cafile=str(cert))

                def request(
                    path: str,
                    token: str | None = None,
                    method: str = "GET",
                    headers: dict[str, str] | None = None,
                ) -> tuple[int, Any]:
                    connection = http.client.HTTPSConnection(
                        "127.0.0.1", port, context=context, timeout=12
                    )
                    actual = {"Origin": origin, **(headers or {})}
                    if token:
                        actual["Cookie"] = "__Host-opspilot-session=" + token
                    try:
                        connection.request(method, path, headers=actual)
                        response = connection.getresponse()
                        body = response.read(2 * 1024 * 1024)
                        parsed = (
                            json.loads(body)
                            if response.getheader("Content-Type", "").startswith(
                                "application/json"
                            )
                            else body.decode()
                        )
                        audit = self.observations.setdefault("http_checks", [])
                        item = {
                            "method": method,
                            "route": path.partition("?")[0],
                            "status": response.status,
                        }
                        if isinstance(parsed, dict) and isinstance(
                            parsed.get("code"), str
                        ):
                            item["code"] = parsed["code"]
                        audit.append(item)
                        write(self.output / "http-statuses.json", audit)
                        return response.status, parsed
                    finally:
                        connection.close()

                print(
                    "Checking actual order, confirmed ticket "
                    "and restricted analytics services.",
                    flush=True,
                )
                require(
                    (request("/workbench")[0] == 200),
                    "Declared local rehearsal check 1 failed",
                )
                require(
                    (request("/api/orders/syn-order-000101")[0] == 401),
                    "Declared local rehearsal check 2 failed",
                )
                status, order = request("/api/orders/syn-order-000101", service_token)
                require(
                    (status == 200 and order["id"] == "syn-order-000101"),
                    "Declared local rehearsal check 3 failed",
                )
                require(
                    (request("/api/orders/syn-order-000101", analyst_token)[0] == 403),
                    "Declared local rehearsal check 4 failed",
                )
                status, admission = request(
                    "/api/agent/runs?"
                    + urlencode(
                        {
                            "order_id": "syn-order-000101",
                            "q": "Why is my delivery delayed?",
                            "request_key": "n20-owned-run",
                        }
                    ),
                    service_token,
                    "POST",
                    {"X-CSRF-Token": service_csrf},
                )
                require(
                    (status == 202),
                    "Declared local rehearsal check 5 failed",
                )
                run_id = admission["run_id"]
                wait_for(
                    lambda: (
                        request("/api/agent/runs/" + run_id, service_token)[1]["status"]
                        == "waiting_confirmation"
                    ),
                    "Actual worker preparation",
                )
                status, proposal = request(
                    "/api/agent/runs/"
                    + run_id
                    + "/draft?"
                    + urlencode(
                        {
                            "category": "delivery_follow_up",
                            "summary": "Review the synthetic delayed delivery.",
                        }
                    ),
                    service_token,
                    "POST",
                    {"X-CSRF-Token": service_csrf},
                )
                require(
                    (
                        status == 200
                        and self.db("SELECT count(*) FROM tickets;").strip() == "0"
                    ),
                    "Declared local rehearsal check 6 failed",
                )
                status, _ = request(
                    "/api/agent/runs/"
                    + run_id
                    + "/confirm?"
                    + urlencode(
                        {
                            "draft_id": proposal["draft_id"],
                            "payload_hash": proposal["payload_hash"],
                        }
                    ),
                    service_token,
                    "POST",
                    {
                        "X-CSRF-Token": service_csrf,
                        "X-Confirmation-Token": proposal["confirmation_token"],
                        "X-Idempotency-Key": "n20-confirmed-effect",
                    },
                )
                require(
                    (status == 202),
                    "Declared local rehearsal check 7 failed",
                )
                wait_for(
                    lambda: (
                        request("/api/agent/runs/" + run_id + "/action", service_token)[
                            1
                        ]["status"]
                        == "committed"
                    ),
                    "Actual worker commit",
                )
                require(
                    (self.db("SELECT count(*) FROM tickets;").strip() == "1"),
                    "Declared local rehearsal check 8 failed",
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
                    "/api/analytics/service-metrics?" + urlencode(params), analyst_token
                )
                require(
                    (
                        status == 200
                        and metrics["baseline"]["eligible_orders"] == 114
                        and metrics["current"]["eligible_orders"] == 206
                    ),
                    "Declared local rehearsal check 9 failed",
                )
                self.observations["business"] = {
                    "status": "passed",
                    "unauthenticated": 401,
                    "analyst_raw_order": 403,
                    "ticket_count": 1,
                    "analytical_denominators": [114, 206],
                    "identity_provider": "not_called_seeded_server_sessions_only",
                }
                if self.after_business(
                    BusinessContext(
                        request=request,
                        values=values,
                        service_token=service_token,
                        service_csrf=service_csrf,
                        analyst_token=analyst_token,
                        api_forward=api_forward,
                        api_port=api_port,
                        run_id=run_id,
                        proposal=proposal,
                    )
                ):
                    self.observations["source_matches_freeze"] = (
                        fingerprint() == self.freeze
                    )
                    require(
                        self.observations["source_matches_freeze"],
                        "Source changed during extended rehearsal",
                    )
                    return
                print(
                    "Inducing an owned database outage, "
                    "then checking readiness recovery.",
                    flush=True,
                )
                self.kubectl("scale", "deployment/opspilot-db", "--replicas=0")
                wait_for(
                    lambda: (
                        not self.ready("opspilot-api")
                        and not self.ready("opspilot-worker")
                    ),
                    "Dependency-aware readiness failure",
                    90,
                )
                require(
                    (request("/api/health")[0] == 200),
                    "Declared local rehearsal check 10 failed",
                )
                require(
                    (request("/api/ready")[0] == 503),
                    "Declared local rehearsal check 11 failed",
                )
                self.kubectl("get", "pods", "-o", "json")
                self.kubectl("scale", "deployment/opspilot-db", "--replicas=1")
                self.kubectl(
                    "rollout",
                    "status",
                    "deployment/opspilot-db",
                    "--timeout=120s",
                    timeout=130,
                )
                wait_for(
                    lambda: (
                        self.ready("opspilot-api") and self.ready("opspilot-worker")
                    ),
                    "Dependency recovery",
                    120,
                )
                require(
                    (
                        request("/api/ready")[0] == 200
                        and self.db("SELECT count(*) FROM tickets;").strip() == "1"
                    ),
                    "Declared local rehearsal check 12 failed",
                )
                self.observations["database_outage"] = {
                    "status": "passed",
                    "readiness_failed": True,
                    "liveness_remained": True,
                    "recovered_ticket_count": 1,
                }
                print(
                    "Checking failed candidate rollout and a real image update.",
                    flush=True,
                )
                self.kubectl(
                    "set",
                    "env",
                    "deployment/opspilot-api",
                    f"{HOST_VARIABLE}=invalid-host",
                )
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
                failed_command = json.loads(
                    (self.output / f"{self.counter:03}-command.json").read_text()
                )
                require(
                    failed_command["exit_code"] != 0,
                    "Invalid configuration must not finish rollout",
                )
                pods = json.loads(
                    self.kubectl(
                        "get",
                        "pods",
                        "-l",
                        "app.kubernetes.io/name=opspilot-api",
                        "-o",
                        "json",
                    )
                )["items"]
                bad_pods = [
                    p
                    for p in pods
                    if any(
                        e.get("name") == HOST_VARIABLE
                        and e.get("value") == "invalid-host"
                        for c in p["spec"]["containers"]
                        for e in c.get("env", [])
                    )
                ]
                require(
                    bool(bad_pods)
                    and all(
                        not any(
                            c["type"] == "Ready" and c["status"] == "True"
                            for c in p.get("status", {}).get("conditions", [])
                        )
                        for p in bad_pods
                    ),
                    "Invalid candidate pods must remain unready",
                )
                rollout = json.loads(
                    self.kubectl("get", "deployment", "opspilot-api", "-o", "json")
                )
                require(
                    (
                        rollout.get("status", {}).get("updatedReplicas", 0) >= 1
                        and rollout.get("status", {}).get("availableReplicas", 0) >= 1
                        and rollout.get("status", {}).get("readyReplicas", 0)
                        < rollout["spec"]["replicas"] + 1
                    ),
                    "Declared local rehearsal check 13 failed",
                )
                require(
                    (request("/api/orders/syn-order-000101", service_token)[0] == 200),
                    "Declared local rehearsal check 14 failed",
                )
                self.kubectl("rollout", "undo", "deployment/opspilot-api")
                self.kubectl(
                    "rollout",
                    "status",
                    "deployment/opspilot-api",
                    "--timeout=120s",
                    timeout=130,
                )
                updated = backend + "-update"
                with tempfile.TemporaryDirectory(prefix="opspilot-n20-rollout-") as d:
                    file = Path(d) / "Dockerfile"
                    file.write_text(
                        "FROM "
                        + backend
                        + '\nLABEL org.opspilot.rehearsal.rollout="second-image"\n'
                    )
                    self.command(
                        [
                            "docker",
                            "--host",
                            self.docker.endpoint,
                            "build",
                            "--platform=linux/arm64",
                            "-t",
                            updated,
                            "-f",
                            str(file),
                            d,
                        ],
                        timeout=120,
                    )
                self.command(
                    [
                        str(TOOLS / "kind"),
                        "load",
                        "docker-image",
                        "--name",
                        self.cluster,
                        updated,
                    ],
                    timeout=180,
                )
                before = self.kubectl(
                    "get",
                    "pods",
                    "-l",
                    "app.kubernetes.io/name=opspilot-api",
                    "-o",
                    "json",
                )
                self.kubectl(
                    "set", "image", "deployment/opspilot-api", "api=" + updated
                )
                self.kubectl(
                    "rollout",
                    "status",
                    "deployment/opspilot-api",
                    "--timeout=120s",
                    timeout=130,
                )
                after = self.kubectl(
                    "get",
                    "pods",
                    "-l",
                    "app.kubernetes.io/name=opspilot-api",
                    "-o",
                    "json",
                )
                require(
                    (
                        {p["metadata"]["uid"] for p in json.loads(before)["items"]}
                        != {p["metadata"]["uid"] for p in json.loads(after)["items"]}
                    ),
                    "Declared local rehearsal check 15 failed",
                )
                if api_forward.poll() is None:
                    api_forward.terminate()
                    api_forward.wait(timeout=5)
                self.forward("opspilot-api", api_port, 8000)
                require(
                    (
                        request("/api/orders/syn-order-000101", service_token)[0] == 200
                        and self.db("SELECT count(*) FROM tickets;").strip() == "1"
                    ),
                    "Declared local rehearsal check 16 failed",
                )
                self.observations["rollout"] = {
                    "status": "passed",
                    "failed_configuration_not_promoted": True,
                    "new_image": updated,
                    "image_id": json.loads(
                        self.docker.run("image", "inspect", updated)
                    )[0]["Id"],
                    "business_and_data_preserved": True,
                    "zero_downtime": "not_claimed_port_forward_reopened",
                    "update_scope": (
                        "Distinct image configuration digest with identical "
                        "application bytes; no schema migration"
                    ),
                }
            self.kubectl(
                "get", "deployments,pods,services,endpointslices,pvc", "-o", "json"
            )
        self.observations["source_matches_freeze"] = fingerprint() == self.freeze
        if not self.observations["source_matches_freeze"]:
            raise ValueError("Source changed during rehearsal")

    def cleanup(self) -> None:
        for process in self.children:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=5)
        if self.cluster_started:
            containers = self.docker.run(
                "ps",
                "-aq",
                "--no-trunc",
                "--filter",
                "label=io.x-k8s.kind.cluster=" + self.cluster,
            ).splitlines()
            if set(containers) & self.before_containers:
                raise ValueError("Refusing cleanup of pre-existing container")
            self.command(
                [
                    str(TOOLS / "kind"),
                    "delete",
                    "cluster",
                    "--name",
                    self.cluster,
                    "--kubeconfig",
                    str(self.kubeconfig),
                ],
                timeout=120,
            )
            if self.docker.run(
                "ps", "-aq", "--filter", "label=io.x-k8s.kind.cluster=" + self.cluster
            ):
                raise RuntimeError("Owned cluster cleanup incomplete")
        after = set(self.docker.run("ps", "-aq", "--no-trunc").splitlines())
        self.observations["cleanup"] = {
            "owned_cluster_removed": True,
            "baseline_containers_preserved": self.before_containers <= after,
        }
        self.kubeconfig.unlink(missing_ok=True)
        if not self.before_containers <= after:
            raise RuntimeError("A baseline container is missing after cleanup")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    if not __debug__:
        parser.error("Optimized Python is not permitted for verification")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    output = (ROOT / args.output).resolve()
    if not output.is_relative_to(ROOT / "qa") or output.exists():
        parser.error(
            "Use a new directory under qa; existing results are never replaced"
        )
    output.mkdir(parents=True, mode=0o700)
    proof = Rehearsal(output)
    failure: str | None = None
    try:
        proof.run()
    except (Exception, KeyboardInterrupt) as error:
        failure = type(error).__name__ + ": " + str(error)
        for value in proof.redactions:
            failure = failure.replace(value, "<redacted>")
        if proof.cluster_started:
            for target in ("pods", "events"):
                with suppress(Exception):
                    proof.kubectl("get", target, "-o", "json")
    finally:
        try:
            proof.cleanup()
        except Exception as error:
            proof.observations["cleanup"] = {
                "status": "failed",
                "error_class": type(error).__name__,
            }
            failure = failure or "Owned cleanup failed"
        write(
            output / "summary.json",
            {
                "node": "N20",
                "timestamp": datetime.now(UTC).isoformat(),
                "status": "failed" if failure else "passed",
                "failure": failure,
                "source_sha256": proof.freeze.get("sha256"),
                "observations": proof.observations,
                "owner_acceptance": None,
                "genuine_human_review": None,
                "cloud_identity_and_ingress": "not_run",
            },
        )
    print(
        "N20 local rehearsal "
        + (
            "failed; retained diagnostics."
            if failure
            else "passed; owned cluster removed."
        ),
        flush=True,
    )
    return 1 if failure else 0


if __name__ == "__main__":
    raise SystemExit(main())
