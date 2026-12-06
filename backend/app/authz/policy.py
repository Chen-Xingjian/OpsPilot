"""Fixed capabilities; administrator status never bypasses object predicates."""

from types import MappingProxyType

WORKFLOWS = MappingProxyType(
    {
        "service": frozenset({"order_support"}),
        "analyst": frozenset({"service_analysis"}),
        "admin": frozenset({"order_support", "service_analysis"}),
    }
)
ORDER_ROLES = frozenset({"service", "admin"})
# Aggregate capability is separate from raw-order reads or ticket writes.
AGGREGATE_ROLES = frozenset({"service", "analyst", "admin"})
PUBLIC_EVENT_KINDS = frozenset(
    {
        "route",
        "retrieve",
        "tool",
        "confirmation",
        "queued",
        "started",
        "progress",
        "waiting_confirmation",
        "action_committed",
        "completed",
        "failed",
        "cancelled",
    }
)


def workflows(role: str) -> frozenset[str]:
    """Unknown roles have no capability, including future database roles."""
    return WORKFLOWS.get(role, frozenset())
