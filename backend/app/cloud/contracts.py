"""Narrow structural target contract shared by local and cloud compositions."""

from typing import Protocol

from sqlalchemy import Connection
from sqlalchemy.engine import URL


class DatabaseTarget(Protocol):
    @property
    def app_url(self) -> URL: ...

    @property
    def reader_url(self) -> URL: ...


class VerifiedDatabaseTarget(DatabaseTarget, Protocol):
    def verify(self, connection: Connection, *, schema: bool = True) -> None: ...
