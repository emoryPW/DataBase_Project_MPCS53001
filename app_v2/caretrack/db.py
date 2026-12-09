"""MySQL access: one fresh connection per action, friendly error messages, schema check.

Every read runs in a read-only transaction, so a stray write fails with MySQL error 1792."""
from __future__ import annotations

import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone

import mysql.connector

from .config import DbSettings


EXPECTED_TABLES = [
    "alert", "careteammember", "claim", "clinician", "contact", "device", "goal",
    "importexception", "insurance", "insuranceplan", "metric", "prescription", "procedure",
    "reading", "review", "treatmentplan", "user", "userhistory", "visit", "follows",
]


class FriendlyDbError(Exception):
    """A database problem explained in plain English (never contains the password)."""

    def __init__(self, title: str, hints: list | None = None, errno: int | None = None):
        super().__init__(title)
        self.title = title
        self.hints = list(hints or [])
        self.errno = errno

    def to_error(self) -> dict:
        return {"kind": "database", "title": self.title, "hints": self.hints, "errno": self.errno}


@dataclass
class QueryResult:
    columns: list
    rows: list
    fetched_at_utc: datetime
    elapsed_ms: float


def connect(settings: DbSettings, *, autocommit: bool):
    """Open a NEW connection. Callers must close it. Nothing is pooled or cached."""
    return mysql.connector.connect(
        host=settings.host, port=settings.port, user=settings.user, password=settings.password,
        database=settings.database, connection_timeout=5, autocommit=autocommit,
        charset="utf8mb4", time_zone="+00:00")


def _scrub(text: str, settings: DbSettings) -> str:
    if settings.password:
        text = text.replace(settings.password, "***")
    return text


def explain_error(err: Exception, settings: DbSettings) -> FriendlyDbError:
    """Translate a mysql.connector error into a FriendlyDbError with actionable hints."""
    errno = getattr(err, "errno", None)
    where = f"{settings.host}:{settings.port}"
    if settings.config_loaded:
        cfg = settings.config_path
        defaults_file = f"--defaults-file={cfg}"
    else:
        cfg = "app_v2/db.ini (copy it from app_v2/db.example.ini)"
        defaults_file = f"-h {settings.host} -P {settings.port} -u {settings.user} -p"
    if errno in (2003, 2002):
        title = f"Can't reach MySQL at {where}."
        hints = [
            "Is MySQL running? Check with `brew services list` and start it with `brew services start mysql`.",
            f"Check host and port in {cfg}, or TEAM9_DB_HOST / TEAM9_DB_PORT. "
            "Homebrew MySQL normally listens on port 3306.",
        ]
        if settings.port == 33539:
            hints.append("The port in the team README (33539) belongs to a teammate's Windows computer, "
                         "not yours. Homebrew MySQL listens on 3306.")
    elif errno == 2005:
        title = f"MySQL host '{settings.host}' was not found."
        hints = [f"Check 'host' in {cfg}, or TEAM9_DB_HOST (use 127.0.0.1 for a local MySQL)."]
    elif errno == 1045:
        title = f"MySQL rejected user '{settings.user}' (the password is not shown)."
        hints = [f"Check 'user' and 'password' in {cfg} (or TEAM9_DB_USER / TEAM9_DB_PASSWORD).",
                 "A Homebrew root account often has an empty password: leave `password =` blank."]
    elif errno == 1044:
        title = f"User '{settings.user}' has no permission to use database '{settings.database}'."
        hints = ["Grant access to that database, or use a different MySQL user."]
    elif errno == 1049:
        title = f"Database '{settings.database}' does not exist on {where}."
        hints = [
            f"Check 'database' under [team9_app] in {cfg} (or TEAM9_DB_NAME).",
            f"List databases with: mysql {defaults_file} -e \"SHOW DATABASES\"",
            "If you have no project database yet, restore the snapshot into a NEW database (see app_v2/README.md).",
        ]
    elif errno == 1146:
        title = ("The database is reachable but does not contain the Team 9 tables "
                 "(or the table-name letter case differs).")
        hints = [
            f"Check that '{settings.database}' is the restored Team 9 database.",
            "Run `SELECT @@lower_case_table_names;` in MySQL. The snapshot needs 1 or 2; "
            "if it is 0, see app_v2/README.md section 5 (restore on another server or rebuild from the SQL scripts).",
        ]
    elif errno in (2013, 2006, 2055, 2026):
        title = "The connection to MySQL was lost or could not be secured."
        msg = _scrub(str(getattr(err, "msg", None) or err), settings)
        hints = [f"Details: {msg}",
                 f"Check that {where} is really a MySQL server (another program on that port causes this).",
                 f"Check that MySQL is still running at {where}, then try again.",
                 "If the message mentions SSL, check the server's SSL settings."]
    else:
        msg = _scrub(str(getattr(err, "msg", None) or err), settings)
        title = f"MySQL error {errno if errno is not None else ''}: {msg}".replace("error :", "error:")
        hints = []
    return FriendlyDbError(_scrub(title, settings), [_scrub(h, settings) for h in hints], errno)


