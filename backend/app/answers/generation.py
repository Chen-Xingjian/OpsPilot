"""Explicitly activated, bounded generation of server-supported content plans."""

import asyncio
import json
import os
import re
import signal
import sys
from dataclasses import asdict, dataclass
from decimal import Decimal, localcontext
from pathlib import Path
from threading import Lock
from typing import Any, Protocol

from pydantic import ValidationError

from app.answers.contracts import PROMPT_VERSION, DraftPlan
from app.security.audit import audit_rejection

NOVA_MODEL_ID = "apac.amazon.nova-lite-v1:0"
NOVA_BASE_MODEL_ID = "amazon.nova-lite-v1:0"
NOVA_REGION = "ap-southeast-1"
NOVA_DESTINATIONS = (
    "ap-northeast-1",
    "ap-northeast-2",
    "ap-northeast-3",
    "ap-south-1",
    "ap-southeast-1",
    "ap-southeast-2",
)
MAX_INPUT_BYTES = 32768
MAX_OUTPUT_BYTES = 16384
MAX_OUTPUT_TOKENS = 512
DEADLINE_SECONDS = 8.0
_CLEANUP_SECONDS = 1.0
_PROCESS_GATE = Lock()


class GenerationTimeout(RuntimeError):
    def __init__(self, *, attempted: bool = True) -> None:
        self.attempted = attempted
        super().__init__("Model generation exceeded its deadline.")


class GenerationUnavailable(RuntimeError):
    def __init__(self, *, attempted: bool = True) -> None:
        self.attempted = attempted
        super().__init__("Model generation is unavailable.")


class GenerationRejected(RuntimeError):
    def __init__(self, *, attempted: bool = True) -> None:
        self.attempted = attempted
        super().__init__("Model output could not be accepted.")


@dataclass(frozen=True)
class GenerationResult:
    plan: DraftPlan
    model_id: str
    input_tokens: int | None
    output_tokens: int | None


class Generator(Protocol):
    @property
    def model_id(self) -> str: ...

    async def generate(self, context: dict[str, Any]) -> GenerationResult: ...


def _money(value: object, *, estimate: bool = False) -> Decimal:
    """Bound trusted decimal money without using binary-float arithmetic."""
    if type(value) is str:
        text = value
    elif not estimate and type(value) in (int, float):
        # Retain existing numeric configuration compatibility. The resulting
        # decimal text, not the binary float, defines the approved allowance.
        amount = Decimal(str(value))
        if not amount.is_finite():
            raise ValueError("Invalid bounded model cost declaration")
        text = format(amount, "f")
    else:
        raise ValueError("Invalid bounded model cost declaration")
    if (
        len(text) > 24
        or re.fullmatch(r"(?:0|[1-9][0-9]{0,6})(?:\.[0-9]{1,8})?", text) is None
    ):
        raise ValueError("Invalid bounded model cost declaration")
    amount = Decimal(text)
    if not Decimal("0") < amount <= Decimal("1000000"):
        raise ValueError("Invalid bounded model cost declaration")
    return amount


