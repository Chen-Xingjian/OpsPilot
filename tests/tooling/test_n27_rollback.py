"""Rollback must restore desired Git state, preserve failure evidence and stay local."""

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from scripts import rollback_rehearsal as rollback
from scripts.container_rehearsal import Rehearsal


def values() -> dict[str, Any]:
    return {
        "bootstrap": {"enabled": True},
        "runtime": {"environment": {"OPSPILOT_AUTH_ENABLED": "true"}},
        "images": {"backend": {"repository": "local", "tag": "owned"}},
    }


def test_original_rehearsal_hook_remains_opt_in() -> None:
    assert Rehearsal.after_business(object(), object()) is False  # type: ignore[arg-type]


def test_good_and_failed_values_do_not_modify_the_baseline_or_initialize_again() -> (
    None
):
    original = values()
    stable = rollback.stable_values(original)
    failed = rollback.failed_values(stable)
    assert original["bootstrap"]["enabled"] is True
    assert stable["bootstrap"]["enabled"] is False
    assert failed["bootstrap"]["enabled"] is False
    assert stable["runtime"]["environment"]["OPSPILOT_AUTH_ENABLED"] == "true"
    assert failed["runtime"]["environment"]["OPSPILOT_AUTH_ENABLED"] == "false"
    assert stable["images"] == failed["images"]
    with pytest.raises(ValueError):
        rollback.failed_values(original)


def test_bad_starting_configuration_is_not_a_verified_baseline() -> None:
    source = values()
    source["runtime"]["environment"]["OPSPILOT_AUTH_ENABLED"] = "false"
    with pytest.raises(ValueError):
        rollback.stable_values(source)


def test_git_environment_cannot_redirect_repository_index_hooks_or_transport() -> None:
    env = rollback.git_environment(
        {
            "PATH": "/usr/bin:/bin",
            "GIT_DIR": "/wrong",
            "GIT_WORK_TREE": "/wrong",
            "GIT_INDEX_FILE": "/wrong",
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "core.hooksPath",
            "GIT_CONFIG_VALUE_0": "/wrong",
            "GIT_SSH_COMMAND": "wrong",
        }
    )
    assert set(env) == {
        "PATH",
        "GIT_CONFIG_GLOBAL",
        "GIT_CONFIG_NOSYSTEM",
        "GIT_TERMINAL_PROMPT",
    }
    assert env["GIT_CONFIG_GLOBAL"] == "/dev/null"


def test_actual_owned_git_revert_restores_exact_bytes_without_remote(
    tmp_path: Path,
) -> None:
    repo = rollback.DesiredRepository(tmp_path / "desired", {"PATH": "/usr/bin:/bin"})
    stable = rollback.stable_values(values())
    good = repo.commit(stable, "Synthetic baseline")
    original = (repo.path / "values.json").read_bytes()
    bad = repo.commit(rollback.failed_values(stable), "Synthetic fault")
    assert repo.values()["runtime"]["environment"]["OPSPILOT_AUTH_ENABLED"] == "false"
    reverted = repo.revert(bad)
    assert len({good, bad, reverted}) == 3
    assert repo.command("rev-parse", "HEAD^") == bad
    assert repo.command("remote") == ""
    assert repo.command("config", "user.email") == "local-rehearsal@example.invalid"
    assert repo.command("config", "core.hooksPath") == "/dev/null"
    assert repo.command("config", "commit.gpgSign") == "false"
    assert (repo.path / "values.json").read_bytes() == original
    assert repo.values() == stable
    with pytest.raises(ValueError):
        rollback.DesiredRepository(repo.path, {})
    with pytest.raises(ValueError):
        repo.revert("HEAD~1")


def test_reconcile_rejects_bootstrap_recreation(tmp_path: Path) -> None:
    repo = rollback.DesiredRepository(tmp_path / "desired", {"PATH": "/usr/bin:/bin"})
    repo.commit(values(), "Unsafe synthetic state")
    with pytest.raises(ValueError):
        repo.values()


def deployment() -> dict[str, Any]:
    return {
        "metadata": {"generation": 4},
        "spec": {
            "replicas": 1,
            "template": {
                "metadata": {"annotations": {"checksum/config": "good"}},
                "spec": {"containers": [{"image": "local:owned"}]},
            },
        },
        "status": {
            "observedGeneration": 4,
            "updatedReplicas": 1,
            "readyReplicas": 1,
            "availableReplicas": 1,
            "replicas": 1,
        },
    }


@pytest.mark.parametrize(
    "field,value",
    [
        ("observedGeneration", 3),
        ("updatedReplicas", 0),
        ("readyReplicas", 0),
        ("availableReplicas", 0),
        ("replicas", 2),
    ],
)
def test_surviving_old_replica_cannot_fake_recovered_current_generation(
    field: str, value: int
) -> None:
    raw = deployment()
    assert rollback.deployment_restored(raw, "local:owned", "good")
    raw["status"][field] = value
    assert not rollback.deployment_restored(raw, "local:owned", "good")