def _close_quietly(conn) -> None:
    try:
        conn.rollback()
    except mysql.connector.Error:
        pass
    try:
        conn.close()
    except mysql.connector.Error:
        pass


def run_select(settings: DbSettings, sql: str, params=None) -> QueryResult:
    """Run one read-only statement on a fresh connection and return all rows."""
    conn = None
    try:
        start = time.perf_counter()
        conn = connect(settings, autocommit=False)
        conn.start_transaction(readonly=True)
        cur = conn.cursor()
        if params is None:
            cur.execute(sql)
        else:
            cur.execute(sql, params)
        rows = cur.fetchall()
        columns = list(cur.column_names)
        cur.close()
        elapsed = (time.perf_counter() - start) * 1000
        return QueryResult(columns, rows, datetime.now(timezone.utc), elapsed)
    except mysql.connector.Error as err:
        raise explain_error(err, settings) from None
    finally:
        if conn is not None:
            _close_quietly(conn)


@contextmanager
def read_session(settings: DbSettings):
    """One connection and one read-only transaction for several SELECTs.

    Yields select(sql, params=None) -> (columns, rows).
    """
    conn = None
    try:
        conn = connect(settings, autocommit=False)
        conn.start_transaction(readonly=True)
        cur = conn.cursor()

        def select(sql: str, params=None) -> tuple:
            try:
                if params is None:
                    cur.execute(sql)
                else:
                    cur.execute(sql, params)
                rows = cur.fetchall()
            except mysql.connector.Error as err:
                raise explain_error(err, settings) from None
            return list(cur.column_names), rows

        yield select
    except mysql.connector.Error as err:
        raise explain_error(err, settings) from None
    finally:
        if conn is not None:
            _close_quietly(conn)


def is_mysql_error(exc: BaseException) -> bool:
    return isinstance(exc, mysql.connector.Error)


def check_database(settings: DbSettings) -> dict:
    """Summarise the server and database for the 'Test connection' button."""
    with read_session(settings) as select:
        _, rows = select("SELECT VERSION(), @@port, @@lower_case_table_names, DATABASE()")
        version, port, lctn, dbname = rows[0]
        _, tables = select(
            "SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE()")
    present = {str(r[0]).lower() for r in tables}
    return {"version": version, "port": port, "lower_case_table_names": lctn,
            "database": dbname, "missing_tables": [t for t in EXPECTED_TABLES if t not in present]}


def connection_messages(info: dict) -> list:
    """The 'Test connection' lines, each with a level (success, warning or info)."""
    out = [{"level": "success", "text": f"Connected to MySQL {info['version']} (port {info['port']})."},
           {"level": "info", "text": f"Database {info['database']}. "
                                     f"lower_case_table_names is {info['lower_case_table_names']}."}]
    if info["lower_case_table_names"] == 0:
        out.append({"level": "warning", "text": "lower_case_table_names is 0: the snapshot uses lowercase "
                    "table names, so queries may fail. See app_v2/README.md."})
    if info["missing_tables"]:
        out.append({"level": "warning", "text": "Missing tables: " + ", ".join(info["missing_tables"])})
    else:
        out.append({"level": "info", "text": "All expected Team 9 tables are present."})
    return out
