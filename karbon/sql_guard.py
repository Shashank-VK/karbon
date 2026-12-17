"""Safety rules for custom SQL (architecture 6.2). check() reads the SQL; problem() also binds it."""
import re

import duckdb
import sqlglot
from sqlglot import exp

from karbon import db

FACT = {"sales", "payouts", "bills", "catering", "petty_cash", "till_variance", "bank", "data_issues"}
DIM = {"outlets": {"outlet", "outlet_code"}, "vendors": {"vendor_id"}}  # table: its unique key columns
LONE = {"bank_accounts"}  # allowed, never joined
TABLES = FACT | set(DIM) | LONE
SHEETS = {"sales": "Daily sales", "payouts": "Aggregator payouts", "bills": "Purchase invoices",
          "catering": "Catering invoices", "petty_cash": "Petty cash", "till_variance": "Cash-UPI variance",
          "bank": "Bank statement", "outlets": "Outlets", "vendors": "Vendors", "bank_accounts": "Bank accounts",
          "data_issues": "Data problems found while cleaning"}
FUNCS = {"sum", "count", "avg", "min", "max", "round", "abs", "coalesce", "nullif", "cast", "case", "if", "lower",
         "upper", "extract", "date_trunc", "timestamp_trunc", "strftime", "time_to_str", "rank", "dense_rank",
         "row_number", "lag", "lead", "greatest", "least", "year", "month", "day", "day_of_week", "dayofweek"}
BANNED = (exp.Values, exp.Lateral, exp.Pivot, exp.Into, exp.Placeholder, exp.Parameter, exp.Cube, exp.Rollup,
          exp.GroupingSets, exp.TableSample, exp.DPipe)
NUMERIC = re.compile(r"(U?(TINY|SMALL|BIG|HUGE)?INT|INTEGER|DECIMAL|NUMERIC|DOUBLE|FLOAT|REAL)")


def parse(sql: str) -> exp.Expression:
    """The one statement, or ValueError."""
    try:
        found = [s for s in sqlglot.parse(sql, read="duckdb") if s is not None]
    except sqlglot.errors.SqlglotError:
        raise ValueError("The SQL could not be read.")
    if len(found) != 1:
        raise ValueError("Send exactly one statement.")
    return found[0]


def _name(node) -> str:
    return node.name.lower()


def _inside(node, top) -> bool:
    while node is not None:
        if node is top:
            return True
        node = node.parent
    return False


def _branches(t):
    """The parts of a top-level UNION, INTERSECT or EXCEPT, each checked on its own."""
    if isinstance(t, exp.Subquery):
        return _branches(t.this)
    if isinstance(t, exp.SetOperation):
        return _branches(t.left) + _branches(t.right)
    return [t]


def _uses(node, ctes, seen=()) -> int:
    """How many times fact rows are read in node: a CTE counts each time it is used."""
    n = 0
    for tbl in node.find_all(exp.Table):
        cte = tbl.find_ancestor(exp.CTE)
        if cte is not None and _inside(cte, node) and cte is not node:
            continue  # counted where it is used
        name = _name(tbl)
        if name in ctes:
            if name in seen:
                raise ValueError("A temporary table may not use itself.")
            n += _uses(ctes[name].this, ctes, seen + (name,))
        elif name in FACT:
            n += 1
    return n


def _parts(cond):
    cond = cond.unnest()
    if isinstance(cond, exp.And):
        return _parts(cond.left) + _parts(cond.right)
    return [cond]


def _join_reason(j) -> str:
    kind = (j.args.get("kind") or "").lower()
    if j.args.get("method") or (j.args.get("side") or "").lower() != "left" or kind not in ("", "outer"):
        return "Use only LEFT JOIN."
    t = j.this
    if not isinstance(t, exp.Table) or _name(t) not in DIM:
        return "Join only to outlets or vendors."
    keys, me = DIM[_name(t)], t.alias_or_name.lower()
    using, on = j.args.get("using"), j.args.get("on")
    if using:
        return "" if on is None and all(_name(u) in keys for u in using) else f"Join {_name(t)} only on {' or '.join(sorted(keys))}."
    if on is None:
        return "A join needs a condition."
    for p in _parts(on):
        sides = [p.left, p.right] if isinstance(p, exp.EQ) else []
        if not sides or not all(isinstance(c, exp.Column) and c.table for c in sides):
            return "Join only on table.column = table.column, joined by AND."
        mine = [c for c in sides if c.table.lower() == me]
        if len(mine) != 1 or _name(mine[0]) not in keys:
            return f"Join {_name(t)} on its key ({' or '.join(sorted(keys))}) against a column of the other table."
    return ""


