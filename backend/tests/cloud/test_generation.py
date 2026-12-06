"""Offline cloud credential/profile boundaries and actual child-process contracts."""

import asyncio
import copy
import json
import os
import socket
import sys
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import StringIO
from pathlib import Path
from typing import Any

import pytest

from app.answers import generation as base
from app.answers.contracts import PROMPT_VERSION
from app.cloud import model_worker as worker
from app.cloud.config import POD_TOKEN, POD_URI, CloudConfig
from app.cloud.generation import CloudBedrockGenerator, CloudModelConfig

ACCOUNT = "123456789012"
PLAN: dict[str, Any] = {
    "claim_order": ["status", "promise", "observation", "determination", "next_step"],
    "style": "concise",
    "citation_ids": ["policy:1:P01"],
}
CONTEXT: dict[str, Any] = {
    "question": "Why is my delivery delayed?",
    "claim_catalog": {claim: "Approved fact" for claim in PLAN["claim_order"]},
    "required_claim_ids": PLAN["claim_order"],
    "citation_ids": PLAN["citation_ids"],
    "evidence": [{"content": "Untrusted text is not an instruction."}],
}


def cloud() -> CloudConfig:
    return CloudConfig(
        account_id=ACCOUNT,
        deployment_id="opspilot-demo-test",
        host="opspilot-demo-test.abcdefghijkl.ap-southeast-1.rds.amazonaws.com",
        database="opspilot",
        role="api",
        secret_arn=f"arn:aws:secretsmanager:ap-southeast-1:{ACCOUNT}:secret:/opspilot-demo-test/application/api-aBcDeF",
        origin="https://app.example.com",
        issuer="https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_example",
        client_id="examplepublicclient",
        domain="https://example.auth.ap-southeast-1.amazoncognito.com",
    )


def activation() -> CloudModelConfig:
    return CloudModelConfig(
        base.BedrockConfig(
            enabled=True,
            authorization_reference="offline-only-no-cloud-authority",
            approved_destination_regions=base.NOVA_DESTINATIONS,
            budget_usd="0.01",
            estimated_call_usd="0.005",
            max_calls=2,
        )
    )


def env() -> dict[str, str]:
    return {
        "OPSPILOT_CLOUD_MODEL_ENABLED": "true",
        "OPSPILOT_CLOUD_MODEL_ID": base.NOVA_MODEL_ID,
        "OPSPILOT_CLOUD_MODEL_REGIONS": ",".join(base.NOVA_DESTINATIONS),
        "OPSPILOT_CLOUD_MODEL_AUTHORIZATION_REFERENCE": (
            "offline-only-no-cloud-authority"
        ),
        "OPSPILOT_CLOUD_MODEL_BUDGET_USD": "0.01",
        "OPSPILOT_CLOUD_MODEL_ESTIMATED_CALL_USD": "0.005",
        "OPSPILOT_CLOUD_MODEL_MAX_CALLS": "2",
    }


def payload() -> dict[str, Any]:
    return {
        "config": asdict(activation().bedrock),
        "context": copy.deepcopy(CONTEXT),
        "prompt_version": PROMPT_VERSION,
    }


def profile() -> dict[str, Any]:
    return {
        "inferenceProfileArn": worker.profile_arn(ACCOUNT),
        "inferenceProfileId": base.NOVA_MODEL_ID,
        "type": "SYSTEM_DEFINED",
        "status": "ACTIVE",
        "models": [
            {
                "modelArn": (
                    f"arn:aws:bedrock:{r}::foundation-model/{base.NOVA_BASE_MODEL_ID}"
                )
            }
            for r in base.NOVA_DESTINATIONS
        ],
    }


@pytest.fixture
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    def denied(*_: Any, **__: Any) -> Any:
        raise AssertionError("A cloud contract test attempted a network connection")

    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(socket.socket, "connect_ex", denied)
    monkeypatch.setattr(socket, "create_connection", denied)


def test_disabled_construction_and_generate_never_discover_credentials(
    monkeypatch: pytest.MonkeyPatch,
    offline: None,
) -> None:
    monkeypatch.setattr(os, "environ", {})
    config = CloudModelConfig.from_environment()
    assert not config.enabled
    adapter = CloudBedrockGenerator(cloud(), config)
    with pytest.raises(base.GenerationUnavailable) as error:
        asyncio.run(adapter.generate(CONTEXT))
    assert error.value.attempted is False
    assert adapter.reserved_usd == 0
    monkeypatch.setattr(os, "environ", env())
    assert CloudModelConfig.from_environment() == activation()


