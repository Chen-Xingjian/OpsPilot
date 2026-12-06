"""Single-use model process with exact Pod Identity and inference-profile scope."""

import json
import os
import re
import sys
from contextlib import suppress
from typing import Any

import boto3  # type: ignore[import-untyped]
import botocore.session  # type: ignore[import-untyped]
from botocore.config import Config  # type: ignore[import-untyped]
from botocore.credentials import ContainerProvider  # type: ignore[import-untyped]
from botocore.utils import ContainerMetadataFetcher  # type: ignore[import-untyped]
from pydantic import ValidationError

from app.answers.bedrock_worker import generate_payload
from app.answers.contracts import PROMPT_VERSION
from app.answers.generation import (
    MAX_INPUT_BYTES,
    MAX_OUTPUT_BYTES,
    NOVA_BASE_MODEL_ID,
    NOVA_MODEL_ID,
    NOVA_REGION,
    BedrockConfig,
    GenerationRejected,
    GenerationUnavailable,
    _money,
    unique_object,
)
from app.cloud.config import POD_TOKEN, POD_URI
from app.cloud.generation import CloudModelConfig


class _BoundedMetadataFetcher(ContainerMetadataFetcher):  # type: ignore[misc]
    TIMEOUT_SECONDS = 2
    RETRY_ATTEMPTS = 1
    SLEEP_TIME = 0


def account() -> str:
    """Validate the child's exact route before credential or SDK discovery."""
    value = os.environ.get("OPSPILOT_MODEL_WORKER_ACCOUNT_ID", "")
    forbidden = (
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AWS_SECURITY_TOKEN",
        "AWS_PROFILE",
        "AWS_DEFAULT_PROFILE",
        "AWS_WEB_IDENTITY_TOKEN_FILE",
        "AWS_ROLE_ARN",
        "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI",
        "AWS_CONTAINER_AUTHORIZATION_TOKEN",
        "AWS_ENDPOINT_URL",
        "AWS_ENDPOINT_URL_BEDROCK",
        "AWS_ENDPOINT_URL_BEDROCK_RUNTIME",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "AWS_CA_BUNDLE",
        "REQUESTS_CA_BUNDLE",
        "SSL_CERT_FILE",
    )
    if (
        re.fullmatch(r"[0-9]{12}", value) is None
        or os.environ.get("OPSPILOT_MODEL_WORKER_PROTOCOL") != "n24-cloud-model-v1"
        or os.environ.get("AWS_CONTAINER_CREDENTIALS_FULL_URI") != POD_URI
        or os.environ.get("AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE") != POD_TOKEN
        or os.environ.get("AWS_CONFIG_FILE") != os.devnull
        or os.environ.get("AWS_SHARED_CREDENTIALS_FILE") != os.devnull
        or any(os.environ.get(key) for key in forbidden)
    ):
        raise GenerationUnavailable(attempted=False)
    return value


def clients() -> tuple[Any, Any]:
    """No default provider fallback; one trusted Singapore endpoint per client."""
    account()
    session = botocore.session.Session()
    provider = ContainerProvider(
        environ={
            "AWS_CONTAINER_CREDENTIALS_FULL_URI": POD_URI,
            "AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE": POD_TOKEN,
        },
        fetcher=_BoundedMetadataFetcher(),
    )
    session.get_component("credential_provider").providers = [provider]
    sdk = boto3.Session(botocore_session=session)
    configuration = Config(
        connect_timeout=2,
        read_timeout=5,
        max_pool_connections=1,
        retries={"total_max_attempts": 1},
        proxies={},
        ignore_configured_endpoint_urls=True,
    )
    runtime = sdk.client(
        "bedrock-runtime",
        region_name=NOVA_REGION,
        endpoint_url=f"https://bedrock-runtime.{NOVA_REGION}.amazonaws.com",
        config=configuration,
    )
    try:
        control = sdk.client(
            "bedrock",
            region_name=NOVA_REGION,
            endpoint_url=f"https://bedrock.{NOVA_REGION}.amazonaws.com",
            config=configuration,
        )
    except BaseException:
        runtime.close()
        raise
    return runtime, control


def profile_arn(account_id: str) -> str:
    if re.fullmatch(r"[0-9]{12}", account_id) is None:
        raise GenerationRejected()
    return (
        f"arn:aws:bedrock:{NOVA_REGION}:{account_id}:inference-profile/{NOVA_MODEL_ID}"
    )


