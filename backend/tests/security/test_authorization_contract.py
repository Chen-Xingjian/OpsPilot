"""New capabilities must opt in explicitly and cannot be supplied as role text."""

import pytest

from app.authz.policy import workflows


@pytest.mark.parametrize(
    "role", ["", "administrator", "root", "service,admin", "ADMIN"]
)
def test_unrecognized_roles_have_no_workflow_capability(role: str) -> None:
    assert workflows(role) == frozenset()
