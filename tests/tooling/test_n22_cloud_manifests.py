"""Render the actual cloud and GitOps charts and reject unsafe inputs offline."""

import copy
import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]

ROOT = Path(__file__).resolve().parents[2]
HELM = ROOT / "qa/n20-tools/bin/helm"
CHART = ROOT / "infra/helm/opspilot-cloud"
CONTROL = ROOT / "infra/gitops/control"


def cloud_values() -> dict[str, Any]:
    """Synthetic rendering inputs, never a selected account or release approval."""
    account = "111122223333"
    deployment = "opspilot-demo-render"
    return {
        "deploymentId": deployment,
        "accountId": account,
        "nodePool": deployment,
        "release": {"sourceCommit": "a" * 40, "platform": "linux/amd64"},
        "images": {
            "backend": {
                "repository": (
                    f"{account}.dkr.ecr.ap-southeast-1.amazonaws.com/opspilot-api"
                ),
                "digest": "sha256:" + "b" * 64,
            },
            "web": {
                "repository": (
                    f"{account}.dkr.ecr.ap-southeast-1.amazonaws.com/opspilot-web"
                ),
                "digest": "sha256:" + "c" * 64,
            },
        },
        "database": {
            "host": "opspilot-demo-render.abc123.ap-southeast-1.rds.amazonaws.com",
            "name": "opspilot",
        },
        "secretArns": {
            role: (
                f"arn:aws:secretsmanager:ap-southeast-1:{account}:"
                f"secret:/{deployment}/application/{role}-Ab12Cd"
            )
            for role in ("api", "worker")
        },
        "auth": {
            "origin": "https://opspilot.example.test",
            "issuer": "https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_Render",
            "clientId": "renderonlypublicclient",
            "domain": "https://render-only.auth.ap-southeast-1.amazoncognito.com",
        },
        "tls": {f"{role}SecretName": f"opspilot-{role}-tls" for role in ("api", "web")},
        "rdsCaConfigMap": "opspilot-rds-ca",
        "ingress": {
            "className": deployment,
            "host": "opspilot.example.test",
            "securityGroupId": "sg-0123456789abcdef0",
        },
        "network": {
            "dnsCIDR": "172.20.0.10/32",
            "albCIDRs": ["10.42.0.0/24", "10.42.1.0/24"],
            "rdsCIDRs": ["10.42.20.0/24", "10.42.21.0/24"],
            "apiHttpsCIDRs": ["10.42.10.20/32", "203.0.113.12/32"],
            "workerHttpsCIDRs": ["10.42.10.20/32"],
        },
    }


def control_values() -> dict[str, str]:
    return {
        "repositoryUrl": "https://github.com/render-only/opspilot.git",
        "deploymentCommit": "d" * 40,
        "imageSourceCommit": "a" * 40,
        "clusterArn": (
            "arn:aws:eks:ap-southeast-1:111122223333:cluster/opspilot-demo-render"
        ),
    }


def render(
    tmp_path: Path,
    values: dict[str, Any] | None,
    *,
    chart: Path = CHART,
    namespace: str = "opspilot",
) -> subprocess.CompletedProcess[str]:
    command = [
        str(HELM),
        "template",
        "opspilot-cloud",
        str(chart),
        "--namespace",
        namespace,
    ]
    if values is not None:
        path = tmp_path / "render-values.json"
        path.write_text(json.dumps(values), encoding="utf-8")
        command += ["--values", str(path)]
    return subprocess.run(command, cwd=ROOT, text=True, capture_output=True, timeout=20)


def objects(tmp_path: Path) -> list[dict[str, Any]]:
    result = render(tmp_path, cloud_values())
    assert result.returncode == 0, result.stderr
    return [obj for obj in yaml.safe_load_all(result.stdout) if obj]


def by_kind(items: list[dict[str, Any]], kind: str) -> dict[str, Any]:
    return {item["metadata"]["name"]: item for item in items if item["kind"] == kind}


