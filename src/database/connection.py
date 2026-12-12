"""Database engine and session management supporting SQLite and PostgreSQL."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from src.database.models import Base


def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


class DatabaseManager:
    """Manages SQLAlchemy engine lifecycle, schema initialization, and sessions."""

    def __init__(self, database_url: str = "sqlite:///./data/rii.db") -> None:
        self.database_url = database_url
        connect_args: dict[str, object] = {}

        if database_url.startswith("sqlite"):
            connect_args["check_same_thread"] = False
            if database_url.startswith("sqlite:///") and ":memory:" not in database_url:
                db_path = Path(database_url.removeprefix("sqlite:///"))
                db_path.parent.mkdir(parents=True, exist_ok=True)

        self.engine: Engine = create_engine(
            database_url,
            connect_args=connect_args,
            future=True,
        )

        if database_url.startswith("sqlite"):
            event.listen(self.engine, "connect", _enable_sqlite_foreign_keys)

        self.SessionLocal = sessionmaker(
            bind=self.engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )

    def create_tables(self) -> None:
        """Create all tables defined on Base metadata and run pending schema migrations."""
        from src.database.migrations import run_migrations

        run_migrations(self.engine)

    @contextmanager
    def session_scope(self) -> Generator[Session, None, None]:
        """Provide a transactional scope around a series of operations."""
        session = self.SessionLocal()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()


def get_database_manager(database_url: str = "sqlite:///./data/rii.db") -> DatabaseManager:
    """Factory helper returning an initialized DatabaseManager."""
    return DatabaseManager(database_url=database_url)
