"""Tests use an explicit local, synthetic snapshot."""

from collections.abc import Callable

import pytest
from fastapi import FastAPI

from app.answers.fake import AnswerAdapter
from app.config import Settings
from app.main import create_app
from app.orders.fixtures import FixtureSnapshot, load_snapshot


@pytest.fixture(autouse=True)
def isolated_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPSPILOT_ENV", raising=False)
    monkeypatch.delenv("OPSPILOT_DEV_IDENTITY", raising=False)


@pytest.fixture(scope="session")
def verified_snapshot() -> FixtureSnapshot:
    return load_snapshot()


@pytest.fixture
def local_app(
    monkeypatch: pytest.MonkeyPatch, verified_snapshot: FixtureSnapshot
) -> Callable[[AnswerAdapter | None], FastAPI]:
    monkeypatch.setattr("app.main.load_snapshot", lambda _: verified_snapshot)

    def build(adapter: AnswerAdapter | None = None) -> FastAPI:
        return create_app(Settings("development", True), adapter=adapter)

    return build