def test_unconfigured_defaults_and_unapproved_namespace_fail(tmp_path: Path) -> None:
    assert render(tmp_path, None).returncode != 0
    assert render(tmp_path, cloud_values(), namespace="default").returncode != 0


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("release", "platform"), "linux/arm64"),
        (("release", "sourceCommit"), "main"),
        (("images", "backend", "digest"), "latest"),
        (("images", "web", "repository"), "nginx:latest"),
        (
            ("images", "backend", "repository"),
            "999999999999.dkr.ecr.ap-southeast-1.amazonaws.com/api",
        ),
        (("auth", "origin"), "https://attacker.example.test"),
        (("auth", "issuer"), "https://identity.example.test"),
        (("auth", "clientId"), "client?secret=leak"),
        (("deploymentId",), "arbitrary-name"),
        (("database", "name"), "another_database"),
        (("database", "host"), "other.abc123.ap-southeast-1.rds.amazonaws.com"),
        (("database", "host"), "127.0.0.1"),
        (("database", "host"), "db.example.test"),
        (("nodePool",), "different-pool"),
        (("ingress", "className"), "different-class"),
        (("ingress", "securityGroupId"), "default"),
        (("network", "apiHttpsCIDRs"), ["0.0.0.0/0"]),
        (("network", "apiHttpsCIDRs"), ["169.254.169.254/32"]),
        (("network", "apiHttpsCIDRs"), ["999.1.1.1/32"]),
        (("network", "workerHttpsCIDRs"), []),
        (("network", "rdsCIDRs"), ["203.0.113.1/32"]),
        (("network", "albCIDRs"), ["0.0.0.0/0"]),
        (("network", "dnsCIDR"), "172.20.0.0/16"),
        (("tls", "apiSecretName"), ""),
        (("rdsCaConfigMap",), ""),
        (("bootstrap",), {"enabled": True}),
        (("runtime",), {"OPSPILOT_DATABASE_URL": "untrusted"}),
    ],
)
def test_unsafe_cloud_values_are_rejected(
    tmp_path: Path, path: tuple[str, ...], value: Any
) -> None:
    values = cloud_values()
    target = values
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    assert render(tmp_path, values).returncode != 0


def test_role_secret_and_account_cannot_be_swapped(tmp_path: Path) -> None:
    for bad in (
        cloud_values()["secretArns"]["worker"],
        cloud_values()["secretArns"]["api"].replace("111122223333", "999999999999"),
        cloud_values()["secretArns"]["api"].replace("demo-render", "demo-other"),
    ):
        values = cloud_values()
        values["secretArns"]["api"] = bad
        assert render(tmp_path, values).returncode != 0


def test_workload_chart_cannot_create_database_bootstrap_or_privileged_resources(
    tmp_path: Path,
) -> None:
    items = objects(tmp_path)
    assert set(by_kind(items, "Deployment")) == {
        "opspilot-api",
        "opspilot-worker",
        "opspilot-web",
    }
    forbidden = {
        "Secret",
        "Job",
        "PersistentVolumeClaim",
        "Namespace",
        "Role",
        "RoleBinding",
        "ClusterRole",
        "ClusterRoleBinding",
        "IngressClass",
        "NodeClass",
    }
    assert not forbidden.intersection(item["kind"] for item in items)
    text = json.dumps(items)
    for field in (
        "OPSPILOT_DATABASE_URL",
        "OPSPILOT_AUTH_ENABLED",
        "OPSPILOT_CONTAINER_PROFILE",
        "POSTGRES_PASSWORD",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "service-token",
        "analyst-token",
        "local-seed",
    ):
        assert field not in text