@dataclass(frozen=True)
class BedrockConfig:
    """Trusted activation record; construction neither finds credentials nor calls AWS.

    These declarations cannot prove owner approval or account access. The caller
    must bind them to actual approval evidence before enabling live invocation.
    The finite call and estimated-dollar allowances are per generator instance,
    not persistent account controls or a billing-system cap. The conservative
    per-call estimate is trusted operator configuration; it is not model input
    or a claim that provider prices have been verified.
    """

    enabled: bool = False
    model_id: str = NOVA_MODEL_ID
    region: str = NOVA_REGION
    profile_name: str | None = None
    authorization_reference: str | None = None
    approved_destination_regions: tuple[str, ...] = ()
    budget_usd: str | int | float | None = None
    estimated_call_usd: str | None = None
    max_calls: int = 1

    def __post_init__(self) -> None:
        if (
            type(self.enabled) is not bool
            or self.model_id != NOVA_MODEL_ID
            or self.region != NOVA_REGION
            or type(self.max_calls) is not int
            or not 1 <= self.max_calls <= 32
            or (
                self.profile_name is not None
                and not re.fullmatch(r"[A-Za-z0-9_+=,.@-]{1,128}", self.profile_name)
            )
        ):
            raise ValueError("Unsupported generation configuration")
        if self.enabled and (
            not isinstance(self.authorization_reference, str)
            or not re.fullmatch(
                r"[A-Za-z0-9_./:-]{1,160}", self.authorization_reference
            )
            or set(self.approved_destination_regions) != set(NOVA_DESTINATIONS)
            or len(self.approved_destination_regions) != len(NOVA_DESTINATIONS)
            or self.budget_usd is None
            or self.estimated_call_usd is None
        ):
            raise ValueError("Live generation requires explicit bounded authorization")
        if self.budget_usd is not None:
            _money(self.budget_usd)
        if self.estimated_call_usd is not None:
            _money(self.estimated_call_usd, estimate=True)


def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("Duplicate generation fields")
    return value


def worker_environment() -> dict[str, str]:
    """Forward only local runtime and ordinary credential-provider inputs.

    Endpoint overrides, web-identity/container/metadata URLs, proxy settings and
    all tracing/export configuration are deliberately absent from the child.
    No environment variable can activate this adapter.
    """
    allowed = {
        "PATH",
        "HOME",
        "TMPDIR",
        "SYSTEMROOT",
        "WINDIR",
        "LANG",
        "LC_ALL",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
    }
    environment = {key: value for key, value in os.environ.items() if key in allowed}
    environment.update(
        {
            "PYTHONPATH": str(Path(__file__).resolve().parents[2]),
            "PYTHONNOUSERSITE": "1",
            "AWS_EC2_METADATA_DISABLED": "true",
            "AWS_IGNORE_CONFIGURED_ENDPOINT_URLS": "true",
            "LANGSMITH_TRACING": "false",
            "LANGCHAIN_TRACING": "false",
            "LANGCHAIN_TRACING_V2": "false",
            "LANGCHAIN_CALLBACKS_BACKGROUND": "false",
            "OTEL_SDK_DISABLED": "true",
        }
    )
    return environment


def parse_result(data: bytes, model_id: str) -> GenerationResult:
    try:
        result = json.loads(data, object_pairs_hook=unique_object)
        if not isinstance(result, dict):
            raise ValueError("Invalid response envelope")
        if set(result) == {"error"}:
            if result["error"] == "unavailable":
                raise GenerationUnavailable()
            raise GenerationRejected()
        if set(result) != {"plan", "model_id", "input_tokens", "output_tokens"}:
            raise ValueError("Invalid response envelope")
        if result["model_id"] != model_id:
            raise ValueError("Unexpected model identity")
        for field in ("input_tokens", "output_tokens"):
            count = result[field]
            if count is not None and (type(count) is not int or count < 0):
                raise ValueError("Invalid usage metadata")
        if (
            result["output_tokens"] is not None
            and result["output_tokens"] > MAX_OUTPUT_TOKENS
        ):
            raise ValueError("Exceeded output token limit")
        return GenerationResult(
            plan=DraftPlan.model_validate(result["plan"]),
            model_id=model_id,
            input_tokens=result["input_tokens"],
            output_tokens=result["output_tokens"],
        )
    except (GenerationRejected, ValueError, TypeError, UnicodeError, ValidationError):
        # Child stderr is deliberately discarded; this parent event is retained
        # without copying any child output or provider exception into the log.
        audit_rejection("answer_generation", "invalid_output")
        raise GenerationRejected() from None


