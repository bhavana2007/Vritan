import os
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy import URL, create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from database_connection import make_mysql_engine, mysql_url
from settings import app_environment, hosted


def _runtime_engine():
    if app_environment() not in {"development", "local", "production", "staging", "test"}:
        raise RuntimeError("Set APP_ENV to a supported application environment")
    if hosted() and app_environment() not in {"production", "staging"}:
        raise RuntimeError("Hosted services require APP_ENV=staging or production")
    if app_environment() == "test":
        configured = os.getenv("VRITAN_MANUAL_SQLITE")
        path = Path(configured).resolve(strict=True) if configured else Path(_test_directory.name) / "app.sqlite3"
        if configured and (not path.parent.name.startswith("Vritan-Manual-Test-") or path.name != "test_vritan.db"):
            raise RuntimeError("Select the existing isolated manual-test SQLite database")
        return create_engine(URL.create("sqlite", database=path.as_posix()), hide_parameters=True,
                             connect_args={"check_same_thread": False})
    raw_url = os.getenv("DATABASE_URL")
    if raw_url or hosted():
        url = mysql_url(raw_url or "", private=hosted())
        if app_environment() == "staging" and url.database != "vritan_staging":
            raise RuntimeError("Hosted staging requires the dedicated vritan_staging schema")
        return make_mysql_engine(url)
    names = ("DB_HOST", "DB_PORT", "DB_USER", "DB_PASSWORD", "DB_NAME")
    if any(os.getenv(name) is None for name in names):
        raise RuntimeError("Set DATABASE_URL or the explicit local DB_* connection settings")
    return make_mysql_engine(URL.create(
        "mysql+pymysql", username=os.getenv("DB_USER"), password=os.getenv("DB_PASSWORD"),
        host=os.getenv("DB_HOST"), port=int(os.getenv("DB_PORT")), database=os.getenv("DB_NAME"),
        query={"charset": "utf8mb4"},
    ))


_test_directory = (TemporaryDirectory(prefix="vritan-tests-", dir=os.getenv("VRITAN_TEST_DIRECTORY"),
                                     ignore_cleanup_errors=True)
                   if app_environment() == "test" and not hosted() else None)
engine = _runtime_engine()
SessionLocal = sessionmaker(autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    with SessionLocal() as db:
        yield db
