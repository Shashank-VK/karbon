"""Read-only database access. One connection, one new cursor for every query."""
import os
import threading
from pathlib import Path

import duckdb

PATH = Path(os.environ.get("KARBON_DB", Path(__file__).parent.parent / "data" / "karbon.duckdb"))
TIMEOUT = 3.0
_lock = threading.Lock()
_con = None


class QueryTimeout(Exception):
    pass


class TooManyRows(Exception):
    pass


def connect(path=PATH):
    """Open read-only. External access is closed, then the settings are locked."""
    con = duckdb.connect(str(path), read_only=True)
    con.execute("set memory_limit='256MB'")
    con.execute("set threads=2")
    con.execute("set enable_external_access=false")
    con.execute("set lock_configuration=true")
    return con


def _connection():
    global _con
    with _lock:
        if _con is None:
            _con = connect()
        return _con


def run(con, sql: str, params=(), limit: int | None = None) -> tuple[list[str], list[tuple]]:
    """Column names and rows. With a limit, more rows than that is an error, never a cut list."""
    cur = con.cursor()
    timed_out = threading.Event()

    def stop():
        timed_out.set()
        cur.interrupt()

    timer = threading.Timer(TIMEOUT, stop)
    timer.start()
    try:
        cur.execute(sql, list(params))
        names = [d[0] for d in cur.description]
        rows = cur.fetchall() if limit is None else cur.fetchmany(limit + 1)
    except duckdb.InterruptException as e:
        raise QueryTimeout("The query took too long") from e
    finally:
        timer.cancel()
        cur.close()
    if timed_out.is_set():
        raise QueryTimeout("The query took too long")
    if limit is not None and len(rows) > limit:
        raise TooManyRows(f"More than {limit} rows")
    return names, rows


def q(sql: str, params=()) -> list[dict]:
    names, rows = run(_connection(), sql, params)
    return [dict(zip(names, r)) for r in rows]


def q_limited(sql: str, limit: int = 500) -> tuple[list[str], list[tuple]]:
    """For custom SQL only."""
    return run(_connection(), sql, (), limit)
