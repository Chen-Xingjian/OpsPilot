"""Parameter-bound object authorization under one live-authority transaction.

These methods only read. Tool guards neither schedule work nor grant permission
to perform a confirmed effect; workers and write transactions remain separate.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any, cast

from sqlalchemy import Connection, RowMapping, case, func, or_, select, text
from sqlalchemy.sql.elements import ColumnElement

from app.auth.store import SessionIdentity, SessionStore
from app.authz.policy import ORDER_ROLES, PUBLIC_EVENT_KINDS, workflows
from app.db import models as m

Record = dict[str, Any]


class AuthzError(Exception):
    """A fixed public error without identifiers, SQL or dependency details."""

    def __init__(self, status_code: int, code: str) -> None:
        messages = {
            "UNAUTHENTICATED": "A valid session is required.",
            "FORBIDDEN": "This capability is unavailable for the current role.",
            "NOT_FOUND": "The requested resource is unavailable.",
            "INVALID_REQUEST": "The request parameters are invalid.",
            "AUTH_CONTEXT_EXPIRED": "The originating authorization is unavailable.",
        }
        self.status_code = status_code
        self.code = code
        self.message = messages[code]
        super().__init__(self.message)


def _identifier(value: str, *, step: bool = False) -> None:
    pattern = (
        r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}"
        if step
        else (r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
    )
    if re.fullmatch(pattern, value) is None:
        raise AuthzError(422, "INVALID_REQUEST")


def _policy_input(region: str, as_of: datetime) -> None:
    if region not in {"SG", "MY"} or as_of.utcoffset() != timedelta(0):
        raise AuthzError(422, "INVALID_REQUEST")


def _found(row: RowMapping | None) -> Record:
    if row is None:
        raise AuthzError(404, "NOT_FOUND")
    return dict(row)


class AuthorizationService:
    """Read current server identity, then scoped objects, without a lookup gap."""

    def __init__(self, store: SessionStore) -> None:
        self.store = store

    @contextmanager
    def _transaction(self, token: str) -> Iterator[tuple[Connection, SessionIdentity]]:
        if re.fullmatch(r"[A-Za-z0-9_-]{43}", token) is None:
            raise AuthzError(401, "UNAUTHENTICATED")
        with self.store.engine.begin() as connection:
            # SET LOCAL also bounds injected/test engines; no lock can hang a
            # protected request indefinitely while authorization expires.
            connection.execute(text("SET LOCAL statement_timeout = '5s'"))
            connection.execute(text("SET LOCAL lock_timeout = '2s'"))
            identity = self.store.identity(connection, token)
            if identity is None:
                raise AuthzError(401, "UNAUTHENTICATED")
            if not workflows(identity.role):
                raise AuthzError(403, "FORBIDDEN")
            yield connection, identity
            # Any scoped row lock may have waited beyond session expiry. No
            # result leaves the transaction until database time is rechecked.
            now = cast(datetime, connection.scalar(select(func.clock_timestamp())))
            if identity.expires_at <= now:
                raise AuthzError(401, "UNAUTHENTICATED")

    @staticmethod
    def _order_role(identity: SessionIdentity) -> None:
        if identity.role not in ORDER_ROLES:
            raise AuthzError(403, "FORBIDDEN")

    @staticmethod
    def _order(
        connection: Connection, identity: SessionIdentity, order_id: str
    ) -> Record:
        AuthorizationService._order_role(identity)
        _identifier(order_id)
        return _found(
            connection.execute(
                select(
                    m.orders.c.id,
                    m.orders.c.status,
                    m.orders.c.region,
                    m.orders.c.currency,
                    m.orders.c.amount,
                    m.orders.c.created_at,
                    m.orders.c.promised_at,
                    m.orders.c.delivered_at,
                    m.orders.c.cancelled_at,
                )
                .where(
                    m.orders.c.id == order_id,
                    m.orders.c.org_id == identity.org_id,
                    m.orders.c.owner_user_id == identity.user_id,
                )
                .with_for_update(read=True)
            )
            .mappings()
            .one_or_none()
        )

    def order(self, token: str, order_id: str) -> Record:
        with self._transaction(token) as (connection, identity):
            result = self._order(connection, identity, order_id)
        return result

    @staticmethod
    def _policy_scope(
        identity: SessionIdentity, region: str, as_of: datetime
    ) -> tuple[ColumnElement[bool], ...]:
        _policy_input(region, as_of)
        return (
            m.policies.c.org_id == identity.org_id,
            m.policies.c.region == region,
            m.policies.c.acl_roles.any(identity.role),
            m.policies.c.status == "published",
            m.policies.c.valid_from <= as_of,
            or_(m.policies.c.valid_to.is_(None), m.policies.c.valid_to > as_of),
        )

    @staticmethod
    def _policy_columns() -> list[Any]:
        return [
            m.policies.c.document_id,
            m.policies.c.version,
            m.policies.c.region,
            m.policies.c.title,
            m.policies.c.status,
            m.policies.c.source_path,
            m.policies.c.source_sha256,
            m.policies.c.valid_from,
            m.policies.c.valid_to,
        ]

    def policy(
        self, token: str, document_id: str, version: int, region: str, as_of: datetime
    ) -> Record:
        with self._transaction(token) as (connection, identity):
            _identifier(document_id)
            if isinstance(version, bool) or not 1 <= version <= 2**31 - 1:
                raise AuthzError(422, "INVALID_REQUEST")
            result = _found(
                connection.execute(
                    select(*self._policy_columns())
                    .where(
                        *self._policy_scope(identity, region, as_of),
                        m.policies.c.document_id == document_id,
                        m.policies.c.version == version,
                    )
                    .with_for_update(read=True)
                )
                .mappings()
                .one_or_none()
            )
        return result

    @classmethod
    def _policies(
        cls,
        connection: Connection,
        identity: SessionIdentity,
        region: str,
        as_of: datetime,
    ) -> list[Record]:
        rows = connection.execute(
            select(*cls._policy_columns())
            .where(*cls._policy_scope(identity, region, as_of))
            .order_by(m.policies.c.document_id, m.policies.c.version)
            .limit(50)
            .with_for_update(read=True)
        ).mappings()
        return [dict(row) for row in rows]

    def policies(self, token: str, region: str, as_of: datetime) -> list[Record]:
        with self._transaction(token) as (connection, identity):
            result = self._policies(connection, identity, region, as_of)
        return result

    def ticket(self, token: str, ticket_id: str) -> Record:
        with self._transaction(token) as (connection, identity):
            self._order_role(identity)
            _identifier(ticket_id)
            result = _found(
                connection.execute(
                    select(
                        m.tickets.c.id,
                        m.tickets.c.run_id,
                        m.tickets.c.order_id,
                        m.tickets.c.category,
                        m.tickets.c.created_at,
                    )
                    .where(
                        m.tickets.c.id == ticket_id,
                        m.tickets.c.org_id == identity.org_id,
                        m.tickets.c.user_id == identity.user_id,
                    )
                    .with_for_update(read=True)
                )
                .mappings()
                .one_or_none()
            )
        return result

    @staticmethod
    def _run(
        connection: Connection,
        identity: SessionIdentity,
        run_id: str,
        *,
        originating_session: bool = False,
    ) -> Record:
        _identifier(run_id)
        predicates = [
            m.runs.c.id == run_id,
            m.runs.c.org_id == identity.org_id,
            m.runs.c.user_id == identity.user_id,
            m.runs.c.workflow.in_(sorted(workflows(identity.role))),
        ]
        if originating_session:
            predicates.append(m.runs.c.session_id == identity.session_id)
        return _found(
            connection.execute(
                select(
                    m.runs.c.id, m.runs.c.workflow, m.runs.c.status, m.runs.c.created_at
                )
                .where(*predicates)
                .with_for_update(read=True)
            )
            .mappings()
            .one_or_none()
        )

    def run(self, token: str, run_id: str) -> Record:
        with self._transaction(token) as (connection, identity):
            result = self._run(connection, identity, run_id)
        return result

    def events(self, token: str, run_id: str, after: int = 0) -> list[Record]:
        with self._transaction(token) as (connection, identity):
            if isinstance(after, bool) or not 0 <= after <= 2**63 - 1:
                raise AuthzError(422, "INVALID_REQUEST")
            self._run(connection, identity, run_id, originating_session=True)
            # Unknown internal event names can contain sensitive data too.
            # Preserve their cursor while projecting only a fixed public label.
            kind = case(
                (m.events.c.kind.in_(sorted(PUBLIC_EVENT_KINDS)), m.events.c.kind),
                else_="progress",
            ).label("kind")
            rows = connection.execute(
                select(m.events.c.sequence, kind, m.events.c.created_at)
                .where(
                    m.events.c.run_id == run_id,
                    m.events.c.org_id == identity.org_id,
                    m.events.c.user_id == identity.user_id,
                    m.events.c.sequence > after,
                )
                .order_by(m.events.c.sequence)
                .limit(100)
                .with_for_update(read=True)
            ).mappings()
            result = [dict(row) for row in rows]
        return result

    def checkpoint(self, token: str, run_id: str, step_key: str) -> Record:
        """Internal read only; private checkpoint state must never reach HTTP."""
        with self._transaction(token) as (connection, identity):
            _identifier(step_key, step=True)
            self._run(connection, identity, run_id, originating_session=True)
            result = _found(
                connection.execute(
                    select(
                        m.checkpoints.c.step_key,
                        m.checkpoints.c.graph_version,
                        m.checkpoints.c.state_version,
                        m.checkpoints.c.lease_epoch,
                        m.checkpoints.c.state,
                        m.checkpoints.c.created_at,
                    )
                    .where(
                        m.checkpoints.c.run_id == run_id,
                        m.checkpoints.c.org_id == identity.org_id,
                        m.checkpoints.c.user_id == identity.user_id,
                        m.checkpoints.c.step_key == step_key,
                    )
                    .with_for_update(read=True)
                )
                .mappings()
                .one_or_none()
            )
        return result

    def tool_order(self, token: str, run_id: str, order_id: str) -> Record:
        """Authorize a fresh scoped tool read, never a future effect."""
        with self._transaction(token) as (connection, identity):
            run = self._run(connection, identity, run_id, originating_session=True)
            if run["workflow"] != "order_support":
                raise AuthzError(403, "FORBIDDEN")
            result = self._order(connection, identity, order_id)
        return result

    def tool_policies(
        self, token: str, run_id: str, order_id: str, as_of: datetime
    ) -> list[Record]:
        """Derive region from the authorized order before policy selection."""
        with self._transaction(token) as (connection, identity):
            run = self._run(connection, identity, run_id, originating_session=True)
            if run["workflow"] != "order_support":
                raise AuthzError(403, "FORBIDDEN")
            order = self._order(connection, identity, order_id)
            result = self._policies(connection, identity, order["region"], as_of)
        return result