def test_exact_artifacts_and_restricted_distinct_identity_are_rendered(
    tmp_path: Path,
) -> None:
    items = objects(tmp_path)
    deployments = by_kind(items, "Deployment")
    values = cloud_values()
    accounts = by_kind(items, "ServiceAccount")
    assert set(accounts) == {"opspilot-api", "opspilot-worker", "opspilot-web"}
    for name, deployment in deployments.items():
        pod = deployment["spec"]["template"]["spec"]
        assert pod["serviceAccountName"] == name
        assert pod["automountServiceAccountToken"] is False
        assert pod["enableServiceLinks"] is False
        assert pod["nodeSelector"]["kubernetes.io/arch"] == "amd64"
        assert pod["nodeSelector"]["opspilot.io/pool"] == values["nodePool"]
        assert pod["securityContext"]["runAsNonRoot"] is True
        assert pod["securityContext"]["seccompProfile"]["type"] == "RuntimeDefault"
        assert not any(key in pod for key in ("hostNetwork", "hostPID", "hostIPC"))
        container = pod["containers"][0]
        image = values["images"]["web" if name.endswith("web") else "backend"]
        assert container["image"] == image["repository"] + "@" + image["digest"]
        security = container["securityContext"]
        assert security["readOnlyRootFilesystem"] is True
        assert security["allowPrivilegeEscalation"] is False
        assert security["capabilities"]["drop"] == ["ALL"]
        assert set(container["resources"]) == {"limits", "requests"}
        assert all(not volume.get("hostPath") for volume in pod["volumes"])
        assert accounts[name]["automountServiceAccountToken"] is False
        assert (
            deployment["spec"]["template"]["metadata"]["annotations"][
                "opspilot.io/source-commit"
            ]
            == values["release"]["sourceCommit"]
        )


def test_native_pod_identity_and_credential_reference_contract(tmp_path: Path) -> None:
    items = objects(tmp_path)
    config = by_kind(items, "ConfigMap")["opspilot-cloud-runtime"]["data"]
    assert config["OPSPILOT_CLOUD_PROFILE"] == "n22-cloud"
    assert config["OPSPILOT_DEV_IDENTITY"] == "false"
    assert config["AWS_EC2_METADATA_DISABLED"] == "true"
    for role in ("api", "worker"):
        pod = by_kind(items, "Deployment")[f"opspilot-{role}"]["spec"]["template"][
            "spec"
        ]
        container = pod["containers"][0]
        assert container["command"] == ["python", "-m", "app.cloud", role]
        env = {item["name"]: item["value"] for item in container["env"]}
        assert env["OPSPILOT_CLOUD_ROLE"] == role
        assert env["OPSPILOT_CLOUD_SECRET_ARN"] == cloud_values()["secretArns"][role]
        assert not any("serviceAccountToken" in json.dumps(v) for v in pod["volumes"])
        mount = next(v for v in container["volumeMounts"] if v["name"] == "rds-ca")
        assert mount["mountPath"] == "/run/opspilot/rds-ca"
        assert mount["readOnly"] is True


def test_dependency_readiness_is_separate_from_worker_liveness(tmp_path: Path) -> None:
    deployments = by_kind(objects(tmp_path), "Deployment")
    for role in ("api", "worker"):
        container = deployments[f"opspilot-{role}"]["spec"]["template"]["spec"][
            "containers"
        ][0]
        assert container["readinessProbe"]["exec"]["command"][-1] == f"probe-{role}"
        assert container["startupProbe"]["failureThreshold"] == 18
    worker = deployments["opspilot-worker"]["spec"]["template"]["spec"]["containers"][0]
    assert worker["livenessProbe"]["exec"]["command"][-1] == "--liveness"
    api = deployments["opspilot-api"]["spec"]["template"]["spec"]["containers"][0]
    assert api["livenessProbe"]["httpGet"]["path"] == "/api/health"