def validate_profile(response: object, arn: str, config: BedrockConfig) -> None:
    """Actual GetInferenceProfile regions must fit the operator's fixed approval."""
    if (
        not isinstance(response, dict)
        or response.get("inferenceProfileArn") != arn
        or response.get("inferenceProfileId") != NOVA_MODEL_ID
        or response.get("type") != "SYSTEM_DEFINED"
        or response.get("status") != "ACTIVE"
        or not isinstance(response.get("models"), list)
        or not 1 <= len(response["models"]) <= len(config.approved_destination_regions)
    ):
        raise GenerationRejected()
    models = response["models"]
    allowed = {
        f"arn:aws:bedrock:{region}::foundation-model/{NOVA_BASE_MODEL_ID}"
        for region in config.approved_destination_regions
    }
    seen: set[str] = set()
    for item in models:
        if not isinstance(item, dict) or set(item) != {"modelArn"}:
            raise GenerationRejected()
        value = item["modelArn"]
        if not isinstance(value, str) or value not in allowed or value in seen:
            raise GenerationRejected()
        seen.add(value)


class _ScopedRuntime:
    def __init__(self, runtime: Any, arn: str) -> None:
        self.runtime, self.arn = runtime, arn
        self.invocation_started = False

    def converse(self, **kwargs: Any) -> dict[str, Any]:
        if kwargs.get("modelId") != NOVA_MODEL_ID:
            raise GenerationRejected()
        self.invocation_started = True
        result: dict[str, Any] = self.runtime.converse(
            **{**kwargs, "modelId": self.arn}
        )
        return result


def generate(
    request: dict[str, Any],
    *,
    runtime_client: Any = None,
    control_client: Any = None,
) -> dict[str, Any]:
    if (
        set(request) != {"config", "context", "prompt_version"}
        or request["prompt_version"] != PROMPT_VERSION
        or not isinstance(request["context"], dict)
        or not isinstance(request["config"], dict)
    ):
        raise GenerationRejected(attempted=False)
    activation = CloudModelConfig(BedrockConfig(**request["config"]))
    if not activation.enabled:
        raise GenerationUnavailable(attempted=False)
    if _money(activation.bedrock.estimated_call_usd, estimate=True) > _money(
        activation.bedrock.budget_usd
    ):
        raise GenerationUnavailable(attempted=False)
    arn = profile_arn(account())
    if (runtime_client is None) != (control_client is None):
        raise GenerationRejected()
    owned = runtime_client is None
    if owned:
        try:
            runtime_client, control_client = clients()
        except Exception:
            raise GenerationUnavailable(attempted=False) from None
    scoped = _ScopedRuntime(runtime_client, arn)
    try:
        response = control_client.get_inference_profile(inferenceProfileIdentifier=arn)
        validate_profile(response, arn, activation.bedrock)
        return generate_payload(
            request,
            runtime_client=scoped,
            control_client=control_client,
        )
    except GenerationRejected:
        raise GenerationRejected(attempted=scoped.invocation_started) from None
    except Exception:
        raise GenerationUnavailable(attempted=scoped.invocation_started) from None
    finally:
        if owned:
            # Socket-close failure cannot rewrite a completed invocation or its
            # attempt classification; the dedicated child exits immediately.
            for client in (runtime_client, control_client):
                with suppress(Exception):
                    client.close()


def main() -> int:
    try:
        data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        if len(data) > MAX_INPUT_BYTES:
            raise GenerationRejected(attempted=False)
        request = json.loads(data, object_pairs_hook=unique_object)
        if not isinstance(request, dict):
            raise GenerationRejected(attempted=False)
        response = generate(request)
        encoded = json.dumps(response, allow_nan=False).encode()
        if len(encoded) > MAX_OUTPUT_BYTES:
            raise GenerationRejected()
    except GenerationRejected as error:
        encoded = (
            b'{"error":"rejected"}' if error.attempted else b'{"error":"not_started"}'
        )
    except GenerationUnavailable as error:
        encoded = (
            b'{"error":"unavailable"}'
            if error.attempted
            else b'{"error":"not_started"}'
        )
    except (ValidationError, ValueError, TypeError, KeyError):
        encoded = b'{"error":"not_started"}'
    except Exception:
        encoded = b'{"error":"unavailable"}'
    sys.stdout.buffer.write(encoded)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
