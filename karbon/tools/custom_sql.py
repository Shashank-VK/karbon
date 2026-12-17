"""Custom SQL tool: runs one guarded SELECT and shows how it was calculated."""
from datetime import date
import re
from decimal import ROUND_HALF_UP, Decimal

from sqlglot import exp

from karbon import fmt, rules, sql_guard
from karbon.contracts import Call, Check, ProofTable, Result, Value

LIMIT = 500
NUMBER = ("money", "percent", "count")
CENT = Decimal("0.01")


def _dec(x) -> Decimal:
    return Decimal(str(x))


def _label(name: str) -> str:
    return name.replace("_", " ")


def _raw(x):
    """Plain text for proof cells: 1200.00, 2026-10-07."""
    if x is None:
        return None
    if isinstance(x, bool):
        return "yes" if x else "no"
    if isinstance(x, date):
        return x.isoformat()
    if isinstance(x, (Decimal, float)):
        return format(_dec(x), "f")
    return str(x)


def _unit_of(x) -> str:
    if isinstance(x, bool) or x is None or isinstance(x, str):
        return "text"
    if isinstance(x, date):
        return "date"
    return "money" if isinstance(x, Decimal) else "count"


def _order(t, names):
    """(column index, descending) of the first ORDER BY key when it is an output column, else None."""
    order = t.args.get("order")
    if not order or not order.expressions:
        return None
    o = order.expressions[0]
    key, desc = o.this, bool(o.args.get("desc"))
    if isinstance(key, exp.Literal) and key.is_int:
        i = int(key.this) - 1
        return (i, desc) if 0 <= i < len(names) else None
    if isinstance(key, exp.Column) and not key.table and key.name in names:
        return names.index(key.name), desc
    for i, e in enumerate(t.expressions):
        if e.unalias() == key:
            return i, desc
    return None


def _plain_sum(e, fact_alias):
    """The fact column name when e is SUM(column) with nothing else around it."""
    e = e.unalias()
    if isinstance(e, exp.Sum) and isinstance(e.this, exp.Column) and e.this.table in ("", fact_alias):
        return e.this.name
    return None


def run(q, call: Call, title: str = "") -> Result:
    reason = sql_guard.check(call.sql)
    if reason:
        raise ValueError(reason)
    t = sql_guard.parse(call.sql)
    data = q(call.sql)
    if len(data) > LIMIT:
        raise ValueError(f"The query gives more than {LIMIT} rows. Ask for a summary, for example totals by outlet or month.")
    names = list(data[0]) if data else []
    units = list(call.units)
    if data and len(names) != len(units):
        raise ValueError(f"The query gives {len(names)} columns but {len(units)} units.")
    tabs = sql_guard.tables(t)
    facts = [n for n in tabs if n in sql_guard.FACT]
    table = (facts or tabs or [""])[0]
    sheets, filters = sql_guard.describe(call.sql)
    sheet_text = ", ".join(sheets)
    check = Check(status="none", text="Custom calculation, not double-checked.")
    num = [i for i, u in enumerate(units) if u in NUMBER]
    empty = not data or (num and all(r[names[i]] is None for r in data for i in num))
    zero = num and all(r[names[i]] in (None, 0) for r in data for i in num)
    if empty or (zero and not _proof(q, t, names, units, data, sheet_text, filters)[0][0].rows):  # a zero from no rows is not an answer
        where = f": {filters}" if filters else ""
        return Result(tool="sql", status="no_rows", headline=f"No records match{where}", check=check, sql=call.sql,
                      source=f"{sheet_text}. Filters: {filters or 'none'}. No matching rows.")

    rows = [[fmt.cell(r[n], u) for n, u in zip(names, units)] for r in data]
    show = lambda raw, u: fmt.big(raw) if u == "money" else fmt.cell(raw, u)
    values, entities, total = {}, [], []
    if len(data) == 1:
        r = data[0]
        if len(names) == 1:
            headline = f"{_label(title or names[0])}: {show(r[names[0]], units[0])}"
        else:  # several figures: each one keeps its own name
            parts = "; ".join(f"{_label(n)}: {show(r[n], u)}" for n, u in zip(names, units))
            headline = f"{title}. {parts[0].upper()}{parts[1:]}" if title else parts
        headline = headline[0].upper() + headline[1:]
        for n, u in zip(names, units):
            if u in NUMBER and r[n] is not None:
                values[n] = Value(value=_dec(r[n]).quantize(CENT, ROUND_HALF_UP), unit=u, table=table)
    else:
        labels = [i for i, u in enumerate(units) if u == "text"]
        lab = labels[0] if labels else 0
        top = _order(t, names) if isinstance(t, exp.Select) else None
        one = [i for i, u in enumerate(units) if u in NUMBER]
        listed = len(data) <= 3 and labels == [0] and one == [1] and len(names) == 2
        if listed:  # few rows: say them all
            headline = f"{_label(names[1])[0].upper()}{_label(names[1])[1:]}: " + ", ".join(
                f"{fmt.cell(r[names[0]], units[0])} {fmt.cell(r[names[1]], units[1])}" for r in data)
        elif top and units[top[0]] in NUMBER:
            i, desc = top
            # "Not named" is a leftover group, never the winner.
            r0 = next((r for r in data if r[names[lab]] not in (None, "Not named")), data[0])
            headline = (f"{'Highest' if desc else 'Lowest'} {_label(names[i])}: "
                        f"{fmt.cell(r0[names[lab]], units[lab])}, {show(r0[names[i]], units[i])}")
        else:
            headline = f"{title}: {fmt.plural(len(data), 'row')}" if title else f"{fmt.plural(len(data), 'row')} found"
        seen = set()
        for r in data:
            key = str(r[names[0]])
            for n, u in zip(names, units):
                if u in NUMBER and n != names[0] and r[n] is not None:
                    k = f"{n}:{key}"
                    if k in seen:
                        values.pop(k, None)  # two rows share the label: the name would be unclear
                    else:
                        values[k] = Value(value=_dec(r[n]).quantize(CENT, ROUND_HALF_UP), unit=u, table=table)
                    seen.add(k)
        entities = list(dict.fromkeys(str(r[names[lab]]) for r in data if r[names[lab]] is not None))[:5]
        frm = t.args.get("from") if isinstance(t, exp.Select) else None
        fact_alias = frm.this.alias_or_name if frm and isinstance(frm.this, exp.Table) and frm.this.name.lower() in sql_guard.FACT else None
        if fact_alias and not t.args.get("with") and not t.args.get("limit") and not t.args.get("distinct"):
            sums = [i for i, (e, u) in enumerate(zip(t.expressions, units)) if u == "money" and _plain_sum(e, fact_alias)]
            if sums and len(t.expressions) == len(names):
                total = [fmt.cell(sum(_dec(r[names[i]]) for r in data if r[names[i]] is not None), "money") if i in sums else ""
                         for i in range(len(names))]
                if 0 not in sums:
                    total[0] = "Total"
                    key = 1 if listed else top[0] if top else None
                    if key in sums and len(data) > 1:
                        whole = sum(_dec(r[names[key]]) for r in data if r[names[key]] is not None)
                        headline = f"Total {re.sub(r'^total ', '', _label(names[key]))}: {fmt.big(whole)}. {headline}"

    notes = []
    uses_cashier = any(c.name.lower() == "cashier" for c in t.find_all(exp.Column))
    if "bank" in tabs and uses_cashier and "cash deposit" in filters.lower():
        notes.append("Many cash deposits name only the outlet, not the cashier. They are not counted under any cashier's name.")

    cols_used = {c.name.lower() for c in t.find_all(exp.Column)}
    if "penalties" in cols_used:
        notes.append("The workbook gives penalties as totals only, with no order number or reason.")
    if "bills" in tabs and "outlets" in tabs and t.find(exp.Where) and any(
            c.table and c.table.lower() != (table or "") and c.name.lower() in ("manager", "outlet", "outlet_code", "cashiers") for c in t.find(exp.Where).find_all(exp.Column)):
        notes.append("Central Kitchen and Staff Canteen bills are not in the outlet list, so this filter leaves them out.")
    if "bank" in tabs and "card settlement" in call.sql.lower():
        notes.append(f"The bank keeps a {rules.CARD_FEE_PERCENT}% fee on card payments, so card money arrives the next day less that fee.")

    proof, source = _proof(q, t, names, units, data, sheet_text, filters)
    return Result(tool="sql", status="ok", headline=headline, columns=[_label(n) for n in names], units=units,
                  rows=rows, total=total, total_rows=len(rows), notes=notes, check=check, source=source,
                  sql=call.sql, values=values, entities=entities, proof=proof)