def test_ingress_preserves_host_and_uses_https_for_both_targets(tmp_path: Path) -> None:
    items = objects(tmp_path)
    ingress = by_kind(items, "Ingress")["opspilot-cloud"]
    annotations = ingress["metadata"]["annotations"]
    assert annotations["alb.ingress.kubernetes.io/listen-ports"] == '[{"HTTPS":443}]'
    assert annotations["alb.ingress.kubernetes.io/backend-protocol"] == "HTTPS"
    assert annotations["alb.ingress.kubernetes.io/healthcheck-protocol"] == "HTTPS"
    assert annotations["alb.ingress.kubernetes.io/healthcheck-path"] == "/api/ready"
    assert (
        annotations["alb.ingress.kubernetes.io/security-groups"]
        == cloud_values()["ingress"]["securityGroupId"]
    )
    assert (
        annotations["alb.ingress.kubernetes.io/manage-backend-security-group-rules"]
        == "false"
    )
    assert (
        "routing.http.preserve_host_header.enabled=true"
        in annotations["alb.ingress.kubernetes.io/load-balancer-attributes"]
    )
    paths = ingress["spec"]["rules"][0]["http"]["paths"]
    assert [(p["path"], p["backend"]["service"]["port"]["number"]) for p in paths] == [
        ("/api", 8000),
        ("/", 8443),
    ]
    config = by_kind(items, "ConfigMap")["opspilot-cloud-web"]["data"]["nginx.conf"]
    assert "listen 8443 ssl;" in config
    assert "proxy_pass" not in config
    assert "location = /api/ready" in config
    assert "location ^~ /api/ { return 404; }" in config
    assert "access_log off;" in config


def test_default_deny_and_explicit_role_egress_with_no_web_egress(
    tmp_path: Path,
) -> None:
    policies = by_kind(objects(tmp_path), "NetworkPolicy")
    deny = policies["opspilot-cloud-default-deny"]["spec"]
    assert deny["policyTypes"] == ["Ingress", "Egress"]
    assert deny["ingress"] == [] and deny["egress"] == []
    assert "opspilot-cloud-web-egress" not in policies
    for role in ("api", "worker"):
        spec = policies[f"opspilot-cloud-{role}-egress"]["spec"]
        assert spec["podSelector"]["matchLabels"]["opspilot.io/role"] == role
        rules = spec["egress"]
        assert len(rules) == 4
        assert rules[0]["to"] == [
            {"ipBlock": {"cidr": cloud_values()["network"]["dnsCIDR"]}}
        ]
        assert rules[1] == {
            "to": [{"ipBlock": {"cidr": "169.254.170.23/32"}}],
            "ports": [{"protocol": "TCP", "port": 80}],
        }
        assert rules[2]["ports"] == [{"protocol": "TCP", "port": 5432}]
        assert rules[3]["ports"] == [{"protocol": "TCP", "port": 443}]
        assert [p["ipBlock"]["cidr"] for p in rules[3]["to"]] == cloud_values()[
            "network"
        ][f"{role}HttpsCIDRs"]
    assert "0.0.0.0/0" not in json.dumps(policies)
    assert "169.254.169.254" not in json.dumps(policies)
    assert not any("namespaceSelector" in json.dumps(p) for p in policies.values())


def test_platform_controller_prerequisite_is_outside_application_scope() -> None:
    path = ROOT / "infra/gitops/bootstrap/enable-network-policy.yaml"
    obj = yaml.safe_load(path.read_text())
    assert obj["metadata"] == {"name": "amazon-vpc-cni", "namespace": "kube-system"}
    assert obj["data"] == {"enable-network-policy-controller": "true"}


