"""Shared PostgreSQL login state and sessions, without provider-token storage."""

import hashlib
import hmac
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import cast

from sqlalchemy import Connection, Engine, RowMapping, func, select

from app.db import models as m


@dataclass(frozen=True)
class PendingLogin:
    verifier: str = field(repr=False)
    nonce_hash: str


@dataclass(frozen=True)
class SessionIdentity:
    user_id: str
    org_id: str
    role: str
    session_id: str
    expires_at: datetime


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _now(connection: Connection) -> datetime:
    return cast(datetime, connection.scalar(select(func.clock_timestamp())))


def _membership(connection: Connection, user_id: str) -> RowMapping | None:
    # Lock the parent before membership rows so concurrent mapping changes cannot
    # produce a partially observed login. Every lookup rechecks current mapping.
    connection.execute(
        select(m.users.c.id).where(m.users.c.id == user_id).with_for_update()
    ).one()
    rows = (
        connection.execute(
            select(m.memberships)
            .where(m.memberships.c.user_id == user_id)
            .order_by(m.memberships.c.org_id)
            .with_for_update()
        )
        .mappings()
        .all()
    )
    # Lock inactive mappings too: activating an existing second membership must
    # serialize with authorization just as changing the current role does.
    active = [row for row in rows if row["active"]]
    return active[0] if len(active) == 1 else None


class SessionStore:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def begin_login(self, state: str, binding: str, nonce: str, verifier: str) -> None:
        with self.engine.begin() as connection:
            now = _now(connection)
            connection.execute(
                m.login_attempts.delete().where(m.login_attempts.c.expires_at <= now)
            )
            connection.execute(
                m.login_attempts.insert().values(
                    state_hash=digest(state),
                    binding_hash=digest(binding),
                    nonce_hash=digest(nonce),
                    verifier=verifier,
                    created_at=now,
                    expires_at=now + timedelta(minutes=5),
                )
            )

    def consume_login(self, state: str, binding: str) -> PendingLogin | None:
        with self.engine.begin() as connection:
            # Lock first, then check database time: a callback that waited behind
            # another transaction must not consume an attempt after its expiry.
            existing = connection.execute(
                select(m.login_attempts.c.state_hash)
                .where(
                    m.login_attempts.c.state_hash == digest(state),
                    m.login_attempts.c.binding_hash == digest(binding),
                )
                .with_for_update()
            ).one_or_none()
            if existing is None:
                return None
            row = (
                connection.execute(
                    m.login_attempts.delete()
                    .where(
                        m.login_attempts.c.state_hash == digest(state),
                        m.login_attempts.c.binding_hash == digest(binding),
                        m.login_attempts.c.expires_at > func.clock_timestamp(),
                    )
                    .returning(
                        m.login_attempts.c.verifier,
                        m.login_attempts.c.nonce_hash,
                    )
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                return None
            return PendingLogin(verifier=row["verifier"], nonce_hash=row["nonce_hash"])

    def create_session(
        self,
        subject: str,
        token: str,
        csrf: str,
        identity_expires_at: datetime,
        max_seconds: int,
        previous_token: str | None = None,
    ) -> SessionIdentity | None:
        if identity_expires_at.tzinfo is None or not 0 < max_seconds <= 86400:
            raise ValueError("Session lifetime must be bounded with a timezone")
        with self.engine.begin() as connection:
            # Lock sessions before users consistently with lookup/revoke.
            if previous_token is not None:
                connection.execute(
                    select(m.sessions.c.id)
                    .where(m.sessions.c.token_hash == digest(previous_token))
                    .with_for_update()
                ).all()
            user_id = connection.scalar(
                select(m.users.c.id)
                .where(m.users.c.identity_subject == subject)
                .with_for_update()
            )
            if user_id is None:
                return None
            member = _membership(connection, user_id)
            if member is None:
                return None
            now = _now(connection)
            expires_at = min(now + timedelta(seconds=max_seconds), identity_expires_at)
            if expires_at <= now:
                return None
            session_id = "session-" + uuid.uuid4().hex
            connection.execute(
                m.sessions.insert().values(
                    id=session_id,
                    org_id=member["org_id"],
                    user_id=user_id,
                    token_hash=digest(token),
                    csrf_hash=digest(csrf),
                    created_at=now,
                    expires_at=expires_at,
                )
            )
            if previous_token is not None:
                connection.execute(
                    m.sessions.update()
                    .where(
                        m.sessions.c.token_hash == digest(previous_token),
                        m.sessions.c.revoked_at.is_(None),
                    )
                    .values(revoked_at=now)
                )
            return SessionIdentity(
                user_id=user_id,
                org_id=member["org_id"],
                role=member["role"],
                session_id=session_id,
                expires_at=expires_at,
            )

    @staticmethod
    def _live_session(
        connection: Connection, token: str
    ) -> tuple[RowMapping, SessionIdentity] | None:
        row = (
            connection.execute(
                select(m.sessions)
                .where(
                    m.sessions.c.token_hash == digest(token),
                    m.sessions.c.revoked_at.is_(None),
                    m.sessions.c.csrf_hash.is_not(None),
                    m.sessions.c.expires_at > func.clock_timestamp(),
                )
                .with_for_update()
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return None
        member = _membership(connection, row["user_id"])
        if member is None or member["org_id"] != row["org_id"]:
            return None
        # The previous locks may have waited. Recheck expiry using database time.
        if row["expires_at"] <= _now(connection):
            return None
        return row, SessionIdentity(
            user_id=row["user_id"],
            org_id=row["org_id"],
            role=member["role"],
            session_id=row["id"],
            expires_at=row["expires_at"],
        )

    @staticmethod
    def identity_by_id(
        connection: Connection, session_id: str
    ) -> SessionIdentity | None:
        """Trusted worker lookup; a stored session ID never authorizes a new login."""
        row = (
            connection.execute(
                select(m.sessions)
                .where(
                    m.sessions.c.id == session_id,
                    m.sessions.c.revoked_at.is_(None),
                    m.sessions.c.csrf_hash.is_not(None),
                    m.sessions.c.expires_at > func.clock_timestamp(),
                )
                .with_for_update()
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return None
        member = _membership(connection, row["user_id"])
        if (
            member is None
            or member["org_id"] != row["org_id"]
            or row["expires_at"] <= _now(connection)
        ):
            return None
        return SessionIdentity(
            user_id=row["user_id"],
            org_id=row["org_id"],
            role=member["role"],
            session_id=row["id"],
            expires_at=row["expires_at"],
        )

    def lookup(self, token: str) -> SessionIdentity | None:
        with self.engine.begin() as connection:
            return self.identity(connection, token)

    def identity(self, connection: Connection, token: str) -> SessionIdentity | None:
        """Lock live authority within the caller's protected-read transaction."""
        live = self._live_session(connection, token)
        return live[1] if live is not None else None

    def revoke(self, token: str, csrf: str) -> bool:
        with self.engine.begin() as connection:
            live = self._live_session(connection, token)
            if live is None or not hmac.compare_digest(
                live[0]["csrf_hash"], digest(csrf)
            ):
                return False
            connection.execute(
                m.sessions.update()
                .where(m.sessions.c.id == live[1].session_id)
                .values(revoked_at=_now(connection))
            )
            return True
