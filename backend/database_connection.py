import ipaddress
import os
import ssl
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError


def _is_loopback_or_ip_local(host: str) -> bool:
    clean = (host or "").strip().lower().strip("[]")
    if clean in {"localhost", "localhost.localdomain", ""} or clean.endswith((".local", ".localhost")):
        return True
    try:
        ip = ipaddress.ip_address(clean)
        return ip.is_loopback or ip.is_link_local or ip.is_unspecified
    except ValueError:
        return False


def _valid_role_username(username: str | None, expected_role: str) -> bool:
    if not username:
        return False
    # Standalone MariaDB/MySQL uses exact role names; TiDB Cloud prefixes usernames with "<cluster_id>."
    return username == expected_role or (username.endswith(f".{expected_role}") and "." not in expected_role)


def mysql_url(raw_url: str, *, private: bool = False, migration: bool = False) -> URL:
    try:
        url = make_url(raw_url)
        if url.drivername in {"mysql", "mariadb"}:
            url = url.set(drivername="mysql+pymysql")
        if url.drivername not in {"mysql+pymysql", "mariadb+pymysql"} or not url.host or not url.database:
            raise ValueError
        expected = "vritan_migrator" if migration else "vritan_runtime"
        if private:
            if not url.password or not _valid_role_username(url.username, expected):
                raise ValueError
            internal_mesh = url.host.endswith(".railway.internal")
            if internal_mesh and url.query:
                raise ValueError
            if not internal_mesh and (_is_loopback_or_ip_local(url.host) or "." not in url.host):
                raise ValueError
        return url.set(query={**url.query, "charset": "utf8mb4"})
    except (ArgumentError, ValueError):
        raise RuntimeError("Database connection settings are invalid for this environment") from None


def _mysql_ssl_context(url) -> ssl.SSLContext | None:
    raw_ca = (os.getenv("DB_SSL_CA") or "").strip()
    ssl_mode = (os.getenv("DB_SSL_MODE") or "").strip().upper()
    external_hosted = url and url.host and not url.host.endswith(".railway.internal") and not _is_loopback_or_ip_local(url.host)
    if not raw_ca and ssl_mode not in {"REQUIRED", "VERIFY_CA", "VERIFY_IDENTITY"} and not external_hosted:
        return None
    if raw_ca:
        if "BEGIN CERTIFICATE" in raw_ca:
            ctx = ssl.create_default_context(cadata=raw_ca.replace("\\n", "\n"))
        else:
            ca_path = Path(raw_ca).expanduser()
            if not ca_path.is_file():
                raise RuntimeError("Configured DB_SSL_CA certificate file does not exist")
            ctx = ssl.create_default_context(cafile=str(ca_path))
    else:
        ca_bundle = Path("/etc/ssl/certs/ca-certificates.crt")
        if ca_bundle.is_file():
            ctx = ssl.create_default_context(cafile=str(ca_bundle))
        else:
            ctx = ssl.create_default_context()
    ctx.check_hostname = ssl_mode != "REQUIRED"
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


def make_mysql_engine(url):
    connect_args = {
        "connect_timeout": int(os.getenv("DB_CONNECT_TIMEOUT", "10")),
        "read_timeout": 15,
        "write_timeout": 15,
    }
    ssl_ctx = _mysql_ssl_context(url)
    if ssl_ctx is not None:
        connect_args["ssl"] = ssl_ctx
    database_engine = create_engine(
        url, hide_parameters=True, pool_pre_ping=True, pool_recycle=300,
        pool_size=3, max_overflow=4, pool_timeout=10,
        connect_args=connect_args,
    )

    @event.listens_for(database_engine, "connect")
    def set_utc(connection, _record):
        with connection.cursor() as cursor:
            cursor.execute("SET time_zone = '+00:00'")

    return database_engine


