from __future__ import annotations

from functools import lru_cache

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .models import Base


def make_engine(url: str) -> Engine:
    kw = {}
    if url.startswith("sqlite"):
        kw["connect_args"] = {"check_same_thread": False}
    eng = create_engine(url, future=True, **kw)
    if url.startswith("sqlite"):
        @event.listens_for(eng, "connect")
        def _pragmas(dbapi_conn, _):  # noqa: ANN001
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()
    return eng


def init_db(engine: Engine) -> None:
    """Create tables. (Alembic migrations are planned for the PostgreSQL deployment; see ROADMAP.)"""
    Base.metadata.create_all(engine)


@lru_cache
def _factory(url: str) -> sessionmaker[Session]:
    eng = make_engine(url)
    init_db(eng)
    return sessionmaker(eng, expire_on_commit=False)


def session_for(url: str) -> Session:
    return _factory(url)()
