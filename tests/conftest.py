import json
from pathlib import Path

import duckdb
import pytest

from karbon import db
from karbon.contracts import Call, Plan

SAMPLES = Path(__file__).parent / "samples"


@pytest.fixture
def q():
    """The real read-only database."""
    return db.q


@pytest.fixture
def broken_q(tmp_path):
    """broken_q("update payouts set ...") returns a q over a copy of the data with that change made."""
    def make(*changes):
        con = duckdb.connect(":memory:")
        con.execute(f"attach '{db.PATH.as_posix()}' as src (read_only)")
        for (t,) in con.execute("select table_name from duckdb_tables() where database_name='src'").fetchall():
            con.execute(f"create table {t} as from src.{t}")
        for c in changes:
            con.execute(c)

        def query(sql, params=()):
            names, rows = db.run(con, sql, params)
            return [dict(zip(names, r)) for r in rows]
        return query
    return make


@pytest.fixture
def sample_plans() -> dict[int, Plan]:
    return load_plans()


def load_plans() -> dict[int, Plan]:
    raw = json.loads((SAMPLES / "plans.json").read_text(encoding="utf-8"))
    return {int(k): Plan(question=v["q"], action=v.get("action", "answer"), message=v.get("message", ""),
                         calls=[Call(**c) for c in v.get("calls", [])], combine=v.get("combine", [])) for k, v in raw.items()}
