"""Disposable PostgreSQL containers; no shared targets or mounted user data."""

import os
import secrets
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import OperationalError

IMAGE = (
    "pgvector/pgvector:0.8.7-pg18-trixie@"
    "sha256:9d9c930220cb9bf2f956d10a8f909cf9973d9672ca0278aef2c1e6facccad2e0"
)


def _command(
    args: list[str], environment: dict[str, str], *, interactive: bool = False
) -> str:
    result = subprocess.run(
        ["docker", *args],
        env=environment,
        capture_output=not interactive,
        text=True,
        timeout=None if interactive else 240,
    )
    if result.returncode:
        raise RuntimeError(
            "Docker command failed; verify Docker Desktop and image availability"
        )
    return (result.stdout or "").strip()


@dataclass(frozen=True)
class LocalDocker:
    """A verified endpoint pinned independently of later context/environment changes."""

    endpoint: str
    environment: dict[str, str]

    @classmethod
    def resolve(cls) -> "LocalDocker":
        environment = dict(os.environ)
        context = environment.get("DOCKER_CONTEXT")
        if context:
            # Docker gives DOCKER_CONTEXT precedence over DOCKER_HOST.
            endpoint = _command(
                [
                    "context",
                    "inspect",
                    context,
                    "--format",
                    "{{.Endpoints.docker.Host}}",
                ],
                environment,
            )
        elif environment.get("DOCKER_HOST"):
            endpoint = environment["DOCKER_HOST"]
        else:
            endpoint = _command(
                ["context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
                environment,
            )
        if not endpoint.startswith("unix:///") or len(endpoint) <= len("unix:///"):
            raise RuntimeError("Only a local Unix-socket Docker engine is allowed")
        environment.pop("DOCKER_CONTEXT", None)
        environment.pop("DOCKER_HOST", None)
        return cls(endpoint, environment)

    def run(
        self,
        *args: str,
        additions: dict[str, str] | None = None,
        interactive: bool = False,
    ) -> str:
        return _command(
            ["--host", self.endpoint, *args],
            {**self.environment, **(additions or {})},
            interactive=interactive,
        )

    def remove_owned(self, name: str, owner: str) -> None:
        """Recover by name, removing only this invocation's owned container."""
        container = self.run(
            "container",
            "ls",
            "--all",
            "--filter",
            f"name=^/{name}$",
            "--format",
            "{{.ID}}",
        )
        if not container:
            return
        actual_owner = self.run(
            "inspect",
            "--format",
            '{{index .Config.Labels "opspilot.owner"}}',
            container,
        )
        if actual_owner != owner:
            raise RuntimeError(
                "Disposable database ownership mismatch; refusing removal"
            )
        self.run("rm", "--force", "--volumes", container)


@dataclass(frozen=True)
class LocalDatabase:
    container: str
    url: str
    version: str
    docker: LocalDocker
    owner: str = ""
    scope: str = "n07-disposable"


@contextmanager
def database(
    *,
    scope: str = "n07-disposable",
    on_reserved: Callable[[str, str, LocalDocker], None] | None = None,
) -> Iterator[LocalDatabase]:
    """Create an owned instance; also clean up uncertain creation outcomes."""
    if scope not in {"n07-disposable", "n28-source", "n28-restore", "n28-failure"}:
        raise ValueError("Unknown disposable database scope")
    docker = LocalDocker.resolve()
    password = secrets.token_urlsafe(32)
    prefix = "opspilot-n07-" if scope == "n07-disposable" else f"opspilot-{scope}-"
    name = prefix + uuid.uuid4().hex
    owner = secrets.token_hex(16)
    failure: BaseException | None = None
    if on_reserved is not None:
        on_reserved(name, owner, docker)
    try:
        container = docker.run(
            "run",
            "--detach",
            "--name",
            name,
            "--label",
            "opspilot.scope=" + scope,
            "--label",
            "opspilot.owner=" + owner,
            "--publish",
            "127.0.0.1::5432",
            "--env",
            "POSTGRES_PASSWORD",
            "--env",
            "POSTGRES_DB=opspilot_n07_local",
            "--tmpfs",
            "/var/lib/postgresql",
            IMAGE,
            additions={"POSTGRES_PASSWORD": password},
        )
        port = int(docker.run("port", container, "5432/tcp").rsplit(":", 1)[1])
        url = URL.create(
            "postgresql+psycopg",
            username="postgres",
            password=password,
            host="127.0.0.1",
            port=port,
            database="opspilot_n07_local",
        )
        engine = create_engine(
            url, connect_args={"connect_timeout": 2, "hostaddr": "127.0.0.1"}
        )
        try:
            for attempt in range(60):
                try:
                    with engine.connect() as connection:
                        version = str(
                            connection.execute(text("SELECT version()")).scalar_one()
                        )
                    break
                except OperationalError:
                    if attempt == 59:
                        raise RuntimeError(
                            "Local PostgreSQL readiness timed out"
                        ) from None
                    time.sleep(0.5)
            yield LocalDatabase(
                container,
                url.render_as_string(hide_password=False),
                version,
                docker,
                owner,
                scope,
            )
        finally:
            engine.dispose()
    except BaseException as error:
        failure = error
        raise
    finally:
        try:
            docker.remove_owned(name, owner)
        except Exception:
            if failure is None:
                raise
            print(
                f"Cleanup failed for disposable database {name}; "
                "inspect its ownership before removing it.",
                file=sys.stderr,
            )
