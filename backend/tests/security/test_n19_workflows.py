"""Local CI privilege checks; these do not prove remote cloud denial."""

import json
import re

import pytest

from app.db.migrate import ROOT


@pytest.mark.parametrize("name", ["ci.yml", "proof.yml"])
def test_existing_workflows_have_no_deploy_identity_or_privileged_pr_event(
    name: str,
) -> None:
    workflow = json.loads((ROOT / ".github/workflows" / name).read_text())
    assert set(workflow["on"]) == {"pull_request", "push", "workflow_dispatch"}
    assert workflow["permissions"] == {"contents": "read"}
    for job in workflow["jobs"].values():
        assert not job.get("permissions")
        assert not job.get("environment")
        assert 0 < job["timeout-minutes"] <= 20
        for step in job["steps"]:
            assert "secrets." not in json.dumps(step)
            if "uses" in step:
                assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", step["uses"])
            if step.get("uses", "").startswith("actions/checkout@"):
                assert step["with"]["persist-credentials"] is False