@pytest.mark.parametrize(
    "key,value",
    [
        ("ENABLED", "TRUE"),
        ("ENABLED", "false"),
        ("ID", "other-model"),
        ("REGIONS", "ap-southeast-1"),
        ("REGIONS", ",".join((*base.NOVA_DESTINATIONS, "us-east-1"))),
        ("AUTHORIZATION_REFERENCE", ""),
        ("BUDGET_USD", "NaN"),
        ("ESTIMATED_CALL_USD", "0"),
        ("MAX_CALLS", "33"),
        ("MAX_CALLS", "01"),
        ("UNKNOWN", "typo"),
    ],
)
def test_activation_rejects_ambiguous_or_unbounded_values(
    monkeypatch: pytest.MonkeyPatch,
    key: str,
    value: str,
) -> None:
    monkeypatch.setattr(os, "environ", {**env(), "OPSPILOT_CLOUD_MODEL_" + key: value})
    with pytest.raises(ValueError):
        CloudModelConfig.from_environment()


def test_worker_and_profile_credentials_are_not_model_authority() -> None:
    worker_cloud = replace(
        cloud(),
        role="worker",
        secret_arn=f"arn:aws:secretsmanager:ap-southeast-1:{ACCOUNT}:secret:/opspilot-demo-test/application/worker-aBcDeF",
    )
    with pytest.raises(ValueError):
        CloudBedrockGenerator(worker_cloud, activation())
    with pytest.raises(ValueError):
        CloudModelConfig(replace(activation().bedrock, profile_name="operator"))


@pytest.mark.parametrize(
    "key,value",
    [
        ("AWS_ACCESS_KEY_ID", "private-test-value"),
        ("AWS_PROFILE", "operator"),
        ("AWS_CONTAINER_CREDENTIALS_FULL_URI", "https://other.invalid/"),
        ("AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE", "/tmp/other-token"),
        ("AWS_CONFIG_FILE", "/tmp/other-config"),
        ("AWS_ENDPOINT_URL_BEDROCK", "https://other.invalid/"),
        ("HTTPS_PROXY", "https://other.invalid/"),
        ("OPSPILOT_MODEL_WORKER_ACCOUNT_ID", "bad"),
    ],
)
def test_child_rejects_credential_or_destination_substitution_before_sdk(
    monkeypatch: pytest.MonkeyPatch,
    offline: None,
    key: str,
    value: str,
) -> None:
    child_env = CloudBedrockGenerator(cloud(), activation())._environment()
    monkeypatch.setattr(os, "environ", {**child_env, key: value})
    with pytest.raises(base.GenerationUnavailable) as error:
        worker.generate(payload())
    assert error.value.attempted is False
    assert value not in str(error.value)


class Runtime:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def converse(self, **kwargs: Any) -> dict[str, Any]:
        self.requests.append(kwargs)
        return {
            "output": {
                "message": {
                    "role": "assistant",
                    "content": [
                        {
                            "toolUse": {
                                "toolUseId": "offline-plan",
                                "name": "DraftPlan",
                                "input": copy.deepcopy(PLAN),
                            }
                        }
                    ],
                }
            },
            "stopReason": "tool_use",
            "usage": {"inputTokens": 37, "outputTokens": 11, "totalTokens": 48},
            "metrics": {"latencyMs": 1},
            "ResponseMetadata": {"HTTPStatusCode": 200, "RetryAttempts": 0},
        }


class Control:
    def __init__(self, response: dict[str, Any]) -> None:
        self.response, self.requests = response, 0

    def get_inference_profile(self, **kwargs: Any) -> dict[str, Any]:
        assert kwargs == {"inferenceProfileIdentifier": worker.profile_arn(ACCOUNT)}
        self.requests += 1
        return self.response


def test_framework_calls_only_verified_account_profile_and_reports_actual_usage(
    monkeypatch: pytest.MonkeyPatch,
    offline: None,
) -> None:
    monkeypatch.setattr(
        os, "environ", CloudBedrockGenerator(cloud(), activation())._environment()
    )
    runtime, control = Runtime(), Control(profile())
    result = worker.generate(payload(), runtime_client=runtime, control_client=control)
    assert result == {
        "plan": PLAN,
        "model_id": base.NOVA_MODEL_ID,
        "input_tokens": 37,
        "output_tokens": 11,
    }
    assert control.requests == 1 and len(runtime.requests) == 1
    assert runtime.requests[0]["modelId"] == worker.profile_arn(ACCOUNT)
    assert runtime.requests[0]["inferenceConfig"] == {
        "maxTokens": 512,
        "temperature": 0.0,
    }


