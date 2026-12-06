"""Render real manifests and enforce deployment safety contracts offline."""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

# PyYAML is an untyped external parser; the deployment contracts below are asserted.
import yaml  # type: ignore[import-untyped]

ROOT = Path(__file__).resolve().parents[2]
HELM = ROOT / "qa/n20-tools/bin/helm"
CHART = ROOT / "infra/helm/opspilot"
DATABASE = "opspilot_n20_" + "1" * 32
UNTRUSTED_VALUE = "forbidden"


def render(
    overrides: dict[str, str] | None = None, *, applications: bool = True
) -> list[Any]:
    values = {"database.name": DATABASE}
    if applications:
        values.update(
            {
                "api.enabled": "true",
                "worker.enabled": "true",
                "web.enabled": "true",
                "bootstrap.enabled": "true",
                "images.backend.tag": "n20-test-immutable",
                "images.web.tag": "n20-test-immutable",
            }
        )
    values.update(overrides or {})
    command = [str(HELM), "template", "opspilot", str(CHART)]
    for key, value in values.items():
        command += ["--set", f"{key}={value}"]
    result = subprocess.run(
        command, cwd=ROOT, capture_output=True, text=True, timeout=15
    )
    if result.returncode:
        raise ValueError(result.stderr)
    return list(yaml.safe_load_all(result.stdout))


def indexed(objects: list[Any], kind: str) -> dict[str, Any]:
    return {obj["metadata"]["name"]: obj for obj in objects if obj["kind"] == kind}


def pod_specs(objects: list[Any]) -> dict[str, Any]:
    return {
        obj["metadata"]["name"]: obj["spec"]["template"]["spec"]
        for obj in objects
        if obj["kind"] in {"Deployment", "Job"}
    }


def test_database_phase_never_starts_business_or_bootstrap() -> None:
    objects = render(applications=False)
    assert set(pod_specs(objects)) == {"opspilot-db"}
    assert not indexed(objects, "Ingress")
    assert not indexed(objects, "Secret")
    assert not indexed(objects, "ClusterRole")


def test_runtime_has_no_bootstrap_credentials_or_session_tokens() -> None:
    pods = pod_specs(render())
    for name in ("opspilot-api", "opspilot-worker", "opspilot-web"):
        text = json.dumps(pods[name])
        assert "opspilot-bootstrap" not in text
        assert "BOOTSTRAP_DATABASE_URL" not in text
        assert "service-token" not in text
        assert "analyst-token" not in text
        assert "POSTGRES_PASSWORD" not in text
    bootstrap = pods["opspilot-bootstrap"]
    assert any(
        v.get("secret", {}).get("secretName") == "opspilot-owner"
        for v in bootstrap["volumes"]
    )
    mounted = next(v for v in bootstrap["volumes"] if v["name"] == "bootstrap")
    assert {x["key"] for x in mounted["secret"]["items"]} == {
        "service-token",
        "service-csrf",
        "analyst-token",
        "analyst-csrf",
    }


def test_all_workloads_have_nonroot_isolation_and_resource_bounds() -> None:
    for pod in pod_specs(render()).values():
        assert pod["automountServiceAccountToken"] is False
        assert pod["securityContext"]["runAsNonRoot"] is True
        assert pod["securityContext"]["runAsUser"] > 0
        assert pod["securityContext"]["seccompProfile"]["type"] == "RuntimeDefault"
        assert not any(key in pod for key in ("hostPID", "hostIPC", "hostNetwork"))
        assert not any("hostPath" in volume for volume in pod.get("volumes", []))
        for container in pod["containers"]:
            security = container["securityContext"]
            assert security["allowPrivilegeEscalation"] is False
            assert security["readOnlyRootFilesystem"] is True
            assert security["capabilities"]["drop"] == ["ALL"]
            expected_pull = (
                "IfNotPresent" if container["name"] == "database" else "Never"
            )
            assert container["imagePullPolicy"] == expected_pull
            for key in ("requests", "limits"):
                assert set(container["resources"][key]) == {"cpu", "memory"}


def test_database_survives_pod_replacement_and_is_not_publicly_exposed() -> None:
    objects = render()
    claims = indexed(objects, "PersistentVolumeClaim")
    assert claims["opspilot-db"]["spec"]["accessModes"] == ["ReadWriteOnce"]
    assert claims["opspilot-db"]["spec"]["resources"]["requests"]["storage"] == "1Gi"
    database = indexed(objects, "Deployment")["opspilot-db"]
    assert database["spec"]["strategy"]["type"] == "Recreate"
    volumes = database["spec"]["template"]["spec"]["volumes"]
    assert (
        next(v for v in volumes if v["name"] == "data")["persistentVolumeClaim"][
            "claimName"
        ]
        == "opspilot-db"
    )
    for service in indexed(objects, "Service").values():
        assert service["spec"]["type"] == "ClusterIP"
        assert not service["spec"].get("externalIPs")


def test_readiness_and_liveness_distinguish_dependency_loss() -> None:
    pods = pod_specs(render())
    api = pods["opspilot-api"]["containers"][0]
    assert api["readinessProbe"]["httpGet"] == {
        "path": "/api/ready",
        "port": "https",
        "scheme": "HTTPS",
    }
    assert api["livenessProbe"]["httpGet"]["path"] == "/api/health"
    worker = pods["opspilot-worker"]["containers"][0]
    assert worker["readinessProbe"]["exec"]["command"][-1] == "probe-worker"
    assert worker["livenessProbe"]["exec"]["command"][-2:] == [
        "probe-worker",
        "--liveness",
    ]
    for name in ("opspilot-api", "opspilot-worker"):
        assert any(
            v.get("secret", {}).get("secretName") == "opspilot-owner"
            for v in pods[name]["volumes"]
        )