def test_gitops_is_exact_scope_without_autosync_prune_or_cluster_privileges(
    tmp_path: Path,
) -> None:
    result = render(tmp_path, control_values(), chart=CONTROL, namespace="argocd")
    assert result.returncode == 0, result.stderr
    items = list(yaml.safe_load_all(result.stdout))
    project = by_kind(items, "AppProject")["opspilot"]["spec"]
    assert project["sourceRepos"] == [control_values()["repositoryUrl"]]
    assert project["destinations"] == [
        {"server": control_values()["clusterArn"], "namespace": "opspilot"}
    ]
    assert project["clusterResourceWhitelist"] == []
    assert {p["kind"] for p in project["namespaceResourceWhitelist"]} == {
        "Deployment",
        "Service",
        "ServiceAccount",
        "ConfigMap",
        "Ingress",
        "NetworkPolicy",
    }
    assert "Secret" in {p["kind"] for p in project["namespaceResourceBlacklist"]}
    application = by_kind(items, "Application")["opspilot"]
    spec = application["spec"]
    assert spec["source"]["targetRevision"] == control_values()["deploymentCommit"]
    assert spec["source"]["targetRevision"] != control_values()["imageSourceCommit"]
    assert spec["source"]["helm"]["parameters"][0] == {
        "name": "release.sourceCommit",
        "value": control_values()["imageSourceCommit"],
        "forceString": True,
    }
    assert spec["source"]["path"] == "infra/helm/opspilot-cloud"
    assert spec["syncPolicy"] == {
        "syncOptions": ["CreateNamespace=false", "FailOnSharedResource=true"]
    }
    assert "finalizers" not in application["metadata"]
    assert "operation" not in application


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("repositoryUrl", "https://github.com/*/*"),
        (
            "repositoryUrl",
            "https://" + ":".join(("user", "password")) + "@github.com/owner/repo.git",
        ),
        ("deploymentCommit", "main"),
        ("imageSourceCommit", "latest"),
        ("clusterArn", "https://kubernetes.default.svc"),
        ("workloadNamespace", "kube-system"),
        ("project", "default"),
        ("argoNamespace", "opspilot"),
        ("automated", {"prune": True}),
    ],
)
def test_gitops_refuses_broad_mutable_or_privileged_targets(
    tmp_path: Path, key: str, value: Any
) -> None:
    values = copy.deepcopy(control_values())
    values[key] = value
    result = render(tmp_path, values, chart=CONTROL, namespace="argocd")
    assert result.returncode != 0


def test_gitops_defaults_and_unpopulated_workload_values_remain_fail_closed(
    tmp_path: Path,
) -> None:
    assert render(tmp_path, None, chart=CONTROL, namespace="argocd").returncode != 0
    unconfigured = yaml.safe_load(
        (ROOT / "infra/gitops/environments/demo.yaml").read_text()
    )
    assert render(tmp_path, unconfigured).returncode != 0


@pytest.mark.parametrize(
    "host",
    [
        "opspilot.local",
        "opspilot.localhost",
        "opspilot.123",
        "a" * 64 + ".example.test",
        "opspilot." + "a" * 64,
    ],
)
def test_chart_rejects_hosts_the_runtime_cannot_start(
    tmp_path: Path, host: str
) -> None:
    values = cloud_values()
    values["auth"]["origin"] = "https://" + host
    values["ingress"]["host"] = host
    assert render(tmp_path, values).returncode != 0


def test_rendered_config_satisfies_actual_cloud_runtime_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.cloud.config import POD_TOKEN, POD_URI, CloudConfig

    items = objects(tmp_path)
    config = by_kind(items, "ConfigMap")["opspilot-cloud-runtime"]["data"]
    deployments = by_kind(items, "Deployment")
    for key in tuple(os.environ):
        if key.startswith(("AWS_", "OPSPILOT_")):
            monkeypatch.delenv(key)
    for key, value in config.items():
        monkeypatch.setenv(key, value)
    # These two values are inserted by the actual EKS identity association.
    # This offline exercise supplies the documented strings, not credentials.
    monkeypatch.setenv("AWS_CONTAINER_CREDENTIALS_FULL_URI", POD_URI)
    monkeypatch.setenv("AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE", POD_TOKEN)
    for role in ("api", "worker"):
        container = deployments[f"opspilot-{role}"]["spec"]["template"]["spec"][
            "containers"
        ][0]
        for item in container["env"]:
            monkeypatch.setenv(item["name"], item["value"])
        runtime = CloudConfig.from_environment()
        assert runtime.role == role
        assert runtime.deployment_id == cloud_values()["deploymentId"]
        assert runtime.database == "opspilot"
        assert runtime.secret_arn == cloud_values()["secretArns"][role]
        assert runtime.origin == cloud_values()["auth"]["origin"]
        if role == "api":
            # Its URL/TLS operation has a 15-second timeout; Kubernetes must
            # leave room to report the result rather than terminate it early.
            assert container["readinessProbe"]["timeoutSeconds"] == 20
            assert container["startupProbe"]["timeoutSeconds"] == 20