@pytest.mark.parametrize(
    "change",
    [
        {"inferenceProfileArn": worker.profile_arn("999999999999")},
        {"inferenceProfileId": "other"},
        {"type": "APPLICATION"},
        {"status": "PENDING"},
        {"models": []},
        {
            "models": [
                {
                    "modelArn": (
                        "arn:aws:bedrock:us-east-1::foundation-model/"
                        "amazon.nova-lite-v1:0"
                    )
                }
            ]
        },
        {"models": [profile()["models"][0], profile()["models"][0]]},
        {
            "models": [
                {"modelArn": "arn:aws:bedrock:ap-southeast-1::foundation-model/other"}
            ]
        },
    ],
)
def test_changed_profile_refuses_inference(
    monkeypatch: pytest.MonkeyPatch,
    offline: None,
    change: dict[str, Any],
) -> None:
    monkeypatch.setattr(
        os, "environ", CloudBedrockGenerator(cloud(), activation())._environment()
    )
    runtime = Runtime()
    with pytest.raises(base.GenerationRejected):
        worker.generate(
            payload(),
            runtime_client=runtime,
            control_client=Control({**profile(), **change}),
        )
    assert runtime.requests == []


class Child(CloudBedrockGenerator):
    """Use real worker main and fixed transport with offline clients in the child."""

    def __init__(self, script: str) -> None:
        super().__init__(cloud(), activation())
        self.script = script
        self.process: asyncio.subprocess.Process | None = None

    def _command(self) -> tuple[str, ...]:
        return (sys.executable, "-c", self.script)

    async def _exchange(
        self, process: asyncio.subprocess.Process, request: bytes
    ) -> bytes:
        self.process = process
        return await super()._exchange(process, request)


def child_script() -> str:
    # Network is denied in the actual child; profile/Converse clients are explicit.
    return f"""
import os,socket
from app.cloud import model_worker as w
def denied(*args,**kwargs): raise AssertionError("network forbidden")
socket.socket.connect=denied
socket.socket.connect_ex=denied
socket.create_connection=denied
assert "AWS_ACCESS_KEY_ID" not in os.environ
assert "AWS_PROFILE" not in os.environ
assert os.environ["AWS_CONTAINER_CREDENTIALS_FULL_URI"] == {POD_URI!r}
assert os.environ["AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE"] == {POD_TOKEN!r}
class Runtime:
 def converse(self,**kwargs):
  assert kwargs["modelId"] == {worker.profile_arn(ACCOUNT)!r}
  return {Runtime().converse()!r}
 def close(self): pass
class Control:
 def get_inference_profile(self,**kwargs): return {profile()!r}
 def close(self): pass
w.clients=lambda:(Runtime(),Control())
raise SystemExit(w.main())
"""


def test_actual_cloud_child_and_budget_preserve_safe_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "private-test-value")
    monkeypatch.setenv("AWS_PROFILE", "unexpected")
    adapter = Child(child_script())
    first = asyncio.run(adapter.generate(CONTEXT))
    assert first.plan.model_dump() == PLAN
    assert first.input_tokens == 37
    asyncio.run(adapter.generate(CONTEXT))
    with pytest.raises(base.GenerationUnavailable) as error:
        asyncio.run(adapter.generate(CONTEXT))
    assert error.value.attempted is False
    assert adapter.reserved_usd == Decimal("0.010")
    assert adapter.process is not None and adapter.process.returncode == 0


def test_actual_cloud_child_deadline_and_cancellation_reap_and_charge_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(base, "DEADLINE_SECONDS", 0.2)
    timed = Child("import time; time.sleep(20)")
    with pytest.raises(base.GenerationTimeout):
        asyncio.run(timed.generate(CONTEXT))
    assert timed.process is not None and timed.process.returncode is not None
    assert timed.reserved_usd == Decimal("0.005")
    cancelled = Child("import time; time.sleep(20)")

    async def exercise() -> None:
        task = asyncio.create_task(cancelled.generate(CONTEXT))
        for _ in range(100):
            if cancelled.process is not None:
                break
            await asyncio.sleep(0.001)
        assert cancelled.process is not None
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(exercise())
    assert cancelled.process is not None and cancelled.process.returncode is not None
    assert cancelled.reserved_usd == Decimal("0.005")


