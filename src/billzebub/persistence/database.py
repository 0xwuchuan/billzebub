"""Database construction and transaction ownership."""

from __future__ import annotations

import time
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session, sessionmaker

from billzebub.config import Settings
from billzebub.phase_timing import add_phase


class Database:
    """Own the PostgreSQL engine and short-lived transaction sessions."""

    def __init__(self, settings: Settings) -> None:
        self.engine: Engine = create_engine(
            settings.database_url_value,
            pool_pre_ping=True,
            pool_recycle=300,
        )
        self._sessions = sessionmaker(self.engine, expire_on_commit=False)
        _install_phase_listeners(self.engine)

    @contextmanager
    def transaction(self) -> Generator[Session]:
        with self._sessions.begin() as session:
            yield session

    @contextmanager
    def read(self) -> Generator[Session]:
        """Run queries and roll them back so a read does not commit."""
        session = self._sessions()
        try:
            yield session
        finally:
            session.rollback()
            session.close()

    def ping(self) -> None:
        with self.engine.connect() as connection:
            connection.execute(text("SELECT 1"))

    def close(self) -> None:
        self.engine.dispose()


def _install_phase_listeners(engine: Engine) -> None:
    """Attribute cursor execution and COMMIT time to request phases."""

    def before_cursor(conn: Connection, *_args: object) -> None:
        conn.info["billzebub_cursor_started"] = time.perf_counter()

    def after_cursor(conn: Connection, _cursor: object, statement: str, *_args: object) -> None:
        started = conn.info.pop("billzebub_cursor_started", None)
        if started is None:
            return
        add_phase("sql", (time.perf_counter() - started) * 1000)

    # psycopg commits through the DBAPI, not a cursor, so time the dialect hook.
    dialect = engine.dialect
    original_commit = dialect.do_commit

    def do_commit(dbapi_connection: Any) -> None:
        started = time.perf_counter()
        try:
            original_commit(dbapi_connection)
        finally:
            add_phase("commit", (time.perf_counter() - started) * 1000)

    dialect.do_commit = do_commit  # type: ignore[method-assign]

    event.listen(engine, "before_cursor_execute", before_cursor)
    event.listen(engine, "after_cursor_execute", after_cursor)
