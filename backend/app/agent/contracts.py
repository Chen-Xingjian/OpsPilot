"""Fixed durable execution limits and safe errors; none are request-controlled."""

from dataclasses import dataclass

MAX_STEPS = 8
MAX_ATTEMPTS = 3
MAX_CONTEXT_UNITS = 32768
CONTEXT_LIMIT = 8192
RUN_SECONDS = 120
LEASE_SECONDS = 10
CONTEXT_SECONDS = 60
MAX_ACTIVE_RUNS = 4


class AgentError(Exception):
    def __init__(self, status_code: int, code: str) -> None:
        messages = {
            "INVALID_REQUEST": "The request parameters are invalid.",
            "RUN_CONFLICT": "The request cannot reuse that run.",
            "ADMISSION_LIMIT": "The active run limit has been reached.",
            "RUN_UNAVAILABLE": "The workflow service is unavailable.",
        }
        self.status_code = status_code
        self.code = code
        self.message = messages[code]
        super().__init__(self.message)


@dataclass(frozen=True)
class Claim:
    job_id: str
    run_id: str
    worker_id: str
    epoch: int
    attempt: int
    exhausted: bool = False


class LostClaim(Exception):
    """The worker must stop without publishing any result or terminal state."""