class BedrockGenerator:
    """One isolated request at a time, without retries, fallback or action tools."""

    def __init__(self, config: BedrockConfig) -> None:
        self.config = config
        self._calls_started = 0
        self._reserved_usd = Decimal("0")
        self._reservation_lock = Lock()

    @property
    def reserved_usd(self) -> Decimal:
        """Conservative reservations, not measured provider charges."""
        with self._reservation_lock:
            return self._reserved_usd

    def _reserve_call(self) -> None:
        """Reserve once before launch; failures and cancellation never refund it."""
        with self._reservation_lock, localcontext() as context:
            context.prec = 32
            if not self.config.enabled:
                raise GenerationUnavailable(attempted=False)
            budget = _money(self.config.budget_usd)
            estimate = _money(self.config.estimated_call_usd, estimate=True)
            reserved = self._reserved_usd + estimate
            if self._calls_started >= self.config.max_calls or reserved > budget:
                audit_rejection("answer_generation", "budget_exhausted")
                raise GenerationUnavailable(attempted=False)
            self._calls_started += 1
            self._reserved_usd = reserved

    @property
    def model_id(self) -> str:
        return self.config.model_id

    def _parse_result(self, data: bytes) -> GenerationResult:
        return parse_result(data, self.model_id)

    def _environment(self) -> dict[str, str]:
        return worker_environment()

    def _command(self) -> tuple[str, ...]:
        return (sys.executable, "-m", "app.answers.bedrock_worker")

    async def _exchange(
        self, process: asyncio.subprocess.Process, request: bytes
    ) -> bytes:
        if process.stdin is None or process.stdout is None:
            raise GenerationUnavailable()
        process.stdin.write(request)
        await process.stdin.drain()
        process.stdin.close()
        output = bytearray()
        while True:
            part = await process.stdout.read(
                min(4096, MAX_OUTPUT_BYTES + 1 - len(output))
            )
            if not part:
                break
            output.extend(part)
            if len(output) > MAX_OUTPUT_BYTES:
                audit_rejection("answer_generation", "invalid_output")
                raise GenerationRejected()
        await process.wait()
        if process.returncode != 0:
            raise GenerationUnavailable()
        return bytes(output)

    async def _reap(
        self,
        process: asyncio.subprocess.Process,
        cleanup_seconds: float = _CLEANUP_SECONDS,
    ) -> None:
        if process.returncode is None:
            try:
                if os.name == "posix":
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
            except ProcessLookupError:
                pass
        await asyncio.wait_for(asyncio.shield(process.wait()), cleanup_seconds)

    async def generate(self, context: dict[str, Any]) -> GenerationResult:
        if not self.config.enabled:
            raise GenerationUnavailable(attempted=False)
        try:
            request = json.dumps(
                {
                    "config": asdict(self.config),
                    "context": context,
                    "prompt_version": PROMPT_VERSION,
                },
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
            ).encode()
        except (ValueError, TypeError, UnicodeError):
            raise GenerationRejected(attempted=False) from None
        if len(request) > MAX_INPUT_BYTES:
            raise GenerationRejected(attempted=False)
        if not _PROCESS_GATE.acquire(blocking=False):
            raise GenerationUnavailable(attempted=False)
        process: asyncio.subprocess.Process | None = None
        # Reserve reaping time inside the total deadline, not after it.
        cleanup_seconds = min(_CLEANUP_SECONDS, DEADLINE_SECONDS / 4)
        try:
            # The process gate rejects busy work before reservation. The separate
            # lock also protects exact allowances across threads/event loops.
            self._reserve_call()
            async with asyncio.timeout(DEADLINE_SECONDS - cleanup_seconds):
                process = await asyncio.create_subprocess_exec(
                    *self._command(),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                    env=self._environment(),
                    limit=MAX_OUTPUT_BYTES + 1,
                    start_new_session=os.name == "posix",
                )
                raw = await self._exchange(process, request)
                return self._parse_result(raw)
        except TimeoutError:
            raise GenerationTimeout() from None
        except (OSError, BrokenPipeError, ConnectionError):
            raise GenerationUnavailable(attempted=process is not None) from None
        finally:
            try:
                if process is not None:
                    await self._reap(process, cleanup_seconds)
            finally:
                _PROCESS_GATE.release()
