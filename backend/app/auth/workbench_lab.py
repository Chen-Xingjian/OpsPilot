"""Owned loopback HTTPS rehearsal; synthetic identity, real database boundaries."""

import argparse
import hmac
import ipaddress
import os
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager, nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import FrameType
from urllib.parse import urlencode

import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi import FastAPI
from sqlalchemy import Engine, create_engine
from sqlalchemy.exc import SQLAlchemyError

from app.answers.generation import Generator
from app.auth.config import AuthConfig
from app.auth.pages import mount_frontend
from app.auth.provider import AuthFailure, Identity
from app.auth.store import SessionStore, digest
from app.config import Settings
from app.db import models as m
from app.db.fixtures import import_fixtures
from app.db.local import database
from app.db.migrate import ROOT, local_url, migrate
from app.observability import Telemetry
from app.retrieval.ingest import ingest

ACTORS = {"service": "syn-actor-a-01", "analyst": "syn-actor-a-04"}


class LocalProvider:
    """CLI-only provider substitute; no network, JWT or Cognito proof is claimed."""

    def __init__(self, config: AuthConfig, subject: str) -> None:
        self.config = config
        self.subject = subject
        self._codes: dict[str, tuple[str, str, float]] = {}
        self._lock = threading.Lock()

    def authorization_url(self, state: str, nonce: str, verifier: str) -> str:
        code = secrets.token_urlsafe(32)
        with self._lock:
            now = time.monotonic()
            self._codes = {
                key: value for key, value in self._codes.items() if value[2] > now
            }
            if len(self._codes) >= 64:
                raise AuthFailure()
            self._codes[digest(code)] = (digest(verifier), digest(nonce), now + 300)
        return (
            self.config.callback_url + "?" + urlencode({"state": state, "code": code})
        )

    def exchange(self, code: str, verifier: str, nonce_hash: str) -> Identity:
        with self._lock:
            pending = self._codes.pop(digest(code), None)
        if (
            pending is None
            or pending[2] <= time.monotonic()
            or not hmac.compare_digest(pending[0], digest(verifier))
            or not hmac.compare_digest(pending[1], nonce_hash)
        ):
            raise AuthFailure()
        return Identity(
            self.subject,
            datetime.now(UTC) + timedelta(seconds=self.config.session_seconds),
        )


