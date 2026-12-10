import os

from sqlalchemy import create_engine, event
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError


def mysql_url(raw_url: str, *, private: bool = False, migration: bool = False) -> URL:
    try:
        url = make_url(raw_url)
        if url.drivername in {"mysql", "mariadb"}:
            url = url.set(drivername="mysql+pymysql")
        if url.drivername not in {"mysql+pymysql", "mariadb+pymysql"} or not url.host or not url.database:
            raise ValueError
        if private and (not url.host.endswith(".railway.internal") or not url.password or url.query
                        or url.username != ("vritan_migrator" if migration else "vritan_runtime")):
            raise ValueError
        return url.set(query={**url.query, "charset": "utf8mb4"})
    except (ArgumentError, ValueError):
        raise RuntimeError("Database connection settings are invalid for this environment") from None


def make_mysql_engine(url):
    database_engine = create_engine(
        url, hide_parameters=True, pool_pre_ping=True, pool_recycle=900,
        pool_size=3, max_overflow=4, pool_timeout=10,
        connect_args={"connect_timeout": int(os.getenv("DB_CONNECT_TIMEOUT", "5")),
                      "read_timeout": 15, "write_timeout": 15},
    )

    @event.listens_for(database_engine, "connect")
    def set_utc(connection, _record):
        with connection.cursor() as cursor:
            cursor.execute("SET time_zone = '+00:00'")

    return database_engine