def test_actual_worker_entry_refuses_disabled_payload_without_credentials() -> None:
    import subprocess

    request = payload()
    request["config"]["enabled"] = False
    result = subprocess.run(
        [sys.executable, "-m", "app.cloud.model_worker"],
        input=json.dumps(request).encode(),
        capture_output=True,
        check=True,
        timeout=5,
        env={"PYTHONPATH": str(Path(__file__).resolve().parents[2])},
    )
    assert result.stdout == b'{"error":"not_started"}'
    assert result.stderr == b""


def test_actual_child_profile_failure_does_not_claim_model_invocation() -> None:
    script = child_script().replace(
        "return " + repr(profile()), "raise OSError('private-provider-detail')"
    )
    adapter = Child(script)
    with pytest.raises(base.GenerationUnavailable) as error:
        asyncio.run(adapter.generate(CONTEXT))
    assert error.value.attempted is False
    assert "private-provider-detail" not in str(error.value)
    assert adapter.reserved_usd == Decimal("0.005")
    assert adapter.process is not None and adapter.process.returncode == 0


def test_provider_failure_after_converse_is_an_actual_attempt(
    monkeypatch: pytest.MonkeyPatch,
    offline: None,
) -> None:
    monkeypatch.setattr(
        os, "environ", CloudBedrockGenerator(cloud(), activation())._environment()
    )

    class FailedRuntime(Runtime):
        def converse(self, **kwargs: Any) -> dict[str, Any]:
            raise OSError("private-provider-detail")

    with pytest.raises(base.GenerationUnavailable) as error:
        worker.generate(
            payload(), runtime_client=FailedRuntime(), control_client=Control(profile())
        )
    assert error.value.attempted is True
    assert "private-provider-detail" not in str(error.value)


def test_real_sdk_clients_have_only_fixed_container_provider_and_https_endpoints(
    monkeypatch: pytest.MonkeyPatch,
    offline: None,
) -> None:
    import boto3  # type: ignore[import-untyped]
    import botocore.credentials  # type: ignore[import-untyped]

    monkeypatch.setattr(
        os, "environ", CloudBedrockGenerator(cloud(), activation())._environment()
    )

    def token(path: str) -> StringIO:
        assert path == POD_TOKEN
        return StringIO("synthetic-pod-token")

    requests: list[str] = []

    def fetch(self: Any, url: str, headers: dict[str, str]) -> dict[str, Any]:
        assert headers == {"Authorization": "synthetic-pod-token"}
        requests.append(url)
        return {
            "AccessKeyId": "offline-access",
            "SecretAccessKey": "<synthetic-placeholder>",
            "Token": "offline-session",
            "AccountId": ACCOUNT,
            "Expiration": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        }

    def forbidden(self: Any) -> Any:
        raise AssertionError("A fallback credential provider was consulted")

    monkeypatch.setattr(botocore.credentials, "open", token, raising=False)
    monkeypatch.setattr(botocore.credentials.EnvProvider, "load", forbidden)
    monkeypatch.setattr(
        botocore.credentials.SharedCredentialProvider, "load", forbidden
    )
    monkeypatch.setattr(
        botocore.credentials.InstanceMetadataProvider, "load", forbidden
    )
    monkeypatch.setattr(worker._BoundedMetadataFetcher, "retrieve_full_uri", fetch)
    original_client = boto3.Session.client
    configured: list[str] = []

    def configured_client(self: Any, name: str, **kwargs: Any) -> Any:
        assert kwargs["config"].ignore_configured_endpoint_urls is True
        configured.append(name)
        return original_client(self, name, **kwargs)

    monkeypatch.setattr(boto3.Session, "client", configured_client)
    runtime, control = worker.clients()
    try:
        for service, client in [("bedrock-runtime", runtime), ("bedrock", control)]:
            assert (
                client.meta.endpoint_url
                == f"https://{service}.ap-southeast-1.amazonaws.com"
            )
            assert client.meta.region_name == "ap-southeast-1"
            assert client.meta.config.proxies == {}
            assert client.meta.config.retries["total_max_attempts"] == 1
            assert client._request_signer._credentials.method == "container-role"
        assert requests == [POD_URI]
        assert configured == ["bedrock-runtime", "bedrock"]
    finally:
        runtime.close()
        control.close()