def certificate(directory: Path) -> tuple[Path, Path]:
    """Create a short-lived, untrusted loopback certificate; never alter trust."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "OpsPilot local lab")])
    now = datetime.now(UTC)
    issued = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=2))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .sign(private_key, hashes.SHA256())
    )
    key_path, cert_path = directory / "key.pem", directory / "cert.pem"
    for path, content in (
        (
            key_path,
            private_key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ),
        ),
        (cert_path, issued.public_bytes(serialization.Encoding.PEM)),
    ):
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
    return cert_path, key_path


def build_lab(
    engine: Engine,
    origin: str,
    actor: str,
    seconds: int,
    *,
    analytics_engine: Engine | None = None,
    telemetry: Telemetry | None = None,
    answer_generator: Generator | None = None,
) -> FastAPI:
    """Called only for an owned migrated database by the local CLI or tests."""
    from app.main import create_app

    if actor not in ACTORS:
        raise ValueError("Unknown synthetic actor")
    configuration = AuthConfig(
        issuer="https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_Local",
        client_id="localrehearsal",
        domain="https://local-rehearsal.auth.ap-southeast-1.amazoncognito.com",
        origin=origin,
        database_url=engine.url.render_as_string(hide_password=False),
        session_seconds=seconds,
    )
    subject = "local-rehearsal-" + ACTORS[actor]
    application = create_app(
        Settings("development", False),
        auth_config=configuration,
        auth_store=SessionStore(engine),
        auth_provider=LocalProvider(configuration, subject),
        auth_mode="local_rehearsal",
        analytics_engine=analytics_engine,
        telemetry=telemetry,
        answer_generator=answer_generator,
    )
    mount_frontend(application, origin)
    with engine.begin() as connection:
        updated = connection.execute(
            m.users.update()
            .where(m.users.c.id == ACTORS[actor])
            .values(identity_subject=subject)
        )
        if updated.rowcount != 1:
            raise ValueError("Synthetic fixture actor is missing")
    return application


class LabServer(uvicorn.Server):
    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets)
        if self.started:
            print(
                f"Workbench ready at https://127.0.0.1:{self.config.port}/workbench",
                flush=True,
            )


@contextmanager
def owned_worker(url: str) -> Iterator[None]:
    """Own one separate worker process for this explicitly enabled local lab."""
    target = local_url(url).render_as_string(hide_password=False)
    process = subprocess.Popen(
        [sys.executable, "-m", "app.worker", "--worker-id", "workbench-lab-worker"],
        cwd=ROOT,
        env={
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": f"{ROOT / 'backend'}:{ROOT}",
            "OPSPILOT_DATABASE_URL": target,
            "OPSPILOT_ENV": "development",
            "LANGSMITH_TRACING": "false",
            "LANGCHAIN_TRACING_V2": "false",
        },
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        print(
            "Owned local worker started; tickets require explicit confirmation.",
            flush=True,
        )
        yield
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=12)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        elif process.returncode:
            print(
                "Owned local worker stopped unexpectedly; check local dependencies.",
                flush=True,
            )
        print("Owned local worker stopped.", flush=True)


def _interrupt(signum: int, frame: FrameType | None) -> None:
    raise KeyboardInterrupt


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8443)
    parser.add_argument("--actor", choices=tuple(ACTORS), default="service")
    parser.add_argument("--session-seconds", type=int, default=1200)
    parser.add_argument(
        "--worker", action="store_true", help="Run an owned local durable worker"
    )
    parser.add_argument(
        "--analytics",
        action="store_true",
        help="Enable scoped analytics through an owned restricted database login",
    )
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("--port must be between 1024 and 65535")
    if not 60 <= args.session_seconds <= 3600:
        parser.error("--session-seconds must be between 60 and 3600")
    if (
        os.environ.get("OPSPILOT_AUTH_ENABLED", "false") != "false"
        or os.environ.get("OPSPILOT_DEV_IDENTITY", "false") != "false"
    ):
        parser.error(
            "Use a clean terminal with real auth and legacy demo modes disabled"
        )
    original = signal.signal(signal.SIGTERM, _interrupt)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", args.port))
            listener.listen(128)
            with (
                tempfile.TemporaryDirectory(prefix="opspilot-n11-https-") as temporary,
                database() as local,
            ):
                print("Owned disposable PostgreSQL database ready.", flush=True)
                migrate(local.url)
                engine = create_engine(
                    local.url,
                    hide_parameters=True,
                    connect_args={"hostaddr": "127.0.0.1", "connect_timeout": 5},
                )
                try:
                    with engine.begin() as connection:
                        import_fixtures(connection, ROOT / "data/processed/n05")
                        result = ingest(connection, ROOT / "data/processed/n05")
                    print(f"Imported {result['inserted']} policy passages.", flush=True)
                    origin = f"https://127.0.0.1:{args.port}"
                    with ExitStack() as resources:
                        analytics_engine = None
                        if args.analytics:
                            from app.analytics.local import local_reader

                            analytics_engine = resources.enter_context(
                                local_reader(engine)
                            )
                            print(
                                "Restricted analytics reader ready; "
                                "aggregate queries only.",
                                flush=True,
                            )
                            print(f"Analytics page: {origin}/analytics", flush=True)
                        application = build_lab(
                            engine,
                            origin,
                            args.actor,
                            args.session_seconds,
                            analytics_engine=analytics_engine,
                        )
                        cert, key = certificate(Path(temporary))
                        print(
                            f"Synthetic {args.actor} identity only; "
                            "no Cognito or model calls. A temporary self-signed "
                            "certificate is used; system trust is unchanged. "
                            "Press Ctrl+C to remove this owned database "
                            "and certificate.",
                            flush=True,
                        )
                        with owned_worker(local.url) if args.worker else nullcontext():
                            LabServer(
                                uvicorn.Config(
                                    application,
                                    host="127.0.0.1",
                                    port=args.port,
                                    ssl_certfile=str(cert),
                                    ssl_keyfile=str(key),
                                    proxy_headers=False,
                                    access_log=False,
                                    log_level="error",
                                    timeout_graceful_shutdown=10,
                                )
                            ).run(sockets=[listener])
                finally:
                    engine.dispose()
        print("Owned disposable database and HTTPS certificate removed.", flush=True)
    except KeyboardInterrupt:
        print("Local workbench stopped. Check any cleanup warning above.", flush=True)
    except (RuntimeError, ValueError, OSError, SQLAlchemyError) as error:
        print(
            f"Local workbench failed ({type(error).__name__}). "
            "Check Docker Desktop, the built frontend and the selected local port. "
            "No session secret or database URL is printed.",
            file=sys.stderr,
        )
        sys.exit(1)
    finally:
        signal.signal(signal.SIGTERM, original)


if __name__ == "__main__":
    main()