def _simple(t):
    """The fact table alias when the query is one SELECT over one fact table with nothing that changes rows."""
    if not isinstance(t, exp.Select) or t.args.get("with") or any(s is not t for s in t.find_all(exp.Select)):
        return None
    if any(t.args.get(k) for k in ("having", "limit", "offset", "qualify", "distinct")):
        return None
    frm = t.args["from"].this
    return frm if isinstance(frm, exp.Table) and frm.name.lower() in sql_guard.FACT else None


def _proof(q, t, names, units, data, sheet_text, filters):
    base = f"{sheet_text}. Filters: {filters or 'none'}."
    fact = _simple(t)
    if fact is None:
        rows = [[None] + [_raw(r[n]) for n in names] for r in data]
        p = ProofTable(sheet=sheet_text, columns=["Excel row"] + names, units=["count"] + units, rows=rows)
        return [p], f"{base} {fmt.plural(len(data), 'result row')}. Proof shows the full result, not the source rows."
    alias = fact.alias_or_name
    p = t.copy()
    p.set("expressions", [exp.Column(this=exp.Star(), table=exp.to_identifier(alias))])
    for k in ("group", "order", "windows"):
        p.set(k, None)
    found = q(p.sql("duckdb"))
    cols = ["source_row"] + [c for c in (list(found[0]) if found else []) if c != "source_row"]
    rows = [[_raw(r[c]) for c in cols] for r in found]
    punits = ["count"] + [next((_unit_of(r[c]) for r in found if r[c] is not None), "text") for c in cols[1:]]
    sums = {_plain_sum(e, alias) for e, u in zip(t.expressions, units) if u == "money"} - {None}
    total_column, total = "", ""
    if len(sums) == 1 and len(t.expressions) == len(names):
        total_column = sums.pop()
        total = format(sum((_dec(r[total_column]) for r in found if r[total_column] is not None), Decimal("0.00")), "f")
    sheet = sql_guard.SHEETS[fact.name.lower()]
    p = ProofTable(sheet=sheet, columns=["Excel row"] + cols[1:], units=punits, rows=rows,
                   total_column=total_column, total=total)
    return [p], f"{base} {fmt.plural(len(found), 'source row')}."