def test_rollout_keeps_capacity_and_bootstrap_never_retries() -> None:
    objects = render()
    deployments = indexed(objects, "Deployment")
    for name in ("opspilot-api", "opspilot-worker", "opspilot-web"):
        strategy = deployments[name]["spec"]["strategy"]
        assert strategy["type"] == "RollingUpdate"
        assert strategy["rollingUpdate"]["maxUnavailable"] == 0
        assert strategy["rollingUpdate"]["maxSurge"] == 1
    job = indexed(objects, "Job")["opspilot-bootstrap"]
    assert job["spec"]["backoffLimit"] == 0
    assert 0 < job["spec"]["activeDeadlineSeconds"] <= 180
    assert job["spec"]["template"]["spec"]["restartPolicy"] == "Never"


@pytest.mark.parametrize(
    "overrides",
    [
        {"profile": "production"},
        {"database.name": "shared_production"},
        {"database.image": "pgvector/pgvector:latest"},
        {"runtime.origin": "http://127.0.0.1:8445"},
        {"runtime.origin": "https://public.example:8445"},
        {"images.pullPolicy": "Always"},
        {"images.backend.tag": "latest"},
        {"images.web.tag": "latest"},
        {"runtime.environment.OPSPILOT_DATABASE_URL": "forbidden"},
        {"runtime.environment.OPSPILOT_COGNITO_CLIENT_SECRET": UNTRUSTED_VALUE},
        {"runtime.environment.OPSPILOT_N20_OWNER_TOKEN": "forbidden"},
        {"runtime.environment.OPSPILOT_CONTAINER_PROFILE": "bypass"},
        {"ingress.cloudDeploymentVerified": "true"},
        {"ingress.enabled": "true"},
    ],
)
def test_unsafe_or_incomplete_values_are_rejected(overrides: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        render(overrides)


def test_cloud_draft_requires_explicit_routing_inputs_and_keeps_mixed_backends() -> (
    None
):
    objects = render(
        {
            "ingress.enabled": "true",
            "ingress.className": "eks-auto-alb",
            "ingress.host": "opspilot.example.invalid",
            "ingress.certificateArn": (
                "arn:aws:acm:ap-southeast-1:000000000000:certificate/draft"
            ),
        }
    )
    ingress = indexed(objects, "Ingress")["opspilot"]
    assert ingress["spec"]["ingressClassName"] == "eks-auto-alb"
    paths = ingress["spec"]["rules"][0]["http"]["paths"]
    assert [(path["path"], path["backend"]["service"]["name"]) for path in paths] == [
        ("/api", "opspilot-api"),
        ("/", "opspilot-web"),
    ]
    services = indexed(objects, "Service")
    assert (
        services["opspilot-api"]["metadata"]["annotations"][
            "alb.ingress.kubernetes.io/backend-protocol"
        ]
        == "HTTPS"
    )
    assert (
        services["opspilot-web"]["metadata"]["annotations"][
            "alb.ingress.kubernetes.io/backend-protocol"
        ]
        == "HTTP"
    )
    assert not indexed(objects, "IngressClass")


def test_compose_renders_without_reading_private_env_or_exposing_nonloopback_ports(
    tmp_path: Path,
) -> None:
    import os

    environment = {"PATH": os.environ["PATH"]}
    sentinel_name = "UNREAD_PRIVATE_SENTINEL"
    environment.update(
        {
            "OPSPILOT_N20_COMPOSE_PROJECT": "opspilot-n20-config-test",
            "OPSPILOT_N20_DATABASE_NAME": DATABASE,
            "OPSPILOT_N20_BACKEND_IMAGE": "opspilot-api:n20-test",
            "OPSPILOT_N20_WEB_IMAGE": "opspilot-web:n20-test",
        }
    )
    for key in (
        "RUNTIME_ENV_FILE",
        "BOOTSTRAP_ENV_FILE",
        "OWNER_TOKEN_FILE",
        "DB_PASSWORD_FILE",
    ):
        path = tmp_path / key.lower()
        path.write_text(f"{sentinel_name}=private-value\n")
        environment["OPSPILOT_N20_" + key] = str(path)
    for key in ("BOOTSTRAP_TOKEN_DIR", "TLS_DIR"):
        path = tmp_path / key.lower()
        path.mkdir()
        environment["OPSPILOT_N20_" + key] = str(path)
    result = subprocess.run(
        [
            "docker",
            "compose",
            "--file",
            str(ROOT / "compose.yaml"),
            "--profile",
            "n20-local",
            "config",
            "--no-env-resolution",
            "--format",
            "json",
        ],
        capture_output=True,
        text=True,
        timeout=15,
        env=environment,
        cwd=ROOT,
    )
    assert result.returncode == 0, result.stderr
    assert sentinel_name not in result.stdout
    services = json.loads(result.stdout)["services"]
    assert not services["db"].get("ports")
    for name in ("api", "web"):
        assert {p["host_ip"] for p in services[name]["ports"]} == {"127.0.0.1"}
    for name in ("api", "worker", "web", "bootstrap", "db"):
        service = services[name]
        assert service["user"].split(":")[0] != "0"
        assert service["read_only"] is True
        assert service["cap_drop"] == ["ALL"]
        assert int(service["mem_limit"]) > 0
        assert float(service["cpus"]) > 0
    for name in ("api", "worker"):
        mounts = json.dumps(services[name]["volumes"])
        assert "bootstrap" not in mounts
        assert "owner-token" in mounts