def test_worker_image_check_observes_worker_pods_separately_from_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rehearsal = object.__new__(rollback.RollbackRehearsal)
    images = {"api": "sha256:" + "a" * 64, "worker": "sha256:" + "b" * 64}

    def kubectl(*args: str) -> str:
        selector = args[args.index("-l") + 1]
        component = selector.removeprefix("app.kubernetes.io/name=opspilot-")
        container = {"imageID": images[component], "ready": True}
        return json.dumps({"items": [{"status": {"containerStatuses": [container]}}]})

    monkeypatch.setattr(rehearsal, "kubectl", kubectl)
    baseline_worker = rehearsal.image_identity(rehearsal.pods("worker"))
    assert baseline_worker == [images["worker"]]
    assert rehearsal.image_identity(rehearsal.pods()) == [images["api"]]
    images["worker"] = "sha256:" + "c" * 64
    assert rehearsal.image_identity(rehearsal.pods("worker")) != baseline_worker


def test_changed_image_or_config_is_not_restored() -> None:
    raw = deployment()
    assert not rollback.deployment_restored(raw, "other:owned", "good")
    assert not rollback.deployment_restored(raw, "local:owned", "bad")
    changed = copy.deepcopy(raw)
    changed["spec"]["replicas"] = 0
    assert not rollback.deployment_restored(changed, "local:owned", "good")


def test_output_is_immediate_owned_private_and_non_overwriting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rollback, "ROOT", tmp_path)
    (tmp_path / "qa").mkdir()
    path = tmp_path / "qa/n27-rollback-first"
    assert rollback.output_directory(path) == path
    assert path.stat().st_mode & 0o777 == 0o700
    with pytest.raises(FileExistsError):
        rollback.output_directory(path)
    with pytest.raises(ValueError):
        rollback.output_directory(tmp_path / "outside")
    with pytest.raises(ValueError):
        rollback.output_directory(tmp_path / "qa/n27-rollback-child/nested")
    (tmp_path / "qa/n27-rollback-link").symlink_to(tmp_path / "outside")
    with pytest.raises(ValueError):
        rollback.output_directory(tmp_path / "qa/n27-rollback-link")


@pytest.mark.parametrize("binding_matches", [True, False])
def test_image_cleanup_removes_only_fresh_owned_tags_with_matching_source(
    monkeypatch: pytest.MonkeyPatch, binding_matches: bool
) -> None:
    calls: list[tuple[str, ...]] = []
    present: set[str] = set()

    class Docker:
        def run(self, *args: str) -> str:
            calls.append(args)
            if args[:2] == ("image", "ls"):
                return (
                    "present" if args[-1].removeprefix("reference=") in present else ""
                )
            if args[:2] == ("image", "inspect"):
                return json.dumps(
                    [
                        {
                            "Id": "sha256:" + "a" * 64,
                            "Size": 123,
                            "Config": {
                                "Labels": {
                                    "org.opencontainers.image.revision": "c" * 64
                                    if binding_matches
                                    else "d" * 64
                                }
                            },
                        }
                    ]
                )
            if args[:2] == ("image", "rm"):
                present.remove(args[-1])
                return "removed"
            raise AssertionError("Unexpected Docker command")

    proof = object.__new__(rollback.RollbackRehearsal)
    proof.identity = "b" * 32
    proof.freeze = {"sha256": "c" * 64}
    proof.images_were_absent = True
    proof.observations = {}
    proof.docker = Docker()  # type: ignore[assignment]
    present.update(proof.owned_tags())
    monkeypatch.setattr(Rehearsal, "cleanup", lambda _: None)
    if binding_matches:
        proof.cleanup()
        assert not present
        assert all(x["tag_removed"] for x in proof.observations["image_cleanup"])
    else:
        with pytest.raises(ValueError, match="ownership binding"):
            proof.cleanup()
        assert len(present) == 2
    assert all("prune" not in c and "--force" not in c for c in calls)
    assert all(c[-1] in proof.owned_tags() for c in calls if c[:2] == ("image", "rm"))


def test_failed_preflight_cannot_delete_preexisting_unlabelled_image(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Docker:
        def run(self, *args: str) -> str:
            raise AssertionError(
                "Image commands must not run after failed ownership preflight"
            )

    proof = object.__new__(rollback.RollbackRehearsal)
    proof.identity = "b" * 32
    proof.freeze = {}
    proof.observations = {}
    proof.images_were_absent = False
    proof.docker = Docker()  # type: ignore[assignment]
    monkeypatch.setattr(Rehearsal, "cleanup", lambda _: None)
    proof.cleanup()
    assert proof.observations["image_cleanup"] == []
    assert "image_cleanup_skipped" in proof.observations
