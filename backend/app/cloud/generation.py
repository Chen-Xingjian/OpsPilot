"""Explicit cloud activation of the existing bounded generation contract."""

import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from app.answers.generation import (
    BedrockConfig,
    BedrockGenerator,
    GenerationResult,
    GenerationUnavailable,
    unique_object,
)
from app.cloud.config import POD_TOKEN, POD_URI, CloudConfig

PREFIX = "OPSPILOT_CLOUD_MODEL_"
FIELDS = frozenset(
    {
        "ENABLED",
        "ID",
        "REGIONS",
        "AUTHORIZATION_REFERENCE",
        "BUDGET_USD",
        "ESTIMATED_CALL_USD",
        "MAX_CALLS",
    }
)


@dataclass(frozen=True)
class CloudModelConfig:
    """Operator declarations are not approval, measured prices or account caps."""

    bedrock: BedrockConfig = field(default_factory=BedrockConfig)

    def __post_init__(self) -> None:
        if (
            not isinstance(self.bedrock, BedrockConfig)
            or self.bedrock.profile_name is not None
        ):
            raise ValueError("Cloud generation requires its dedicated Pod Identity")

    @property
    def enabled(self) -> bool:
        return self.bedrock.enabled

    @classmethod
    def from_environment(cls) -> "CloudModelConfig":
        values = {
            key.removeprefix(PREFIX): value
            for key, value in os.environ.items()
            if key.startswith(PREFIX)
        }
        if set(values) - FIELDS or values.get("ENABLED", "false") not in {
            "true",
            "false",
        }:
            raise ValueError("Invalid cloud model activation")
        if values.get("ENABLED", "false") == "false":
            if any(value for key, value in values.items() if key != "ENABLED"):
                raise ValueError("Disabled cloud generation has activation inputs")
            return cls()
        try:
            if (
                set(values) != FIELDS
                or re.fullmatch(r"[1-9][0-9]?", values["MAX_CALLS"]) is None
            ):
                raise ValueError("Incomplete cloud model activation")
            return cls(
                BedrockConfig(
                    enabled=True,
                    model_id=values["ID"],
                    authorization_reference=values["AUTHORIZATION_REFERENCE"],
                    approved_destination_regions=tuple(values["REGIONS"].split(",")),
                    budget_usd=values["BUDGET_USD"],
                    estimated_call_usd=values["ESTIMATED_CALL_USD"],
                    max_calls=int(values["MAX_CALLS"]),
                )
            )
        except (KeyError, TypeError, ValueError):
            raise ValueError("Invalid bounded cloud model activation") from None


class CloudBedrockGenerator(BedrockGenerator):
    """Same process/deadline/budget contract, fixed cloud-only credential route."""

    def __init__(self, cloud: CloudConfig, activation: CloudModelConfig) -> None:
        if cloud.role != "api":
            raise ValueError("Only the cloud API may activate model generation")
        self.account_id = cloud.account_id
        super().__init__(activation.bedrock)

    def _parse_result(self, data: bytes) -> GenerationResult:
        try:
            response = json.loads(data, object_pairs_hook=unique_object)
        except (ValueError, UnicodeError):
            return super()._parse_result(data)
        if response == {"error": "not_started"}:
            raise GenerationUnavailable(attempted=False)
        return super()._parse_result(data)

    def _command(self) -> tuple[str, ...]:
        return (sys.executable, "-m", "app.cloud.model_worker")

    def _environment(self) -> dict[str, str]:
        # No static credentials, home/profile discovery, endpoints, proxy or
        # tracing configuration crosses from the parent to the model process.
        allowed = {"PATH", "TMPDIR", "SYSTEMROOT", "WINDIR", "LANG", "LC_ALL"}
        environment = {k: v for k, v in os.environ.items() if k in allowed}
        environment.update(
            {
                "PYTHONPATH": str(Path(__file__).resolve().parents[2]),
                "PYTHONNOUSERSITE": "1",
                "AWS_CONFIG_FILE": os.devnull,
                "AWS_SHARED_CREDENTIALS_FILE": os.devnull,
                "AWS_EC2_METADATA_DISABLED": "true",
                "AWS_IGNORE_CONFIGURED_ENDPOINT_URLS": "true",
                "AWS_CONTAINER_CREDENTIALS_FULL_URI": POD_URI,
                "AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE": POD_TOKEN,
                "OPSPILOT_MODEL_WORKER_ACCOUNT_ID": self.account_id,
                "OPSPILOT_MODEL_WORKER_PROTOCOL": "n24-cloud-model-v1",
                "LANGSMITH_TRACING": "false",
                "LANGCHAIN_TRACING": "false",
                "LANGCHAIN_TRACING_V2": "false",
                "LANGCHAIN_CALLBACKS_BACKGROUND": "false",
                "OTEL_SDK_DISABLED": "true",
            }
        )
        return environment