def check(sql: str) -> str:
    """"" when the SQL is allowed, otherwise a short reason."""
    try:
        t = parse(sql)
    except ValueError as e:
        return str(e)
    if not isinstance(t, (exp.Select, exp.SetOperation)):
        return "Only a SELECT is allowed."
    if any(w.args.get("recursive") for w in t.find_all(exp.With)):
        return "Recursive queries are not allowed."
    for node in t.find_all(*BANNED):
        return f"{type(node).__name__.upper()} is not allowed."
    if any(isinstance(d.parent, (exp.Sum, exp.Avg)) for d in t.find_all(exp.Distinct)):
        return "SUM or AVG of DISTINCT values is not allowed. It drops equal amounts."
    ctes = {}
    for c in t.find_all(exp.CTE):
        a = c.alias.lower()
        if a in TABLES or a in ctes:
            return f"The name {a} hides a real table."
        ctes[a] = c
    for s in t.find_all(exp.Subquery):
        if s.alias and s.alias.lower() in TABLES:
            return f"The name {s.alias} hides a real table."
    facts = set()
    for tbl in t.find_all(exp.Table):
        if not isinstance(tbl.this, exp.Identifier) or tbl.args.get("db") or tbl.args.get("catalog"):
            return "Only plain table names are allowed."
        name, alias = _name(tbl), tbl.args.get("alias")
        if name not in TABLES and name not in ctes:
            return f"Unknown table {name}."
        if alias is not None and (alias.columns or (alias.name.lower() in TABLES and alias.name.lower() != name)):
            return f"The name {alias.name} hides a real table." if not alias.columns else "Column renames on a table are not allowed."
        facts |= {name} & FACT
    if len(facts) > 1:
        return "Use only one of sales, payouts, bills, catering, petty_cash, till_variance, bank or data_issues."
    for f in t.find_all(exp.Func):
        if isinstance(f, exp.Connector):
            continue
        n = (f.name if isinstance(f, exp.Anonymous) else f.sql_name()).lower()
        if n not in FUNCS:
            return f"The function {n} is not allowed."
    for s in t.find_all(exp.Select):
        if not s.args.get("from"):
            return "Every SELECT needs a table."
        joins = s.args.get("joins") or []
        if joins and isinstance(s.args["from"].this, exp.Table) and _name(s.args["from"].this) in LONE:
            return "bank_accounts cannot be joined."
        for j in joins:
            r = _join_reason(j)
            if r:
                return r
    try:
        for b in _branches(t):
            if _uses(b, ctes) > 1:
                return "A fact table may be used only once in each part."
    except ValueError as e:
        return str(e)
    return ""


def _reason(e: Exception) -> str:
    text = str(e).splitlines()[0]
    m = re.search(r'Referenced column "?([^"\s]+)"? not found', text)
    if m:
        return f"There is no column named {m.group(1)}."
    return re.sub(r"^[\w ]*Error: ", "", text)[:200]


def problem(sql: str, units: list[str]) -> str:
    """check(), then bind it in the database: real columns, one fitting unit per column."""
    r = check(sql)
    if r:
        return r
    try:
        cols = db.q("describe " + sql)  # sql has passed check(): one plain SELECT
    except duckdb.Error as e:
        return _reason(e)
    names = [c["column_name"] for c in cols]
    if len(set(names)) != len(names):
        return "Give every column a different name."
    if len(units) != len(cols):
        return f"The query gives {len(cols)} columns but {len(units)} units."
    for c, u in zip(cols, units):
        typ = c["column_type"].upper()
        if u in ("money", "percent", "count") and not NUMERIC.match(typ):
            return f"Column {c['column_name']} is {typ}, not a number."
        if u == "date" and not typ.startswith(("DATE", "TIMESTAMP")):
            return f"Column {c['column_name']} is {typ}, not a date."
    return ""


def tables(t) -> list[str]:
    """Real tables in the order they appear."""
    out = []
    for tbl in t.find_all(exp.Table):
        if _name(tbl) in TABLES and _name(tbl) not in out:
            out.append(_name(tbl))
    return out


def _text(e) -> str:
    return str(e.this) if isinstance(e, exp.Literal) else e.name if isinstance(e, exp.Column) else e.sql("duckdb")


WORDS = {exp.EQ: "is", exp.NEQ: "is not", exp.GT: "above", exp.GTE: "from", exp.LT: "below", exp.LTE: "up to"}


def _words(c) -> str:
    c = c.unnest()
    neg = isinstance(c, exp.Not)
    if neg:
        c = c.this.unnest()
    if type(c) in WORDS and not neg:
        return f"{_text(c.left)} {WORDS[type(c)]} {_text(c.right)}"
    if isinstance(c, exp.In) and c.args.get("expressions"):
        return f"{_text(c.this)} is {'not ' if neg else ''}" + " or ".join(_text(x) for x in c.expressions)
    if isinstance(c, exp.Is) and isinstance(c.expression, exp.Null):
        return f"{_text(c.this)} is {'not ' if neg else ''}empty"
    if isinstance(c, (exp.Like, exp.ILike)) and isinstance(c.expression, exp.Literal):
        return f"{_text(c.this)} {'does not contain' if neg else 'contains'} {c.expression.this.strip('%')}"
    if isinstance(c, exp.Between) and not neg:
        return f"{_text(c.this)} from {_text(c.args['low'])} to {_text(c.args['high'])}"
    return ("not " if neg else "") + c.sql("duckdb")


def describe(sql: str) -> tuple[list[str], str]:
    """Workbook sheet names, and the WHERE filters as plain words."""
    t = parse(sql)
    filters = [_words(p) for w in t.find_all(exp.Where) for p in _parts(w.this)]
    return [SHEETS[n] for n in tables(t)], ", ".join(filters)
