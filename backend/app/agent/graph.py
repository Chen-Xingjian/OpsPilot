"""One actual LangGraph transition per externally fenced durable boundary.

The worker persists the typed cursor and result in PostgreSQL in its lease-epoch
transaction. This is application node-boundary recovery, not a stock LangGraph
saver, internal interrupt resume, conversation store or exactly-once guarantee.
"""

import os
from contextvars import Context
from functools import lru_cache
from typing import Literal, NotRequired, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langsmith import tracing_context
from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from app.agent.skills import SKILL_VERSION, FindingCode, Phase, get_skill

GRAPH_VERSION: Literal["order-support-graph-v1"] = "order-support-graph-v1"
STATE_VERSION: Literal[1] = 1
GRAPH_RECURSION_LIMIT = 2

FailureCode = Literal[
    "AUTH_CONTEXT_EXPIRED",
    "CONTEXT_EXPIRED",
    "CONTEXT_CHANGED",
    "VERSION_CONFLICT",
    "STEP_BUDGET_EXCEEDED",
    "TOKEN_BUDGET_EXCEEDED",
    "RUN_TIMEOUT",
    "ATTEMPTS_EXHAUSTED",
    "WORKFLOW_UNAVAILABLE",
    "INVALID_STATE",
    "DEPENDENCY_UNAVAILABLE",
]
RunStatus = Literal[
    "running", "waiting_confirmation", "completed", "failed", "cancelled"
]
EventCode = Literal[
    "routed",
    "retrieval_ready",
    "rule_evaluated",
    "awaiting_confirmation",
    "read_completed",
    "failed",
    "cancelled",
]


class GraphState(BaseModel):
    """Only a fixed, versioned cursor may select a registered graph node."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    graph_version: Literal["order-support-graph-v1"] = GRAPH_VERSION
    state_version: Literal[1] = STATE_VERSION
    skill_version: Literal["delay-follow-up-v1"] = SKILL_VERSION
    phase: Phase = "route"
    finding_code: FindingCode | None = None
    failure_code: FailureCode | None = None

    @field_validator("state_version", mode="before")
    @classmethod
    def exact_version_type(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("Invalid graph state version")
        return value

    @model_validator(mode="after")
    def consistent_phase(self) -> "GraphState":
        if type(self.state_version) is not int:
            raise ValueError("Invalid graph state version")
        if (
            self.phase in {"tool", "confirmation", "completed"}
            and self.finding_code is None
        ):
            raise ValueError("A validated rule finding is required")
        if self.phase == "confirmation" and self.finding_code != "follow_up_available":
            raise ValueError("Confirmation requires an eligible finding")
        if self.phase == "completed" and self.finding_code == "follow_up_available":
            raise ValueError("Eligible proposals cannot bypass confirmation")
        if (self.phase == "failed") != (self.failure_code is not None):
            raise ValueError("Failure state and code must agree")
        return self


class GraphTransition(BaseModel):
    """A sanitized decision only; never a granted approval or committed effect."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    phase: Phase
    next_phase: Phase
    run_status: RunStatus
    event_code: EventCode
    effects_performed: Literal[False] = False


class _StepState(TypedDict):
    cursor: GraphState
    transition: NotRequired[GraphTransition]


def _route(state: _StepState) -> dict[str, GraphTransition]:
    return {
        "transition": GraphTransition(
            phase="route",
            next_phase="retrieve",
            run_status="running",
            event_code="routed",
        )
    }


def _retrieve(state: _StepState) -> dict[str, GraphTransition]:
    return {
        "transition": GraphTransition(
            phase="retrieve",
            next_phase="tool",
            run_status="running",
            event_code="retrieval_ready",
        )
    }


def _tool(state: _StepState) -> dict[str, GraphTransition]:
    selected: Phase = (
        "confirmation"
        if state["cursor"].finding_code == "follow_up_available"
        else "completed"
    )
    return {
        "transition": GraphTransition(
            phase="tool",
            next_phase=selected,
            run_status="running",
            event_code="rule_evaluated",
        )
    }


def _confirmation(state: _StepState) -> dict[str, GraphTransition]:
    return {
        "transition": GraphTransition(
            phase="confirmation",
            next_phase="confirmation",
            run_status="waiting_confirmation",
            event_code="awaiting_confirmation",
        )
    }


def _completed(state: _StepState) -> dict[str, GraphTransition]:
    return {
        "transition": GraphTransition(
            phase="completed",
            next_phase="completed",
            run_status="completed",
            event_code="read_completed",
        )
    }


def _failed(state: _StepState) -> dict[str, GraphTransition]:
    return {
        "transition": GraphTransition(
            phase="failed",
            next_phase="failed",
            run_status="failed",
            event_code="failed",
        )
    }


def _cancelled(state: _StepState) -> dict[str, GraphTransition]:
    return {
        "transition": GraphTransition(
            phase="cancelled",
            next_phase="cancelled",
            run_status="cancelled",
            event_code="cancelled",
        )
    }


def _select(state: _StepState) -> Phase:
    return state["cursor"].phase


@lru_cache(maxsize=1)
def _graph() -> CompiledStateGraph[_StepState, None, _StepState, _StepState]:
    graph = StateGraph(_StepState)
    nodes = {
        "route": _route,
        "retrieve": _retrieve,
        "tool": _tool,
        "confirmation": _confirmation,
        "completed": _completed,
        "failed": _failed,
        "cancelled": _cancelled,
    }
    for name, operation in nodes.items():
        graph.add_node(name, operation)
        graph.add_edge(name, END)
    graph.add_conditional_edges(START, _select, {name: name for name in nodes})
    return graph.compile(checkpointer=False, store=None, cache=None, debug=False)


def disable_external_tracing() -> None:
    """This runtime never exports telemetry, including legacy framework settings.

    These are process-local settings, deliberately not restored: all workflow
    invocations in this process share the no-export policy. Empty ContextVars
    separately prevent a parent Runnable callback or trace object being inherited.
    """
    for name in (
        "LANGCHAIN_TRACING",
        "LANGCHAIN_HANDLER",
        "LANGCHAIN_TRACING_V2",
        "LANGSMITH_TRACING",
        "LANGSMITH_TRACING_V2",
        "LANGCHAIN_CALLBACKS_BACKGROUND",
    ):
        os.environ[name] = "false"
    os.environ["OTEL_SDK_DISABLED"] = "true"


def _invoke(state: GraphState) -> GraphTransition:
    with tracing_context(enabled=False):
        result = _graph().invoke(
            {"cursor": state},
            config={
                "callbacks": [],
                "recursion_limit": GRAPH_RECURSION_LIMIT,
                "max_concurrency": 1,
            },
        )
    return GraphTransition.model_validate(
        result["transition"].model_dump(), strict=True
    )


def advance(state: GraphState) -> GraphTransition:
    """Caller owns authority, context expiry, durable budgets and persistence.

    No RunnableConfig, callbacks, tools or trace destination can be supplied by
    request data. Each invocation executes one node without retries or effects.
    """
    if not isinstance(state, GraphState):
        raise ValueError("A validated graph state is required")
    validated = GraphState.model_validate(state.model_dump(), strict=True)
    get_skill(version=validated.skill_version)
    disable_external_tracing()
    return Context().run(_invoke, validated)