def enabled_model_values() -> dict[str, Any]:
    values = cloud_values()
    values["telemetry"] = {"enabled": True}
    values["model"] = {
        "enabled": True,
        "modelId": "apac.amazon.nova-lite-v1:0",
        "approvedDestinationRegions": [
            "ap-northeast-1",
            "ap-northeast-2",
            "ap-northeast-3",
            "ap-south-1",
            "ap-southeast-1",
            "ap-southeast-2",
        ],
        "authorizationReference": "synthetic-render-only",
        "budgetUsd": "0.10",
        "estimatedCallUsd": "0.01",
        "maxCalls": 2,
    }
    return values


def test_model_activation_is_api_only_and_source_bound(tmp_path: Path) -> None:
    values = enabled_model_values()
    result = render(tmp_path, values)
    assert result.returncode == 0, result.stderr
    items = [obj for obj in yaml.safe_load_all(result.stdout) if obj]
    config = by_kind(items, "ConfigMap")["opspilot-cloud-runtime"]["data"]
    assert config["OPSPILOT_CLOUD_SOURCE_COMMIT"] == values["release"]["sourceCommit"]
    assert config["OPSPILOT_CLOUD_TELEMETRY_ENABLED"] == "true"
    assert not any("MODEL" in key for key in config)
    for role in ("api", "worker"):
        container = by_kind(items, "Deployment")[f"opspilot-{role}"]["spec"][
            "template"
        ]["spec"]["containers"][0]
        env = {entry["name"]: entry["value"] for entry in container["env"]}
        assert env["OPSPILOT_CLOUD_MODEL_ENABLED"] == str(role == "api").lower()
        if role == "api":
            assert env["OPSPILOT_CLOUD_MODEL_ID"] == values["model"]["modelId"]
            assert env["OPSPILOT_CLOUD_MODEL_BUDGET_USD"] == "0.10"
            assert env["OPSPILOT_CLOUD_MODEL_MAX_CALLS"] == "2"
            assert set(env["OPSPILOT_CLOUD_MODEL_REGIONS"].split(",")) == set(
                values["model"]["approvedDestinationRegions"]
            )
        else:
            assert not any(
                key.startswith("OPSPILOT_CLOUD_MODEL_")
                and key != "OPSPILOT_CLOUD_MODEL_ENABLED"
                for key in env
            )


@pytest.mark.parametrize(
    "field,value",
    [
        ("modelId", "another-model"),
        ("authorizationReference", ""),
        ("authorizationReference", "unsafe reference"),
        ("approvedDestinationRegions", ["ap-southeast-1"]),
        ("approvedDestinationRegions", ["ap-southeast-1"] * 6),
        ("budgetUsd", "0"),
        ("budgetUsd", "NaN"),
        ("budgetUsd", "1000001"),
        ("estimatedCallUsd", "0"),
        ("estimatedCallUsd", "0.11"),
        ("maxCalls", 33),
        ("maxCalls", "2"),
        ("endpoint", "https://another.example.test"),
    ],
)
def test_invalid_model_activation_does_not_render(
    tmp_path: Path, field: str, value: object
) -> None:
    values = enabled_model_values()
    values["model"][field] = value
    assert render(tmp_path, values).returncode != 0


def test_disabled_model_has_no_implicit_activation_and_telemetry_is_off(
    tmp_path: Path,
) -> None:
    items = objects(tmp_path)
    config = by_kind(items, "ConfigMap")["opspilot-cloud-runtime"]["data"]
    assert config["OPSPILOT_CLOUD_TELEMETRY_ENABLED"] == "false"
    for role in ("api", "worker"):
        container = by_kind(items, "Deployment")[f"opspilot-{role}"]["spec"][
            "template"
        ]["spec"]["containers"][0]
        env = {entry["name"]: entry["value"] for entry in container["env"]}
        assert env["OPSPILOT_CLOUD_MODEL_ENABLED"] == "false"
        assert "OPSPILOT_CLOUD_MODEL_ID" not in env
    values = enabled_model_values()
    values["model"]["enabled"] = False
    assert render(tmp_path, values).returncode != 0
    values = cloud_values()
    values["telemetry"] = {"enabled": "true"}
    assert render(tmp_path, values).returncode != 0
